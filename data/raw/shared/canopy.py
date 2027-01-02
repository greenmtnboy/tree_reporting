"""Tree height from LIDAR canopy segmentations, staged as a grid lookup.

NOT a uv inline script — a regular importable module, like `shared.overture`.

Some cities publish the output of a LIDAR canopy survey: the canopy split into
one object per crown (an inverse-watershed segmentation of the normalised
surface model), each with its height and a crown radius.  None of them is a
tree inventory -- a crown has no species, no id that survives the next survey,
and one crown can be two trees the segmentation merged -- so a crown never
becomes a tree row.  It is an ATTRIBUTE source: it answers "how tall is the
canopy over this point", and every tree row the city already has, municipal,
OSM, satellite or predicted, asks it.

The table this module builds is that question precomputed on a grid, the way
`shared.overture` precomputes "is this point under a roof":

  * every crown is drawn as a circle of its own radius around its centroid
    and rasterised onto the fixed position grid (`SNAP_CELL_LAT_DEG` x
    `SNAP_CELL_LON_DEG` in `shared.ingest`, ~2.2 x 2.5 m at Boston), so a cell
    belongs to a crown when its centre is inside the circle;
  * a cell two circles both cover goes to the crown it is relatively nearer
    -- distance over radius, so a big crown is not carved up by a small one
    whose centroid happens to be closer -- which makes the table one row per
    cell;
  * raw/tree_height.preql keys each raw tree row into the same grid, looks its
    cell up, and carries the crown's height through the cluster merge.

Circles, not the crowns' own polygons, so every source has one shape:
Boston publishes centroids and a radius only, Cambridge's radius is the
equal-area radius of its polygon, DC's street trees carry a crown area and
its LIDAR trees a crown width (`CanopyLayer.radius_kind`).  The ~10% of area a circle misses on an
elongated crown is a tree on the edge going unmatched, not a wrong height.

Heights are published in US feet by most cities (`CanopyLayer.height_unit`)
and converted here; the staged column is metres.  The surveys are one-off snapshots (Boston's and
Cambridge's 2024, DC's 2022) that will not move until the next flight, so the
jobs that stage this run by hand, not on a cron (see docs/TREE_HEIGHT.md).

The LIDAR segment import
------------------------

The surveys' segments -- the objects each survey's segmentation drew, one per
crown it found -- are staged first, one table per owner
(`staging/{code}_lidar_segments.parquet`, `build_segment_table`): every
survey over the owner's ground in one shape -- a circle at the segment's top
or centroid, its height and radius in metres, its survey and the survey's
year -- whether the survey published its segments (a `CanopyLayer`, read
from its portal) or only a classified point cloud (a `PointCloudSurvey`,
segmented by shared/point_clouds.py from canopy height models staged a batch
of tiles at a time).  "Segment", not "crown", because a crown is what the
imagery model predicts; a segment is a survey's, and is never a tree row.
The height lookup is rasterised from that table, and anything else that needs
the surveys (the imagery reviewer's height review) reads it rather than the
portals.  A survey can be in the table and out of the lookup
(`lookup=False`): DC's 2022 segments stay for review, but its 2024 flight is
what the map's heights come from.

    lidar-chm-{survey}-{nn}   tiles -> canopy height cells (canopy_staging/lidar/)
    lidar-segments-{code}     layers + point clouds -> {code}_lidar_segments.parquet
    canopy-{code}             segments -> {code}_canopy_height.parquet

Each stage refuses an input staged before its own watermark, so firing them
out of order fails rather than publishing yesterday's segments as today's.
tools/sync_canopy.py writes the staging models and their jobs from the
registries below.
"""

from __future__ import annotations

import math
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc

from shared.ingest import (
    SNAP_CELL_LAT_DEG,
    SNAP_CELL_LON_DEG,
    SNAP_CELL_LON_MULTIPLIER,
    upload_staging,
)
from shared.boundary import Boundary, city_boundary
from shared.platforms.arcgis import FeatureLayer, iter_features, max_record_count

FEET_TO_METRES = 0.3048

# The staging watermark.  Neither portal exposes an edit date for its crown
# layer (Boston's publishes no editingInfo at all) and both are one-off 2024
# surveys, so the table is rebuilt when this moves: bump it when a city adds a
# survey, a portal republishes one, or the rasteriser below changes.
CANOPY_STAGED_THROUGH: dict[str, datetime] = {
    "LULUX": datetime(2027, 1, 2, tzinfo=timezone.utc),
    "NLAMS": datetime(2026, 12, 18, tzinfo=timezone.utc),
    "USBOS": datetime(2026, 12, 18, tzinfo=timezone.utc),
    "USLAX": datetime(2026, 12, 30, tzinfo=timezone.utc),
    "USWAS": datetime(2026, 12, 18, tzinfo=timezone.utc),
}

# A crown shorter than this is a shrub or a hedge the segmentation kept, and a
# taller one is a building edge or a tower crane; both surveys already clip at
# about 10 ft, so the floor is a guard against a units change, not a filter.
HEIGHT_MIN_M = 2.0
HEIGHT_MAX_M = 60.0

