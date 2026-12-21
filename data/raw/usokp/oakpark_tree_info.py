#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""The Village of Oak Park, Illinois' tree inventory.

Licence: none stated; displayed with attribution only, not licensed for
reuse.  The item's `licenseInfo` is empty; its `accessInformation` is a
credit, not a licence: "This data's schema is from Graf Tree Care. It is
maintained by Oak Park Forestry Division and Graf Tree Care."
(https://www.arcgis.com/home/item.html?id=402e05e1ced64931b8908178c095bd0f).
The item's description, "DO NOT DELETE! This layer is to solely be used for
viewing purposes in myGIS by MGP.", is a note to the Village's own GIS staff
(MGP, the Village's GIS consultant, reads it into myGIS) about what the view
is for, not a term of use: it names no reader and forbids no
redistribution.  The Village publishes the same rows to the public in a
second view of the same layer, `VOP_TreeInventory_PUBLICVIEW` (item
792e798104b140c3b8063e86dc09d991, "VOP tree inventory public view for
inventory map and data download"), behind its "Oak Park Tree Inventory"
dashboard; it carries no licence either.

Source: "Graf Tree Data Sharing" (ArcGIS item
402e05e1ced64931b8908178c095bd0f, owner `gjones_OakParkIL`, the Village's
forestry account in its own `OakParkIL` organisation), the hosted view
`VOP_Trees_6_2_21_Viewing/FeatureServer/0` over the Village's master tree
layer `VOP_Trees_6_2_21`; Graf Tree Care is the Village's forestry
contractor.  18,548 rows on 2026-12-18 (`dataLastEditDate` 2026-12-18), all
inside the Village (-87.806..-87.774, 41.865..41.909: Harlem to Austin,
North Avenue to Roosevelt).  Read as WGS84 (`outSR=4326`).  The public
download view has 70 rows more, which are this view's filter at work: it
drops only `ITEM_TYPE = 'REMOVED'`, so its extra rows are the stumps and
planting sites, still carrying the species of the tree that stood there,
with no column to tell them apart.  This view is the trees.

**Which rows are trees.**  The view's definition is `ITEM_TYPE` =
`PARKWAY TREE` (18,410 on 2026-12-18) or `INTERIOR TREE` (138, trees on
Village land off the parkway); the domain's other codes (`REMOVED`,
`STUMP`, `PLANTING SITE`) are filtered out at the server, and a row that
ever carries one here is dropped with a logged count anyway.  **A tree
removed after its last inventory** (`REMOVED_DATE` later than `INV_DATE`,
compared as instants) is dropped: two rows on 2026-12-18, a redbud
inventoried in 2021 and removed 2024-09-12, and a swamp white oak whose
removal was entered on the day of its inventory, after it.  `REMOVED_DATE`
is set on five rows; on the other three the site was inventoried again
after the removal, so the date belongs to the tree the current one
replaced.  Trees awaiting removal (`MAINT_REQ` `REMOVE`, `REMOVE/GRIND`: 14) are
standing and stay; so do `CONDITION` 5 trees (12).  Every row has a point.

**The id is the GlobalID** (`oakpark-{guid}`), non-null and distinct on all
18,548 rows, and shared with the public view's rows (same GlobalID, same
OBJECTID), so it is the master layer's; a repeated GlobalID refuses the
build.  `NEW_TREE_ID`, the Village's tree number, repeats on 11 pairs, and
`OLD_TREE_ID` is null on 2,135 rows, so neither is the id.

**Species is `SPP_LATIN`**, a coded Latin name (162 codes; `SPP_COMMON`, the upper-cased
common name, is not read), some with a quoted cultivar
(`Acer x freemanii 'Jeffersred'`, `Ulmus 'Homestead'`), which the shared
hygiene splits.  Its misspellings (`Syringia`, `Circidiphyllum`) are folded
by the shared tables.  `UNKNOWN` (5) publishes Unknown.  `VARIETY` is a
free-text note; where `SPP_LATIN` carries no cultivar and `VARIETY` is a
single quoted name (`'Crimson King'`, `'Skyline'`), it is the tree's
`cultivar`.  Unquoted `VARIETY` text mixes trade names with notes
(`female`, `columnar`, `Silver Linden`, `not Apple, it's an edible Pear
tree`) and is not read.

**`STEMS` is the stem count** (1 on 18k trees, 2-20 on about 500),
published as `stem_count`.  **A multi-stem tree's `DBH` is its stems'
sum**: within a species, multi-stem trees run 1.16x a single tree's
diameter at three stems and 1.68x at five or more -- the sum's curve, where
the combined diameter's is flat near 0.9x (docs/MULTI_STEM.md, 2026-12-21).
It is published as the combined diameter, the sum over the square root of
the count; the 100-inch slip guard below reads the recorded value.

**DBH is `DBH`, whole inches** (median 14, 1..111, never null or 0 on
2026-12-18; Graf's US unit).  A DBH past 100 inches is a slip and is
nulled with a count: one on 2026-12-18, a 111-inch honeylocust 30 ft tall
(the next largest are 60-70-inch American elms 70 ft tall).  **`PLANTED_DATE`** is a real planting date: 3,290 trees, all
planted 2018-05-31..2026-09-09, in the spring and autumn planting seasons,
median DBH 3 inches; stored as UTC instants entered by day, read as the
Village's local (UTC-6) date.  It is null where the tree predates the
current system.  **`HEIGHT` is the total height in feet, recorded to the
nearest 10 ft** (codes 5, 10, ... 90; none 0 or null; median 40 ft): a
field estimate per tree, not a class with a range, converted to metres as
`height_m`.  **`SPREAD` is the crown spread in feet, to the nearest 10 ft**
(same codes; one 0, nulled), converted to metres as `crown_width_m`.
`CROWN_START` (the crown's base height) is not a canonical column.
"""

import re
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_ms_to_datetime, esri_point, iter_features
from shared.diameters import combined_from_sum, stem_count
from shared.ingest import (
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://services5.arcgis.com/aymthbPDQOcCnuwg/arcgis/rest/services/"
    "VOP_Trees_6_2_21_Viewing/FeatureServer/0",
    timeout=180,
)
OUT_FIELDS = (
    "OBJECTID,GlobalID,ITEM_TYPE,SPP_LATIN,VARIETY,DBH,HEIGHT,SPREAD,"
    "PLANTED_DATE,INV_DATE,REMOVED_DATE,STEMS"
)
FEET_TO_METRES = 0.3048
ID_PREFIX = "oakpark"
# The Village's local time, for the planting dates' calendar day (standard
# time; a summer entry after 23:00 local would land a day early).
LOCAL_OFFSET = timedelta(hours=-6)
# A DBH past this many inches is a typing slip, nulled.
MAX_DBH_INCHES = 100

# `ITEM_TYPE` codes that are trees; the domain's others are sites.
TREE_TYPES = frozenset({"PARKWAY TREE", "INTERIOR TREE"})
# `SPP_LATIN` values that name no taxon: the tree publishes Unknown.
NO_TAXON = frozenset({"unknown"})
# `VARIETY` read as a cultivar only when it is one quoted name.
QUOTED_CULTIVAR = re.compile(r"^'+([^']+?)'+$")


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(
        str(value).replace("‘", "'").replace("’", "'").replace('"', "'").split()
    )
    return text or None


class Counts:
    sites: Counter = Counter()
    removed = 0
    no_id = 0
    no_geometry = 0
    rows = 0
    planted = 0
    cultivar_from_variety = 0
    dbh_slips = 0


COUNTS = Counts()
SEEN_IDS: set[str] = set()


def guid_of(attrs: dict) -> str:
    return str(attrs.get("GlobalID") or "").strip().strip("{}").lower()


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    item = clean(attrs.get("ITEM_TYPE"))
    if item not in TREE_TYPES:
        COUNTS.sites[item] += 1
        return False
    removed, inventoried = attrs.get("REMOVED_DATE"), attrs.get("INV_DATE")
    if removed and (not inventoried or removed > inventoried):
        COUNTS.removed += 1
        return False
    guid = guid_of(attrs)
    if not guid:
        COUNTS.no_id += 1
        return False
    if guid in SEEN_IDS:
        raise RuntimeError(f"Oak Park ingest: GlobalID {guid} is repeated")
    SEEN_IDS.add(guid)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def species_of(attrs: dict) -> str | None:
    """The species value of a kept row, before the shared hygiene.

    Examples:
        "Acer x freemanii 'Jeffersred'" -> "Acer x freemanii 'Jeffersred'"
        "Ulmus 'Regal\\""                -> "Ulmus 'Regal'"
        "UNKNOWN"                       -> None
    """
    latin = clean(attrs.get("SPP_LATIN"))
    if latin is None or latin.lower() in NO_TAXON:
        return None
    return latin


def cultivar_of(attrs: dict) -> str | None:
    """`VARIETY` as the cultivar, only where `SPP_LATIN` names none.

    Examples:
        SPP_LATIN "Acer platanoides", VARIETY "'Crimson King'" -> "Crimson King"
        SPP_LATIN "Ulmus 'Homestead'", VARIETY "''Homestead'"  -> None (the name's own)
        SPP_LATIN "Ginkgo biloba",    VARIETY "(female)"       -> None
    """
    if "'" in (clean(attrs.get("SPP_LATIN")) or ""):
        return None
    match = QUOTED_CULTIVAR.match(clean(attrs.get("VARIETY")) or "")
    if match is None:
        return None
    COUNTS.cultivar_from_variety += 1
    return match.group(1).strip()


def feet_to_metres(value) -> float | None:
    if isinstance(value, (int, float)) and value > 0:
        return round(float(value) * FEET_TO_METRES, 2)
    return None


def dbh_inches(value) -> float | None:
    """`DBH` in inches; 0 is unmeasured and a value past 100 inches a slip."""
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    if value > MAX_DBH_INCHES:
        COUNTS.dbh_slips += 1
        return None
    return float(value)


def planted_on(value) -> date | None:
    stamp = esri_ms_to_datetime(value)
    if stamp is None:
        return None
    COUNTS.planted += 1
    return (stamp + LOCAL_OFFSET).date()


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
    cultivar: list[str | None] = []
    plant_date: list[date | None] = []
    latitude: list[float] = []
    longitude: list[float] = []
    dbh: list[float | None] = []
    height: list[float | None] = []
    crown: list[float | None] = []
    stems: list[int | None] = []

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        COUNTS.rows += 1
        tree_id.append(f"{ID_PREFIX}-{guid_of(attrs)}")
        species.append(species_of(attrs))
        cultivar.append(cultivar_of(attrs))
        plant_date.append(planted_on(attrs.get("PLANTED_DATE")))
        latitude.append(lat)
        longitude.append(lon)
        count = stem_count(attrs.get("STEMS"))
        stems.append(count)
        dbh.append(combined_from_sum(dbh_inches(attrs.get("DBH")), count))
        height.append(feet_to_metres(attrs.get("HEIGHT")))
        crown.append(feet_to_metres(attrs.get("SPREAD")))

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USOKP"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "cultivar": pa.array(cultivar, type=pa.string()),
        "plant_date": pa.array(plant_date, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
        "height_m": pa.array(height, type=pa.float64()),
        "crown_width_m": pa.array(crown, type=pa.float64()),
        "stem_count": pa.array(stems, type=pa.int32()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Oak Park OpenData")
    print(
        f"Oak Park ingest: dropped sites {dict(COUNTS.sites)}, {COUNTS.removed} "
        f"removed after their last inventory, {COUNTS.no_id} with no GlobalID, "
        f"{COUNTS.no_geometry} with no geometry",
        file=sys.stderr,
    )
    print(
        f"Oak Park ingest: {COUNTS.rows:,} trees, {COUNTS.planted:,} with a planting "
        f"date, {COUNTS.cultivar_from_variety:,} with a cultivar from VARIETY, "
        f"{COUNTS.dbh_slips} DBH past {MAX_DBH_INCHES} inches nulled",
        file=sys.stderr,
    )
    table = validate_coordinates(table, city="Oak Park", city_code="USOKP")
    return enforce_tree_schema(table, city="Oak Park", data_source="OAK_PARK_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
