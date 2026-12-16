#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Escondido, California's tree inventory, from the City's ArcGIS Online layer.

LICENCE: no licence stated; displayed with attribution only, not licensed for
reuse.  The layer's ArcGIS Online item (ac9caf3c7a9847b78100cc8860ddf51a,
owner `CityofEscondido`, "Tree Inventory", snippet "City of Escondido tree
inventory data (2020)") has an empty `licenseInfo`; its `accessInformation`
credits "City of Escondido, West Coast Arborists" and the service publishes
no copyright text.

Source: `TreeInventory/FeatureServer/0` on services2.arcgis.com (the City's
AGOL organisation), 53,464 rows on 2026-11-30.  The item describes it as the
City's inventory from West Coast Arborists (WCA): street, median, park and
city-facility trees, including the City-owned open space at Dixon Lake,
Lake Wohlford and Daley Ranch.  The layer is a WCA ArborAccess export:
`DBH_RANGE`, `HEIGHT_RANGE`, `ESTVALUE`, `FICTITIOUS` (a flag on the
park-style addresses) are WCA's columns.  `CREATED_*`/`LAST_EDITED_*` are
empty; the layer's `editingInfo` moves when the City reloads it.

**The id is `FACILITYID`** (`escondido-{FACILITYID}`), WCA's tree number
(7-8 digits, 7,853,171..11,489,596), non-null and distinct on all 53,464
rows (checked 2026-11-30); a repeated or missing one is dropped with a
count / refuses the build.  The layer's `GLOBALID` is also distinct, but
`OBJECTID` runs densely from 52,980 to 106,443 -- the layer was truncated and
reloaded whole at least once -- and whether a reload keeps the GlobalIDs
depends on how it is appended, whereas WCA's own tree number is carried in
the export whatever the load does.

**Which rows are trees.**  `BOTANICAL_NAME` doubles as a site type:
`Vacant site` (3,406), `Stump` (433), `Stump - not accessible` (2) and
`NONE` (1) are not trees and are dropped.  `Dead Tree` (1) and
`TREE_CONDITION = Dead` (120) are standing dead trees and stay; `Other
tree` (6) is a tree with no species (Unknown).

**Species is `BOTANICAL_NAME`**, a plain string of scientific names with
quoted cultivars (`Pyrus calleryana 'Bradford'`), `spp.` genus records and
a capital hybrid `X` (`Platanus X hispanica`), all of which the shared
sanitiser reads.  `COMMON_NAME` is not mapped.  A name that does not read as
a taxon counts as unreadable; above 1% the build is refused.

**DBH.**  `ACTUAL_DBH` is a string of whole inches set on only ~1,900 rows
(median 10, the rest blank); `DBH_RANGE` is WCA's six-inch class on every
row (`0-6`, `07-12`, ... `31+`, `---` for none).  A measured value wins;
otherwise the class midpoint, Denver's rule: the open `31+` gets its bound
plus half the common width (34).  An `ACTUAL_DBH` that is neither blank nor
a number, or a class that is not in the table, counts as unreadable; above
1% of rows the build is refused.  **`ACTUALHEIGHT` is a measured total
height in whole feet**, zero (unmeasured, nulled) on 96% of rows; where set
it is converted to metres and published as `recorded_height_m`, kept apart
from the LIDAR lookup's `height_m`: 2,083 of the 46,441 published trees
carry one (median 20 ft, 6.1 m; max 100 ft; 2026-12-16).  `HEIGHT_RANGE`,
WCA's height class, is not read.  No planting date or crown spread is
recorded.

