#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Beverly Hills, California's city tree inventory.

Licence: none stated; displayed with attribution only, not licensed for
reuse.  The item's `licenseInfo` is a disclaimer, not a licence: "This
product has been provided by the City of Beverly Hills on as as-is basis for
informational purposes. No warranty is made by the City of Beverly Hills
regarding specific accuracy, completeness, or fitness for any particular
purpose or use of any data made available on the City's Open Data Portal.
The City reserves the right to discontinue availability of content on the
Open Data Portal at any time and for any reason."
(https://www.arcgis.com/home/item.html?id=fdf9005441a947a482175f7e5e0f3762).
It does not forbid redistribution.  `accessInformation`: "City of Beverly
Hills IT and Urban Forest Division".

Source: "Trees of Beverly Hills" (ArcGIS item
fdf9005441a947a482175f7e5e0f3762, owner `Open_Data_Administrator`, the
City's open data account), the `Trees` layer of
`OD/OpenData_BeverlyHillsGeoHub/FeatureServer/1` on the City's own server
gis.beverlyhills.org: 27,468 points on 2026-12-18, stored in EPSG:2229 and
read as WGS84 (`outSR=4326`).  The layer has three columns and nothing else:
`OBJECTID`, `BOTANICAL` and `COMMON` -- no id, no size, no date, no status,
no `editingInfo`.  The rows are the City's contractor's (West Coast
Arborists) inventory: the empty-site values are WCA's.  Every row has a
geometry, and all of them fall within the City's envelope; 125 (48 of them
vacant sites) stand just past the City's own boundary line (layer 0 of the
same service), on the border streets, for the boundary clip to settle.

**Which rows are trees.**  `BOTANICAL` records the empty sites as values:
`Vacant site` (3,085 on 2026-12-18), `Stump` (250), `Poor planting site`
(11) and `No Replant` (1); all are dropped with a logged count.  `Dead Tree`
(7) is a tree and stays, as Unknown.  `Other tree` (11) and `No primary
species` (26) name no taxon and publish Unknown; `WCA worked on private
tree` (10) is a private tree the contractor pruned, a tree all the same, and
publishes Unknown too.  `Palm spp.` (9) goes to the shared hygiene, which
owns the Palm sentinel.

**The id is the rounded coordinate** (`beverlyhills-{lon}_{lat}`,
`coordinate_tree_id`).  The layer has no GlobalID (`globalIdField` is
empty) and no asset number, and its OBJECTIDs run 1..27,468 with no gap: a
layer reloaded whole (the item was last modified 2024-06-23), so OBJECTID
is a row number.  Trees sharing a 7 dp point (255 rows at 102 points on
2026-12-18, after the empty sites are dropped; 16 at one point on North
Rexford Drive by City Hall) cannot be told apart and are all dropped
(`drop_stacked_coordinates` with no `identical` columns): without a size,
the same species at one point is a planting group parked on one coordinate
as often as a repeat -- 13 Washingtonia robusta at one point is a row of
palms, not one palm.  A further 80 trees stand inside Los Angeles's
territory and fall to `validate_coordinates`; 23,786 trees publish.

**Species is `BOTANICAL`**, a Latin name with the cultivar quoted
(`Ficus microcarpa 'Nitida'`, `Platanus X hispanica 'Bloodgood'`), which
the shared hygiene splits; `Quercus spp.` and the other `spp.` rows are
genus-only.  `COMMON` is the upper-cased common name and is not read.

**No DBH, no height, no planting date, no crown**: the layer carries none, so
`diameter_at_breast_height` and `plant_date` are null on every row.
"""

import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features
from shared.ingest import (
    coordinate_tree_id,
    drop_stacked_coordinates,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://gis.beverlyhills.org/arcgis/rest/services/OD/"
    "OpenData_BeverlyHillsGeoHub/FeatureServer/1",
    timeout=180,
)
OUT_FIELDS = "OBJECTID,BOTANICAL"
ID_PREFIX = "beverlyhills"

# `BOTANICAL` values (lower-cased) that are sites, not trees.
NOT_TREES = frozenset({
    "vacant site",
    "stump",
    "poor planting site",
    "no replant",
})
# `BOTANICAL` values that name no taxon: the tree publishes Unknown.
NO_TAXON = frozenset({
    "other tree",
    "no primary species",
    "dead tree",
    "wca worked on private tree",
})


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).replace("‘", "'").replace("’", "'").split())
    return text or None


class Counts:
    no_geometry = 0
    sites: Counter = Counter()
    no_taxon: Counter = Counter()


COUNTS = Counts()


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    botanical = clean(attrs.get("BOTANICAL"))
    if botanical and botanical.lower() in NOT_TREES:
        COUNTS.sites[botanical] += 1
        return False
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def species_of(attrs: dict) -> str | None:
    """The species value of a kept row, before the shared hygiene.

    Examples:
        "Ficus microcarpa 'Nitida'" -> "Ficus microcarpa 'Nitida'"
        "Dead Tree"                 -> None
        "No primary species"        -> None
    """
    botanical = clean(attrs.get("BOTANICAL"))
    if botanical is None:
        return None
    if botanical.lower() in NO_TAXON:
        COUNTS.no_taxon[botanical] += 1
        return None
    return botanical


def iter_chunks():
    yield from iter_features(
        LAYER,
        out_fields=OUT_FIELDS,
        return_geometry=True,
        out_sr=4326,
        order_by="OBJECTID",
    )


def transform(features: list[dict]) -> pa.Table:
    tree_id: list[str] = []
    species: list[str | None] = []
    latitude: list[float] = []
    longitude: list[float] = []

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        tree_id.append(coordinate_tree_id(ID_PREFIX, lon, lat))
        species.append(species_of(attrs))
        latitude.append(lat)
        longitude.append(lon)

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USBVH"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array([None] * n, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Beverly Hills OpenData")
    print(
        f"Beverly Hills ingest: dropped sites {dict(COUNTS.sites)}, "
        f"{COUNTS.no_geometry} with no geometry; published Unknown "
        f"{dict(COUNTS.no_taxon)}",
        file=sys.stderr,
    )
    table = drop_stacked_coordinates(table, label="Beverly Hills")
    table = validate_coordinates(table, city="Beverly Hills", city_code="USBVH")
    return enforce_tree_schema(table, city="Beverly Hills", data_source="BEVERLY_HILLS_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