# A circle smaller than one cell would rasterise to nothing when its centre
# misses the cell centres, so every crown covers at least this radius: a
# small street tree is still found by a trunk point a metre off its centroid.
RADIUS_MIN_M = 1.5
# Past this the object is a stand of trees the segmentation could not split
# (Boston's largest "crown" is 48 m across); its centroid says nothing about
# any one tree and its height is the tallest of them, so it is capped rather
# than allowed to colour a whole park.
RADIUS_MAX_M = 15.0


@dataclass(frozen=True)
class CanopyLayer:
    """One published crown segmentation."""

    label: str  # segment_source in the staged table, e.g. BOSTON_LIDAR_2024
    layer: FeatureLayer
    height_field: str
    radius_field: str | None  # None where the layer has no usable one: `fixed_radius_m`
    geometry: str  # 'point' (centroids) or 'polygon' (crowns; read as centroids)
    survey_year: int
    # What *radius_field* measures, in feet or square feet: the crown's
    # 'radius', its 'diameter' (a crown width), or its 'area', which is read
    # as the equal-area circle's radius.
    radius_kind: str = "radius"
    # The unit of *height_field*: 'ft' or 'm'.
    height_unit: str = "ft"
    # Every crown's radius, in metres, for a layer that measures none.
    fixed_radius_m: float | None = None
    # The city whose boundary the layer is read inside, for a layer that covers
    # far more ground than its owner: only the grid cells (`TERRITORY_CELL_DEG`)
    # the polygon touches are asked for, and only points inside it are kept.
    territory: str | None = None
    # Features per request, where the server allows more than its
    # `maxRecordCount` through `maxRecordCountFactor` (hosted layers, points: 5).
    record_count_factor: int = 1
    where: str = "1=1"
    # Whether the height lookup reads it, or it is in the segment table only.
    lookup: bool = True


@dataclass(frozen=True)
class GeodatabaseLayer:
    """A published crown segmentation that is only a download: one point table
    in a zipped File Geodatabase, read as it streams (shared/gdb_table.py) and
    kept where it falls in the owner's bounding box."""

    label: str
    url: str
    territory: str
    crs: str
    id_field: str
    height_field: str  # metres
    radius_field: str  # metres
    survey_year: int
    licence: str
    lookup: bool = True


@dataclass(frozen=True)
class PointCloudSurvey:
    """One flight's classified point cloud: where its tiles are and how to
    read vegetation out of them.  The segments are grown by
    shared/point_clouds.py; this is only the registry, so that what imports
    it needs no numpy."""

    label: str  # segment_source, and the segment id's prefix
    owner: str  # the city whose segment table holds it
    year: int
    crs: str  # horizontal CRS of the tiles; each file's header must agree
    ground: tuple[int, ...]
    vegetation: tuple[int, ...]
    # The tile index (shared/point_clouds.py `survey_tiles`), and the city
    # whose boundary, buffered by `buffer_m`, picks the tiles from it.
    tile_index: str
    batches: int
    licence: str
    buffer_m: float = 0.0
    # Vegetation returns at or below this NDVI (from each point's own red and
    # NIR) are dropped; None keeps every vegetation-class return.
    min_ndvi: float | None = None
    lookup: bool = True


