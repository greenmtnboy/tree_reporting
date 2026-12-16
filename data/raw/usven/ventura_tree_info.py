#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Ventura (City of San Buenaventura), California's street tree inventory.

Licence: none stated; displayed with attribution only, not licensed for
reuse.  The item's `licenseInfo` is a disclaimer, not a licence: "This
dataset is a product of the City of San Buenaventura, California. Although
reasonable efforts have been made to ensure its accuracy, the City of San
Buenaventura cannot guarantee its accuracy."
(https://www.arcgis.com/home/item.html?id=ca347cdaaf64404188cfd88a3b053f61).
It does not forbid redistribution.

Source: "OpenData_AssetsOther_Trees" (ArcGIS item
ca347cdaaf64404188cfd88a3b053f61, owner `SiteAdmin_CityOfVentura`, "Street
trees in the City of Ventura, CA"), a hosted FeatureServer layer: 47,388
rows on 2026-11-30, all `SOURCE = WCA, Inc.` (the City's tree contractor,
West Coast Arborists).  Stored in EPSG:2229 and read as WGS84 (`outSR=4326`).
Every row's `DATE` and `last_edited_date` is 2026-11-24 (a whole-layer
recalculation), so neither is a planting date; the layer has none.

**Which rows are trees.**  `BOTANICAL` records the empty sites as values:
`Vacant site` (15,858 in Nov 2026), `Unsuitable site` (795), `Stump` (532),
`Stump - not accessible`, `Tree site deleted` and `Tree site does not exist`;
all are dropped with a logged count.  A named tree whose `MAINTENANC` is
`Removal-Stump` (13) is a stump awaiting grinding and is dropped too.
**Unlocated rows.**  A row the contractor never placed has `LATITUDE` and
`LONGITUDE` 0, and its geometry is a parking point in the sea 6.8 km
south-west of the city (-119.3507, 34.2234): 702 rows in Nov 2026, 701 of
them `STREET = ARROYO VERDE PARK` (the park's trees, inventoried by name but
not by position).  They are dropped with a logged count; every placed row's
`LATITUDE`/`LONGITUDE` agrees with its geometry to within 0.005 degrees.
`CONDITION` `Dead` stays (a dead tree is a tree); trees marked `Not City
Maintained` are trees and are kept.

**The id is the GlobalID** (`ventura-{guid}`), non-null and distinct on all
47,388 rows; a repeated GlobalID refuses the build.  Most rows were created
on 2025-03-25 and have kept their GlobalID through the 2026 recalculation.
`TREEID` (= `INVENTORYI`, the contractor's inventory number) is also unique,
and OBJECTIDs run 1..2,878,890 with gaps.

**Species is `BOTANICAL`**, a Latin name with the cultivar quoted
(`Magnolia grandiflora 'Little Gem'`), which the shared hygiene splits.
`Other tree` and `Unknown` name no taxon and publish Unknown; the condition
note in `Pinus radiata with pitch canker` is stripped.  `COMMON` is the
upper-cased common name and is not read.

**DBH is in inches.**  `DBH_ACTUAL` (an integer, 0 on ~42% of rows) is the
measured diameter and wins where positive; its values sit inside the
`DBH_RANGE` class on nearly every row, which is how the unit was checked.
Otherwise `DBH_RANGE`, a 6-inch class (`0-6`, `07-12`, ... `25-30`, `31+`),
is read as the class midpoint (Oxnard's rule); the open top class takes 34 in
(half a band past its floor).  `---` is no measurement.  An unseen class
counts as unreadable, and more than 1% unreadable refuses the build.
**`HEIGHT_ACT` is the measured total height in whole feet** (about 26,400
trees on 2026-12-16, median 30 ft; its values sit inside the `HEIGHT_RAN`
class, which is how the unit was checked), converted to metres and published
as `recorded_height_m`; 0 is unmeasured and nulled, and the six slips past
60 m (335 to 1,200 ft) fall to the shared height guard.  `HEIGHT_RAN` is a
15-ft class and is not read.  `CROWN_ACT` is 0 on every row, so there is no
crown spread.
"""

import re
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features
from shared.ingest import (
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://services.arcgis.com/dBVj4EXO3IdRPOqb/arcgis/rest/services/"
    "OpenData_AssetsOther_Trees/FeatureServer/0",
    timeout=180,
)
OUT_FIELDS = (
    "OBJECTID,GlobalID,BOTANICAL,DBH_ACTUAL,DBH_RANGE,MAINTENANC,LATITUDE,LONGITUDE,"
    "HEIGHT_ACT"
)
FEET_TO_METRES = 0.3048
ID_PREFIX = "ventura"

# Refuse to publish when more than this share of rows cannot be read.
MAX_UNPARSED_SHARE = 0.01

# `BOTANICAL` values (lower-cased) that are sites, not trees.
NOT_TREES = frozenset({
    "vacant site",
    "unsuitable site",
    "stump",
    "stump - not accessible",
    "tree site deleted",
    "tree site does not exist",
})
# `MAINTENANC` values that say a named row is a stump, not a tree.
STUMP_MAINTENANCE = frozenset({"removal-stump"})
# `BOTANICAL` values that name no taxon: the tree publishes Unknown.
NO_TAXON = frozenset({"other tree", "unknown"})
# Notes appended to a Latin name, stripped before the shared hygiene.
NAME_NOTES = re.compile(r"\s+with\s+.*$", re.IGNORECASE)

DBH_CLASS = re.compile(r"^\s*(\d+)\s*-\s*(\d+)\s*$")
OPEN_TOP = {"31+": 34.0}
NO_DBH = frozenset({"---"})


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).replace("‘", "'").replace("’", "'").split())
    return text or None


class Counts:
    no_geometry = 0
    unlocated = 0
    no_id = 0
    sites: Counter = Counter()
    stumps = 0
    rows = 0
    unparsed_dbh: Counter = Counter()
    measured = 0
    banded = 0


COUNTS = Counts()
SEEN_IDS: set[str] = set()


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    botanical = clean(attrs.get("BOTANICAL"))
    if botanical and botanical.lower() in NOT_TREES:
        COUNTS.sites[botanical] += 1
        return False
    if (clean(attrs.get("MAINTENANC")) or "").lower() in STUMP_MAINTENANCE:
        COUNTS.stumps += 1
        return False
    guid = str(attrs.get("GlobalID") or "").strip().strip("{}").lower()
    if not guid:
        COUNTS.no_id += 1
        return False
    if guid in SEEN_IDS:
        raise RuntimeError(f"Ventura ingest: GlobalID {guid} is repeated")
    SEEN_IDS.add(guid)
    if not attrs.get("LATITUDE") or not attrs.get("LONGITUDE"):
        COUNTS.unlocated += 1
        return False
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def species_of(attrs: dict) -> str | None:
    """The species value of a kept row, before the shared hygiene.

    Examples:
        "Magnolia grandiflora 'Little Gem'" -> "Magnolia grandiflora 'Little Gem'"
        "Pinus radiata with pitch canker"   -> "Pinus radiata"
        "Other tree"                        -> None
    """
    botanical = clean(attrs.get("BOTANICAL"))
    if botanical is None or botanical.lower() in NO_TAXON:
        return None
    return NAME_NOTES.sub("", botanical) or None


def dbh_inches(attrs: dict) -> float | None:
    """Measured `DBH_ACTUAL` if positive, else the `DBH_RANGE` class midpoint.

    Examples:
        DBH_ACTUAL 12, DBH_RANGE "07-12" -> 12.0
        DBH_ACTUAL 0,  DBH_RANGE "13-18" -> 15.5
        DBH_ACTUAL 0,  DBH_RANGE "31+"   -> 34.0
        DBH_ACTUAL 0,  DBH_RANGE "---"   -> None
    """
    actual = attrs.get("DBH_ACTUAL")
    if isinstance(actual, (int, float)) and actual > 0:
        COUNTS.measured += 1
        return float(actual)
    band = clean(attrs.get("DBH_RANGE"))
    if band is None or band in NO_DBH:
        return None
    if band in OPEN_TOP:
        COUNTS.banded += 1
        return OPEN_TOP[band]
    match = DBH_CLASS.match(band)
    if match is None:
        COUNTS.unparsed_dbh[band] += 1
        return None
    COUNTS.banded += 1
    return (int(match.group(1)) + int(match.group(2))) / 2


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
    height: list[float | None] = []

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        guid = str(attrs["GlobalID"]).strip().strip("{}").lower()
        COUNTS.rows += 1
        tree_id.append(f"{ID_PREFIX}-{guid}")
        species.append(species_of(attrs))
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(dbh_inches(attrs))
        feet = attrs.get("HEIGHT_ACT")
        height.append(round(float(feet) * FEET_TO_METRES, 2) if feet is not None and feet > 0 else None)

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USVEN"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
        "recorded_height_m": pa.array(height, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Ventura OpenData")
    print(
        f"Ventura ingest: dropped sites {dict(COUNTS.sites)}, {COUNTS.stumps} named "
        f"trees marked Removal-Stump, {COUNTS.no_id} with no GlobalID, "
        f"{COUNTS.no_geometry} with no geometry, {COUNTS.unlocated} unlocated "
        "(LATITUDE/LONGITUDE 0, parked offshore)",
        file=sys.stderr,
    )
    print(
        f"Ventura ingest: DBH measured on {COUNTS.measured:,} trees, from its class "
        f"on {COUNTS.banded:,}",
        file=sys.stderr,
    )
    unparsed = sum(COUNTS.unparsed_dbh.values())
    if unparsed:
        print(
            f"Ventura ingest: {unparsed} DBH classes unreadable: "
            f"{COUNTS.unparsed_dbh.most_common(10)}",
            file=sys.stderr,
        )
    if COUNTS.rows and unparsed / COUNTS.rows > MAX_UNPARSED_SHARE:
        raise RuntimeError(
            f"Ventura ingest: {unparsed} of {COUNTS.rows} DBH classes unreadable; "
            "the DBH_RANGE format has changed"
        )
    table = validate_coordinates(table, city="Ventura", city_code="USVEN")
    table = enforce_tree_schema(
        table, city="Ventura", data_source="VENTURA_OPENDATA"
    )
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