Geometry is stored in California State Plane VI feet (EPSG 2230) and read in
WGS84 (`outSR=4326`); it agrees with the layer's own `LATITUDE`/`LONGITUDE`
columns to ~1.3 m.
"""

import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.ingest import (  # noqa: E402
    enforce_tree_schema,
    sanitize_species,
    stream_to_table,
    validate_coordinates,
)

SOURCE_URL = (
    "https://services2.arcgis.com/eJcVbjTyyZIzZ5Ye/arcgis/rest/services/"
    "TreeInventory/FeatureServer/0"
)
LAYER = FeatureLayer(SOURCE_URL, timeout=180)
OUT_FIELDS = "OBJECTID,FACILITYID,BOTANICAL_NAME,ACTUAL_DBH,DBH_RANGE,ACTUALHEIGHT"
ID_PREFIX = "escondido"

# `BOTANICAL_NAME` values (lower-cased) that are a site, not a tree.
NOT_TREE_SPECIES = frozenset({"vacant site", "stump", "stump - not accessible", "none"})
# Names that are a tree the inventory could not name: not counted unreadable.
UNKNOWN_VALUES = frozenset({"other tree", "dead tree"})

# WCA's `DBH_RANGE` classes (inches) -> class midpoint.  `---` is no class.
DBH_CLASS_MIDPOINT_IN: dict[str, float] = {
    "0-6": 3.0,
    "07-12": 9.5,
    "13-18": 15.5,
    "19-24": 21.5,
    "25-30": 27.5,
    "31+": 34.0,
}
NO_DBH_CLASS = frozenset({"---", ""})

MAX_UNPARSED_SHARE = 0.01
FEET_TO_METRES = 0.3048


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).replace("\xa0", " ").split())
    return text or None


class Counts:
    no_id = 0
    no_geometry = 0
    rows = 0
    dropped: Counter = Counter()
    unparsed_species: Counter = Counter()
    unparsed_dbh: Counter = Counter()
    dbh_source: Counter = Counter()


COUNTS = Counts()
_SEEN_IDS: set[str] = set()


def facility_id(attrs: dict) -> str | None:
    value = clean(attrs.get("FACILITYID"))
    return value if value and value.isdigit() else None


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    botanical = (clean(attrs.get("BOTANICAL_NAME")) or "").lower()
    if botanical in NOT_TREE_SPECIES:
        COUNTS.dropped[clean(attrs.get("BOTANICAL_NAME"))] += 1
        return False
    fid = facility_id(attrs)
    if fid is None:
        COUNTS.no_id += 1
        return False
    if fid in _SEEN_IDS:
        raise RuntimeError(f"Escondido ingest: FACILITYID {fid} is repeated")
    _SEEN_IDS.add(fid)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def parse_species(value) -> str | None:
    """`BOTANICAL_NAME` for the shared sanitiser, counting unreadable names.

    Examples:
        "Pyrus calleryana 'Bradford'" -> "Pyrus calleryana 'Bradford'"
        "Other tree"                  -> "Other tree"  (Unknown downstream)
        None                          -> None
    """
    name = clean(value)
    if name is None:
        return None
    if name.lower() not in UNKNOWN_VALUES and sanitize_species(name) is None:
        COUNTS.unparsed_species[name] += 1
    return name


def parse_dbh(actual, band) -> float | None:
    """A measured `ACTUAL_DBH` (inches), else the `DBH_RANGE` class midpoint.

    Examples:
        "10", "07-12" -> 10.0
        " ", "13-18"  -> 15.5
        " ", "31+"    -> 34.0
        None, "---"   -> None
    """
    measured = clean(actual)
    if measured is not None:
        try:
            value = float(measured)
        except ValueError:
            COUNTS.unparsed_dbh[f"ACTUAL_DBH {measured}"] += 1
        else:
            if value > 0:
                COUNTS.dbh_source["measured"] += 1
                return value
    cls = clean(band) or ""
    if cls in NO_DBH_CLASS:
        COUNTS.dbh_source["none"] += 1
        return None
    if cls not in DBH_CLASS_MIDPOINT_IN:
        COUNTS.unparsed_dbh[f"DBH_RANGE {cls}"] += 1
        return None
    COUNTS.dbh_source["class midpoint"] += 1
    return DBH_CLASS_MIDPOINT_IN[cls]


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
    dbh: list[float | None] = []
    heights: list[float | None] = []

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        tree_id.append(f"{ID_PREFIX}-{facility_id(attrs)}")
        species.append(parse_species(attrs.get("BOTANICAL_NAME")))
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(parse_dbh(attrs.get("ACTUAL_DBH"), attrs.get("DBH_RANGE")))
        feet = attrs.get("ACTUALHEIGHT")
        heights.append(round(feet * FEET_TO_METRES, 2) if feet is not None and feet > 0 else None)
    COUNTS.rows += len(tree_id)

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USESC"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
        "recorded_height_m": pa.array(heights, type=pa.float64()),
    })


def check_unparsed(what: str, counts: Counter) -> None:
    unparsed = sum(counts.values())
    if unparsed:
        print(
            f"Escondido ingest: {unparsed} unreadable {what}: {counts.most_common(10)}",
            file=sys.stderr,
        )
    if COUNTS.rows and unparsed / COUNTS.rows > MAX_UNPARSED_SHARE:
        raise RuntimeError(
            f"Escondido ingest: {unparsed} of {COUNTS.rows} {what} unreadable; "
            "the layer's format has changed"
        )


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Escondido OpenData")
    dropped = ", ".join(f"{n:,} {why}" for why, n in COUNTS.dropped.most_common())
    print(
        f"Escondido ingest: dropped {sum(COUNTS.dropped.values()):,} rows that are "
        f"not trees ({dropped}), {COUNTS.no_id} with no FACILITYID, "
        f"{COUNTS.no_geometry} with no geometry; dbh from {dict(COUNTS.dbh_source)}",
        file=sys.stderr,
    )
    check_unparsed("species names", COUNTS.unparsed_species)
    check_unparsed("diameters", COUNTS.unparsed_dbh)
    table = validate_coordinates(table, city="Escondido", city_code="USESC")
    table = enforce_tree_schema(
        table, city="Escondido", data_source="ESCONDIDO_OPENDATA"
    )
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