CANOPY_LAYERS: dict[str, tuple[CanopyLayer | GeodatabaseLayer, ...]] = {
    "LULUX": (
        # The cadastre's (ACT) "LiDAR 2024 - Arbres": 24.9M trees segmented
        # from the national flight of 28 February to 30 April 2024, over 30
        # points a square metre.  CC0.  The download host answers while the
        # portals in front of it do not.
        #
        # `crown_mean` is a RADIUS, though the portal calls it a crown width:
        # over 13,611 of the survey's own crown polygons the equal-area radius
        # is 0.90 of it (correlation 0.998), and its double would be 1.8.
        #
        # Every value is a string.  Some rows are published more than once, as
        # exact copies (3,000 of the file's first 24,824 rows are 1,000 trees),
        # and the odd one has no geometry but does have its `luref_x`/`luref_y`.
        # Neither happens in Luxembourg City's box: 1,006,907 rows, all
        # distinct, all with a point.
        #
        # For review only: the city's trees take no height from it until its
        # match rate is measured (docs/TREE_HEIGHT.md, "Luxembourg City").
        GeodatabaseLayer(
            label="LU_ACT_2024",
            url="https://download.data.public.lu/resources/lidar-2024-arbres/"
            "20261001-120042/act2024-lidar-trees-points.gdb.zip",
            territory="LULUX",
            crs="EPSG:2169",
            id_field="tree_uuid",
            height_field="tree_height",
            radius_field="crown_mean",
            survey_year=2024,
            licence="CC0 1.0 (Administration du cadastre et de la topographie)",
            lookup=False,
        ),
    ),
    "USBOS": (
        CanopyLayer(
            label="BOSTON_LIDAR_2024",
            layer=FeatureLayer(
                "https://gisportal.boston.gov/arcgis/rest/services/BPRD/"
                "Tree_Canopy_Data_2024/FeatureServer/12",
                timeout=180,
            ),
            # A string column on the portal; the values are decimal feet.
            height_field="Height",
            radius_field="Radius",
            geometry="point",
            survey_year=2024,
        ),
        CanopyLayer(
            label="CAMBRIDGE_LIDAR_2024",
            layer=FeatureLayer(
                "https://services1.arcgis.com/WnzC35krSYGuYov4/arcgis/rest/services/"
                "Tree_Canopy_2024/FeatureServer/0",
                timeout=180,
            ),
            height_field="Height_ft",
            radius_field="Radius",
            geometry="polygon",
            survey_year=2024,
        ),
    ),
    "USLAX": (
        # LA County Public Works' "Tree Canopy Tops 2023": 44.5M high points of
        # the county's 2023 LARIAC-7 surface model where the NDVI is green, by
        # Esri's "Trees From LiDAR" sample, off buildings and over 6 ft.  The
        # terms (AGOL item 799d631faeae4703949b0061cef7a611) allow copying,
        # adapting and redistributing, commercially too.
        #
        # `Height_1` is METRES (its floor is 1.8288, the model's 6 ft).  Its
        # `Radius` is not a crown's: it is about 5 * sqrt(Accum_1 + 1), the
        # size of the sink basin under the point, in an undocumented unit.  A
        # plain 3 m circle did better on a downtown square kilometre against
        # the USGS 2023 point cloud: 91% of matched street trees within 2 m of
        # the cloud's height, 79% with `Radius` read as feet.  See
        # docs/TREE_HEIGHT.md, "Los Angeles".
        #
        # The "2024" layer beside it is 328k points of a few areas, not the
        # county.
        CanopyLayer(
            label="LA_COUNTY_2023",
            layer=FeatureLayer(
                "https://services.arcgis.com/RmCCgQtiZLDCtblq/arcgis/rest/services/"
                "Tree_Canopy_Tops_2023/FeatureServer/0",
                timeout=180,
            ),
            height_field="Height_1",
            height_unit="m",
            radius_field=None,
            fixed_radius_m=3.0,
            geometry="point",
            survey_year=2023,
            territory="USLAX",
            record_count_factor=5,
        ),
    ),
    "USWAS": (
        # The District's own street trees, each carrying the LIDAR crown the
        # Urban Forestry Division matched to it: `MAX_CROWN_HEIGHT` (feet,
        # the crown's highest return over the ground) and `CROWN_AREA`
        # (square feet).  165k of the layer's 224k points have both.  The
        # point is the inventory trunk, so each street tree finds its own
        # crown at distance zero.  These crowns are the reason the second
        # layer has holes: see below.
        CanopyLayer(
            label="DC_UFD_LIDAR",
            layer=FeatureLayer(
                "https://maps2.dcgis.dc.gov/dcgis/rest/services/DCGIS_DATA/"
                "Urban_Tree_Canopy/MapServer/23",
                timeout=180,
            ),
            height_field="MAX_CROWN_HEIGHT",
            radius_field="CROWN_AREA",
            radius_kind="area",
            geometry="point",
            # The layer does not say which flight; DC's last is 2022.
            survey_year=2022,
            where="RETIREDDT IS NULL AND MAX_CROWN_HEIGHT > 0 AND CROWN_AREA > 0",
        ),
        # DDOT's "DC Estimated Trees": 1.23M trees off the District's 2022
        # LIDAR by Esri's "Extract Trees using Cluster Analysis", every tree
        # the Urban Forestry Division does not manage (park, federal,
        # private), with `Height` (feet) and `Width` (crown width, feet).
        # LIDAR trees within 2 m of a UFD tree were removed as duplicates,
        # which is why the UFD crowns above are staged beside them.  CC BY
        # 4.0.  Not the "DC Trees" layer (Urban_Tree_Canopy/MapServer/11):
        # that one has the same points, but its heights are i-Tree's
        # species-adjusted output (the median is half the LIDAR's) and its
        # species are imputed, so it is not read at all.  `Width` is itself
        # modelled from the height (about 0.66 x for tall trees), so for these
        # crowns the radius says no more than the height does.
        #
        # In the segment table for review, out of the lookup: the District's
        # 2024 flight (DC_LIDAR_2024 below) covers the same ground two years
        # later, from the points themselves.
        CanopyLayer(
            label="DC_LIDAR_2022",
            layer=FeatureLayer(
                "https://services.arcgis.com/neT9SoYxizqTHZPH/arcgis/rest/services/"
                "DC_Estimated_Trees/FeatureServer/0",
                timeout=180,
            ),
            height_field="Height",
            radius_field="Width",
            radius_kind="diameter",
            geometry="point",
            survey_year=2022,
            lookup=False,
        ),
    ),
}


POINT_CLOUD_SURVEYS: dict[str, PointCloudSurvey] = {
    # AHN5 (Actueel Hoogtebestand Nederland), the national flight, as TU
    # Delft's GeoTiles cuts it: sub-tiles of 1 x 1.25 km, ~250 MB of LAZ
    # each, coloured from the aerial photographs.  The Amsterdam sheets were
    # flown on 2023-03-17, leaf-off.  The ground is the PDOK prediction run's
    # (Amsterdam's boundary buffered 5 km, imagery_model/bulk_areas/
    # nlams-5km.geojson): ~660 sub-tiles.  AHN has no vegetation class: class
    # 1 ("overig") is trees and also roof edges, balconies, cars and street
    # furniture, and NDVI above 0.1 keeps the crowns and drops the buildings'
    # lattice (a 4 ha De Pijp window: 59 of the register's 71 trees within
    # 3 m of a crown top, against 683 "crowns" before the gate).
    "NL_AHN5_2023": PointCloudSurvey(
        label="NL_AHN5_2023",
        owner="NLAMS",
        year=2023,
        crs="EPSG:28992",
        ground=(2,),
        vegetation=(1,),
        tile_index="ahn5",
        buffer_m=5000.0,
        batches=17,
        licence="AHN: CC0 1.0 (Rijkswaterstaat, Het Waterschapshuis); GeoTiles sub-tiles: CC BY 4.0 (TU Delft)",
        min_ndvi=0.1,
    ),
    # The District's 2024 flight (DC OCTO, QL1, CC0 1.0), classified to ASPRS
    # (vegetation 3-5), flown on 2024-03-01, leaf-off: 328 tiles of 800 m,
    # one ~350 MB LAS each.  A tile also carries 2022 ground and building
    # points as fill, which is why the flight year is checked on vegetation
    # alone (shared/point_clouds.py).
    "DC_LIDAR_2024": PointCloudSurvey(
        label="DC_LIDAR_2024",
        owner="USWAS",
        year=2024,
        crs="EPSG:2804",
        ground=(2,),
        vegetation=(3, 4, 5),
        tile_index="dc_las_2024",
        batches=16,
        licence="CC0 1.0 (District of Columbia, OCTO)",
    ),
}

# The point-cloud staging watermark, per survey: a batch of tiles is
# re-staged when this moves (a new flight, or a change to the canopy height
# model in shared/point_clouds.py).  Its own, because re-staging means
# downloading every tile again: bumping an owner's segments must not.
LIDAR_STAGED_THROUGH: dict[str, datetime] = {
    "NL_AHN5_2023": datetime(2026, 12, 18, tzinfo=timezone.utc),
    "DC_LIDAR_2024": datetime(2026, 12, 18, tzinfo=timezone.utc),
}


def canopy_owners() -> tuple[str, ...]:
    """Every city that owns a segment table, sorted."""
    return tuple(sorted({*CANOPY_LAYERS, *(s.owner for s in POINT_CLOUD_SURVEYS.values())}))


def lookup_owners() -> tuple[str, ...]:
    """The owners whose segments give the map's trees a height; the others'
    are staged for review alone, with no lookup model or job."""
    return tuple(owner for owner in canopy_owners() if lookup_sources(owner))


def owner_layers(owner: str) -> tuple[CanopyLayer | GeodatabaseLayer, ...]:
    return CANOPY_LAYERS.get(owner, ())


def owner_point_clouds(owner: str) -> tuple[PointCloudSurvey, ...]:
    return tuple(s for s in POINT_CLOUD_SURVEYS.values() if s.owner == owner)


def lookup_sources(owner: str) -> tuple[str, ...]:
    """The surveys the owner's height lookup is rasterised from."""
    return tuple(
        [layer.label for layer in owner_layers(owner) if layer.lookup]
        + [survey.label for survey in owner_point_clouds(owner) if survey.lookup]
    )

SEGMENT_COLUMNS: dict[str, pa.DataType] = {
    "segment_id": pa.string(),
    "segment_source": pa.string(),
    "survey_year": pa.int32(),
    "latitude": pa.float64(),
    "longitude": pa.float64(),
    "height_m": pa.float64(),
    "radius_m": pa.float64(),
}
SEGMENT_SCHEMA = pa.schema(SEGMENT_COLUMNS)
# The staged segment table: the segments, and the owner they are staged under.
SEGMENT_TABLE_SCHEMA = pa.schema({"city": pa.string(), **SEGMENT_COLUMNS})

HEIGHT_COLUMNS: dict[str, pa.DataType] = {
    "city": pa.string(),
    "canopy_cell": pa.int64(),
    "canopy_crown_id": pa.string(),
    "canopy_height_m": pa.float64(),
    "canopy_crown_radius_m": pa.float64(),
    "canopy_source": pa.string(),
}
HEIGHT_SCHEMA = pa.schema(HEIGHT_COLUMNS)


# A survey table covers the ground its surveys do, not a city: Boston's holds
# Cambridge's 2024 crowns beside Boston's, because a crown on the line shades
# trees on both sides.  A city listed here reads the table of the city it
# names, and has no staging model or job of its own.
CANOPY_STAGED_WITH: dict[str, str] = {
    "USCAM": "USBOS",
    # The municipalities the AHN5 pass's ground (Amsterdam + 5 km) reaches:
    # the PDOK prediction run's nineteen.  A city on its edge (Haarlemmermeer,
    # Zaanstad) has heights on the part the pass covers and none past it.
    "NLAAM": "NLAMS",
    "NLAER": "NLAMS",
    "NLAMV": "NLAMS",
    "NLDIM": "NLAMS",
    "NLGOO": "NLAMS",
    "NLHAA": "NLAMS",
    "NLHRL": "NLAMS",
    "NLHVS": "NLAMS",
    "NLLAM": "NLAMS",
    "NLOSZ": "NLAMS",
    "NLOUD": "NLAMS",
    "NLRVE": "NLAMS",
    "NLSVT": "NLAMS",
    "NLVEL": "NLAMS",
    "NLWIM": "NLAMS",
    "NLWOM": "NLAMS",
    "NLWTL": "NLAMS",
    "NLZST": "NLAMS",
}


def height_staging_name(city_code: str) -> str:
    """The staged object's name, `{code}_canopy_height.parquet`, for the city
    whose table holds *city_code*'s crowns."""
    return f"{CANOPY_STAGED_WITH.get(city_code, city_code).lower()}_canopy_height.parquet"


def segment_staging_name(city_code: str) -> str:
    """The staged segment table, `{code}_lidar_segments.parquet`, holding *city_code*'s segments."""
    return f"{CANOPY_STAGED_WITH.get(city_code, city_code).lower()}_lidar_segments.parquet"


def chm_staging_name(survey: str, batch: int) -> str:
    """One batch of a point-cloud survey's canopy height cells."""
    return f"lidar/{survey.lower()}_chm_{batch:02d}.parquet"


# ---------------------------------------------------------------------------
# Reading the crowns
# ---------------------------------------------------------------------------


def _as_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def crown_radius_ft(source: CanopyLayer, value: float) -> float:
    """*value* of the layer's radius field as a radius, in feet."""
    if source.radius_kind == "radius":
        return value
    if source.radius_kind == "diameter":
        return value / 2
    if source.radius_kind == "area":
        return math.sqrt(value / math.pi) if value > 0 else 0.0
    raise ValueError(f"{source.label}: unknown radius_kind {source.radius_kind!r}")


# The grid a `territory` layer is read by, in degrees (~2 km): small enough
# that the cells outside a ragged boundary are skipped, large enough that most
# hold several full pages.
TERRITORY_CELL_DEG = 0.02
# Each cell is asked for with this much margin and then kept half-open, so a
# point the server reprojects onto a shared edge is read once, never twice or
# not at all.
TERRITORY_MARGIN_DEG = 1e-5

Cell = tuple[float, float, float, float]  # lon0, lat0, lon1, lat1


def territory_cells(boundary: Boundary) -> list[Cell]:
    """The grid cells that can hold a point of *boundary*: one of its edges'
    boxes reaches into the cell, or the whole cell is inside."""
    step = TERRITORY_CELL_DEG
    touched: set[tuple[int, int]] = set()
    for ring in boundary.rings:
        for (lon0, lat0), (lon1, lat1) in zip(ring, ring[1:]):
            for x in range(math.floor(min(lon0, lon1) / step), math.floor(max(lon0, lon1) / step) + 1):
                for y in range(math.floor(min(lat0, lat1) / step), math.floor(max(lat0, lat1) / step) + 1):
                    touched.add((x, y))
    lat_min, lat_max, lon_min, lon_max = boundary.box
    for x in range(math.floor(lon_min / step), math.floor(lon_max / step) + 1):
        for y in range(math.floor(lat_min / step), math.floor(lat_max / step) + 1):
            if boundary.contains((y + 0.5) * step, (x + 0.5) * step):
                touched.add((x, y))
    return [(x * step, y * step, (x + 1) * step, (y + 1) * step) for x, y in sorted(touched)]


def _layer_pages(source: CanopyLayer):
    """(features, cell) for every page of the layer; cell is None for a layer
    read whole."""
    fields = ["OBJECTID", source.height_field, *([source.radius_field] if source.radius_field else [])]
    extra = {"returnCentroid": "true", "outSR": "4326"} if source.geometry == "polygon" else {}
    page_size = None
    if source.record_count_factor > 1:
        extra["maxRecordCountFactor"] = str(source.record_count_factor)
        page_size = max_record_count(source.layer) * source.record_count_factor
    cells: list[Cell | None] = [None]
    if source.territory:
        boundary = city_boundary(source.territory)
        if boundary is None:
            raise ValueError(f"{source.label}: {source.territory} has no boundary to read the layer inside")
        cells = [*territory_cells(boundary)]
    for cell in cells:
        params = dict(extra)
        if cell:
            m = TERRITORY_MARGIN_DEG
            params.update({
                "geometry": f"{cell[0] - m:.6f},{cell[1] - m:.6f},{cell[2] + m:.6f},{cell[3] + m:.6f}",
                "geometryType": "esriGeometryEnvelope",
                "inSR": "4326",
                "spatialRel": "esriSpatialRelIntersects",
            })
        for page in iter_features(
            source.layer,
            out_fields=",".join(fields),
            where=source.where,
            return_geometry=source.geometry == "point",
            page_size=page_size,
            extra_params=params or None,
            keyset=True,
        ):
            yield page, cell


def fetch_layer_segments(source: CanopyLayer | GeodatabaseLayer) -> pa.Table:
    """One layer's crowns as centroid, height and radius, in metres.

    A polygon layer is asked for its centroids (`returnCentroid`), so neither
    shape ever crosses the wire as a ring.  Each page becomes an Arrow batch as
    it arrives: Los Angeles' millions of points as Python lists would not fit
    the worker.
    """
    if isinstance(source, GeodatabaseLayer):
        return fetch_geodatabase_segments(source)
    if (source.radius_field is None) == (source.fixed_radius_m is None):
        raise ValueError(f"{source.label}: give radius_field or fixed_radius_m, one of them")
    height_scale = {"ft": FEET_TO_METRES, "m": 1.0}[source.height_unit]
    boundary = city_boundary(source.territory) if source.territory else None
    parts: list[pa.Table] = []
    read = 0
    for page, cell in _layer_pages(source):
        columns: dict[str, list] = {name: [] for name in SEGMENT_COLUMNS}
        for feature in page:
            # Read field names in any case: Boston's portal answers OBJECTID,
            # Height and Radius as `objectid`, `height` and `radius`.
            attrs = {k.lower(): v for k, v in (feature.get("attributes") or {}).items()}
            point = feature.get("centroid") if source.geometry == "polygon" else feature.get("geometry")
            if not point:
                continue
            height = _as_float(attrs.get(source.height_field.lower()))
            if height is None:
                continue
            if source.radius_field is None:
                radius_m = source.fixed_radius_m
            else:
                radius_ft = _as_float(attrs.get(source.radius_field.lower()))
                if radius_ft is None:
                    continue
                radius_m = round(crown_radius_ft(source, radius_ft) * FEET_TO_METRES, 2)
            lat, lon = point.get("y"), point.get("x")
            if cell and not (cell[0] <= lon < cell[2] and cell[1] <= lat < cell[3]):
                continue
            if boundary and not boundary.contains(lat, lon):
                continue
            columns["segment_id"].append(f"{source.label}-{attrs['objectid']}")
            columns["segment_source"].append(source.label)
            columns["survey_year"].append(source.survey_year)
            columns["latitude"].append(lat)
            columns["longitude"].append(lon)
            columns["height_m"].append(round(height * height_scale, 2))
            columns["radius_m"].append(radius_m)
        parts.append(pa.table(columns, schema=SEGMENT_SCHEMA))
        read += parts[-1].num_rows
        print(f"{source.label}: {read} crowns read", file=sys.stderr)
    return pa.concat_tables(parts) if parts else SEGMENT_SCHEMA.empty_table()


def fetch_geodatabase_segments(source: GeodatabaseLayer) -> pa.Table:
    """One downloaded layer's crowns in its territory's bounding box, in metres."""
    import numpy as np
    from pyproj import Transformer

    from shared.gdb_table import iter_point_rows, zip_entry_chunks

    boundary = city_boundary(source.territory)
    if boundary is None:
        raise ValueError(f"{source.label}: {source.territory} has no boundary to read the layer inside")
    lat0, lat1, lon0, lon1 = boundary.box
    # Every corner projected, so the box holds all of the territory's.
    west, south, east, north = Transformer.from_crs("EPSG:4326", source.crs, always_xy=True).transform_bounds(
        lon0, lat0, lon1, lat1)

    def inside(x: float, y: float) -> bool:
        return west <= x <= east and south <= y <= north

    crowns: dict[str, tuple[float, float, float, float]] = {}
    repeats = 0
    for row in iter_point_rows(zip_entry_chunks(source.url, ".gdbtable"), inside):
        x, y = row["x"], row["y"]
        if x is None:
            x, y = _as_float(row["luref_x"]), _as_float(row["luref_y"])
            if x is None or y is None or not inside(x, y):
                continue
        height, radius = _as_float(row[source.height_field]), _as_float(row[source.radius_field])
        if height is None or radius is None:
            continue
        crown = (round(x, 3), round(y, 3), round(height, 2), round(radius, 2))
        key = row[source.id_field]
        if crowns.setdefault(key, crown) != crown:
            raise RuntimeError(f"{source.label}: {key} names two different crowns")
        repeats += 1
    repeats -= len(crowns)
    print(f"{source.label}: {len(crowns)} crowns read, {repeats} repeated rows dropped", file=sys.stderr)
    if not crowns:
        return SEGMENT_SCHEMA.empty_table()
    x, y, height, radius = np.array(list(crowns.values())).T
    lon, lat = Transformer.from_crs(source.crs, "EPSG:4326", always_xy=True).transform(x, y)
    n = len(crowns)
    return pa.table({
        "segment_id": [f"{source.label}-{key.removeprefix('tree_')}" for key in crowns],
        "segment_source": [source.label] * n,
        "survey_year": [source.survey_year] * n,
        "latitude": lat,
        "longitude": lon,
        "height_m": height,
        "radius_m": radius,
    }, schema=SEGMENT_SCHEMA)


def build_segment_table(owner: str, *, point_cloud_segments=None) -> pa.Table:
    """The owner's segment table: every layer's segments read from its portal, and
    every point-cloud survey's grown from its staged canopy height cells
    (*point_cloud_segments* overrides the latter, for tests)."""
    if owner not in canopy_owners():
        raise ValueError(f"{owner} owns no segment table; add a survey to CANOPY_LAYERS or POINT_CLOUD_SURVEYS")
    if point_cloud_segments is None:
        from shared.point_clouds import staged_survey_segments as point_cloud_segments
    parts = [fetch_layer_segments(layer) for layer in owner_layers(owner)]
    parts += [point_cloud_segments(survey) for survey in owner_point_clouds(owner)]
    crowns = pa.concat_tables([part.cast(SEGMENT_SCHEMA) for part in parts])
    if pc.count_distinct(crowns.column("segment_id")).as_py() != crowns.num_rows:
        raise RuntimeError(f"{owner} segment table repeats a segment_id")
    for label in [layer.label for layer in owner_layers(owner)] + [s.label for s in owner_point_clouds(owner)]:
        n = pc.sum(pc.equal(crowns.column("segment_source"), label)).as_py() or 0
        if n == 0:
            raise RuntimeError(f"{owner}: {label} contributed no segments")
        print(f"{owner}: {label} {n} segments", file=sys.stderr)
    city = pa.array([owner] * crowns.num_rows, pa.string())
    return crowns.add_column(0, "city", city).cast(SEGMENT_TABLE_SCHEMA)


def staged_segments(owner: str) -> pa.Table:
    """The owner's staged segment table, refused if it was staged before the
    owner's watermark (lidar-segments-{code} has not run since it moved)."""
    import pyarrow.parquet as pq

    from shared.ingest import staging_url
    from shared.point_clouds import download

    with tempfile.TemporaryDirectory() as tmp:
        path = download(staging_url(segment_staging_name(owner)), Path(tmp) / "crowns.parquet")
        table = pq.read_table(path)
    _refuse_stale(table, "canopy_staged_through", CANOPY_STAGED_THROUGH[owner], f"{owner} crowns")
    return table


def _refuse_stale(table: pa.Table, column: str, watermark: datetime, what: str) -> None:
    staged = pc.min(table.column(column)).as_py() if table.num_rows else None
    if staged is None or staged.replace(tzinfo=staged.tzinfo or timezone.utc) < watermark:
        raise RuntimeError(f"{what} were staged through {staged}, before {watermark:%Y-%m-%d}: run their job first")


# ---------------------------------------------------------------------------
# Rasterising
# ---------------------------------------------------------------------------


# Crowns rasterised at a time.  Los Angeles' 10M are read as longitude stripes
# of about this many, so the cell aggregation stays the size of Amsterdam's.
CROWNS_PER_STRIPE = 2_500_000

Stripe = tuple[int | None, int | None]  # [first, last) grid column; None is open


def height_sql(crowns: str, city_code: str, stripe: Stripe = (None, None)) -> str:
    """One row per grid cell under a crown, keyed as raw/tree_height.preql keys a tree.

    *crowns* is a relation shaped like SEGMENT_SCHEMA.  Each crown enumerates the
    cells of its bounding square, keeps those whose centre is inside its
    (clamped) circle, and each cell keeps the crown with the smallest
    distance-over-radius; ties go to the taller crown, then the lower id, so
    the build is deterministic.

    The cells carry a crown's row number, not its strings, and one `arg_min`
    picks it; the crown's fields join back after.  Four `arg_min`s over the
    strings held Amsterdam's 44M candidate cells past a 7 GB worker.

    *stripe* builds only those grid columns, from every crown reaching into
    them: the stripes of a table, in order, are the table.
    """
    first, last = stripe
    reaches = "".join([f" AND x1 >= {first}" if first is not None else "", f" AND x0 < {last}" if last is not None else ""])
    x_from = "s.x0" if first is None else f"greatest(s.x0, {first})"
    x_to = "s.x1 + 1" if last is None else f"least(s.x1 + 1, {last})"
    lat_deg, lon_deg, mult = SNAP_CELL_LAT_DEG, SNAP_CELL_LON_DEG, SNAP_CELL_LON_MULTIPLIER
    return f"""
WITH crowns AS (
    SELECT
        row_number() OVER (ORDER BY segment_id) AS idx,
        segment_id, segment_source, latitude, longitude, height_m,
        least(greatest(radius_m, {RADIUS_MIN_M}), {RADIUS_MAX_M}) AS r,
        111320.0 AS m_lat,
        111320.0 * cos(radians(latitude)) AS m_lon
    FROM {crowns}
    WHERE height_m BETWEEN {HEIGHT_MIN_M} AND {HEIGHT_MAX_M}
      AND latitude IS NOT NULL AND longitude IS NOT NULL
),
spans AS (
    SELECT *,
        CAST(floor((longitude - r / m_lon) / {lon_deg}) AS BIGINT) AS x0,
        CAST(floor((longitude + r / m_lon) / {lon_deg}) AS BIGINT) AS x1,
        CAST(floor((latitude - r / m_lat) / {lat_deg}) AS BIGINT) AS y0,
        CAST(floor((latitude + r / m_lat) / {lat_deg}) AS BIGINT) AS y1
    FROM crowns
    WHERE true{reaches}
),
cells AS (
    SELECT
        s.idx, s.height_m, s.r,
        x.x AS xi, y.y AS yi,
        sqrt(
            power(((x.x + 0.5) * {lon_deg} - s.longitude) * s.m_lon, 2)
            + power(((y.y + 0.5) * {lat_deg} - s.latitude) * s.m_lat, 2)
        ) AS d
    FROM spans s,
        LATERAL (SELECT unnest(range({x_from}, {x_to})) AS x) x,
        LATERAL (SELECT unnest(range(s.y0, s.y1 + 1)) AS y) y
),
best AS (
    SELECT xi, yi, arg_min(idx, [d / r, -height_m, idx]) AS idx
    FROM cells
    WHERE d <= r
    GROUP BY xi, yi
)
SELECT
    '{city_code}' AS city,
    b.xi * {mult} + b.yi AS canopy_cell,
    c.segment_id AS canopy_crown_id,
    c.height_m AS canopy_height_m,
    c.r AS canopy_crown_radius_m,
    c.segment_source AS canopy_source
FROM best b
JOIN crowns c ON c.idx = b.idx
ORDER BY canopy_cell
"""


def _stripes(con, relation: str, crowns: int, per_stripe: int) -> list[Stripe]:
    """Grid-column ranges covering everything, holding about *per_stripe* crowns each."""
    n = math.ceil(crowns / per_stripe)
    if n <= 1:
        return [(None, None)]
    cuts = con.execute(
        f"SELECT quantile_disc(CAST(floor(longitude / {SNAP_CELL_LON_DEG}) AS BIGINT), {[i / n for i in range(1, n)]})"
        f" FROM {relation} WHERE longitude IS NOT NULL"
    ).fetchall()[0][0]  # fetchone leaves the result open, which DuckDB 2 refuses
    edges: list[int | None] = [None, *sorted(set(cuts or [])), None]
    return list(zip(edges, edges[1:]))


def build_height_table(city_code: str, crowns: pa.Table | None = None, *, connection=None) -> pa.Table:
    """The whole lookup for one city, from its staged segment table's lookup
    surveys.  *crowns* (SEGMENT_SCHEMA) overrides the staged table."""
    import duckdb

    if crowns is None:
        staged = staged_segments(city_code)
        keep = pc.is_in(staged.column("segment_source"), pa.array(lookup_sources(city_code)))
        crowns = staged.filter(keep).select(list(SEGMENT_COLUMNS))
    spill = None
    if connection is None:
        # Spill the cell aggregation rather than hold it: Amsterdam's lookup
        # is 44M candidate cells, and the worker's cap is 7 GB.
        spill = tempfile.TemporaryDirectory()
        con = duckdb.connect(config={"memory_limit": "3GB", "temp_directory": spill.name,
                                     "preserve_insertion_order": False})
    else:
        con = connection
    con.register("crowns_in", crowns)
    parts = []
    for stripe in _stripes(con, "crowns_in", crowns.num_rows, CROWNS_PER_STRIPE):
        relation = con.sql(height_sql("crowns_in", city_code, stripe))
        part = relation.to_arrow_table() if hasattr(relation, "to_arrow_table") else relation.arrow()
        parts.append(part.cast(HEIGHT_SCHEMA))
    table = pa.concat_tables(parts)
    con.unregister("crowns_in")
    if connection is None:
        con.close()
        spill.cleanup()
    _check_cell_grain(table, city_code)
    crowns_kept = pc.count_distinct(table.column("canopy_crown_id")).as_py() if table.num_rows else 0
    print(
        f"{city_code}: {table.num_rows} canopy cells from {crowns_kept} of {crowns.num_rows} crowns",
        file=sys.stderr,
    )
    return table


def _check_cell_grain(table: pa.Table, city_code: str) -> None:
    """`canopy_cell` is the declared grain; a repeat would fan the lookup out."""
    n = table.num_rows
    distinct = pc.count_distinct(table.column("canopy_cell")).as_py() if n else 0
    if distinct != n:
        raise RuntimeError(f"{city_code} canopy table repeats {n - distinct} cell keys")


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def extract_city_height(city_code: str) -> pa.Table:
    """Build and publish one city's lookup from a workstation."""
    import pyarrow.parquet as pq

    table = build_height_table(city_code)
    name = height_staging_name(city_code)
    out = Path(tempfile.gettempdir()) / name
    pq.write_table(table, out)
    upload_staging(out, name)
    print(f"{city_code}: published {table.num_rows} rows to {name}", file=sys.stderr)
    return table
