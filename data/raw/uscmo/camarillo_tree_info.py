#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Camarillo, California's street tree inventory.

Licence: none stated; displayed with attribution only, not licensed for
reuse.  The item's `licenseInfo` and `accessInformation` are both empty and
its description is only "Camarillo Trees"
(https://www.arcgis.com/home/item.html?id=788757ea49dc48b4bbde3f55d968c908).
Nothing forbids redistribution.

Source: "Trees" (ArcGIS item 788757ea49dc48b4bbde3f55d968c908, owner
`camgis`, the City of Camarillo's GIS account), a hosted FeatureServer layer:
27,915 rows on 2026-12-18, every one `SOURCE = WCA, Inc.` (West Coast
Arborists, the contractor that also inventories Oxnard and Ventura, and the
same column layout).  Stored in EPSG:2229 and read as WGS84 (`outSR=4326`).
The layer's `dataLastEditDate` is 2025-08-28, but the inventory itself is
older: every row's `DATE` falls between 2011-06-22 and 2012-03-30, the
survey's visit date.  That is not a planting date, and the layer has none.
`MAINT_BY` says who maintains the tree (`CITY` 17,516, `ASSESSMENT` 6,032,
`MBO` 2,185, `HOA` 2,182); every row is a tree the City inventoried, so
none is dropped for it.

**Which rows are trees.**  `BOTANICAL` records the empty sites as values:
`Vacant site` (2,311, each with `MAINTENANC = Plant`), `Unsuitable site`
(461, `MAINTENANC = None`) and `Stump` (139, `MAINTENANC = Removal-Stump`);
all are dropped with a logged count, which leaves 25,004 trees.  The other
`Removal-*` maintenance values (Dead, Diseased or Declining, Seedling, ...)
mark standing trees scheduled for removal and are kept, as is `CONDITION`
`Dead` and the `Dead Tree` species value (a dead tree is a tree; it
publishes Unknown).  Every row has a point geometry inside the city's box
(no parked or zero coordinates in Dec 2026); 119 stand just outside the City
Limits polygon, 38 of them more than ~50 m out, all on Valley Vista Dr.

**The id is `TREEID`** (`camarillo-{TREEID}`): the layer has no GlobalID,
and `TREEID` (a whole number stored as a double, 1..28,262) is non-null and
distinct on all 27,915 rows and is not the OBJECTID (OBJECTID 1 is TREEID
28,189), so it is the contractor's tree number and survives a re-upload that
renumbers OBJECTIDs.  A repeated or missing TREEID refuses the build.

**Species is `BOTANICAL`**, a Latin name with the cultivar quoted
(`Pyrus calleryana 'Aristocrat'`), which the shared hygiene splits; `spp.`
genera publish as the genus.  `Other tree` and `Dead Tree` name no taxon
and publish Unknown.  `COMMON` is the upper-cased common name and is not
read.

**DBH is in inches**, from `DBH_RANGE` only (the layer has no measured
diameter): West Coast Arborists' 6-inch classes `0-6`, `7-12`, `13-18`,
`19-24`, `25-30`, read as the class midpoint (Oxnard's and Ventura's rule),
and the open top class `>30` as 34 in (half a band past its floor).
`------` is no measurement (2,772 rows, all of them empty sites).  An unseen
class counts as unreadable, and more than 1% unreadable refuses the build.
`HEIGHT_RAN` is a 15-ft class and is not published (a band is not a
height); there is no crown spread.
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
    "https://services3.arcgis.com/EKquOdzev2aNwKyB/arcgis/rest/services/"
    "Trees/FeatureServer/0",
    timeout=180,
)
OUT_FIELDS = "OBJECTID,TREEID,BOTANICAL,DBH_RANGE"
ID_PREFIX = "camarillo"

# Refuse to publish when more than this share of rows cannot be read.
MAX_UNPARSED_SHARE = 0.01

# `BOTANICAL` values (lower-cased) that are sites, not trees.
NOT_TREES = frozenset({"vacant site", "unsuitable site", "stump"})
# `BOTANICAL` values that name no taxon: the tree publishes Unknown.
NO_TAXON = frozenset({"other tree", "dead tree", "unknown"})

DBH_CLASS = re.compile(r"^\s*(\d+)\s*-\s*(\d+)\s*$")
OPEN_TOP = {">30": 34.0}
NO_DBH = re.compile(r"^-+$")


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).replace("‘", "'").replace("’", "'").split())
    return text or None


def tree_number(attrs: dict) -> int | None:
    """`TREEID` as an integer, or None when it is missing or not whole."""
    value = attrs.get("TREEID")
    if not isinstance(value, (int, float)) or value != value or not float(value).is_integer():
        return None
    return int(value)


class Counts:
    no_geometry = 0
    sites: Counter = Counter()
    rows = 0
    unparsed_dbh: Counter = Counter()
    banded = 0
    no_dbh = 0


COUNTS = Counts()
SEEN_IDS: set[int] = set()


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    botanical = clean(attrs.get("BOTANICAL"))
    if botanical and botanical.lower() in NOT_TREES:
        COUNTS.sites[botanical] += 1
        return False
    number = tree_number(attrs)
    if number is None:
        raise RuntimeError(
            f"Camarillo ingest: OBJECTID {attrs.get('OBJECTID')} has no whole TREEID "
            f"({attrs.get('TREEID')!r})"
        )
    if number in SEEN_IDS:
        raise RuntimeError(f"Camarillo ingest: TREEID {number} is repeated")
    SEEN_IDS.add(number)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def species_of(attrs: dict) -> str | None:
    """The species value of a kept row, before the shared hygiene.

    Examples:
        "Pyrus calleryana 'Aristocrat'" -> "Pyrus calleryana 'Aristocrat'"
        "Other tree"                    -> None
        "Dead Tree"                     -> None
    """
    botanical = clean(attrs.get("BOTANICAL"))
    if botanical is None or botanical.lower() in NO_TAXON:
        return None
    return botanical


def dbh_inches(attrs: dict) -> float | None:
    """The `DBH_RANGE` class midpoint in inches.

    Examples:
        "0-6"    -> 3.0
        "13-18"  -> 15.5
        ">30"    -> 34.0
        "------" -> None
    """
    band = clean(attrs.get("DBH_RANGE"))
    if band is None or NO_DBH.match(band):
        COUNTS.no_dbh += 1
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

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        COUNTS.rows += 1
        tree_id.append(f"{ID_PREFIX}-{tree_number(attrs)}")
        species.append(species_of(attrs))
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(dbh_inches(attrs))

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USCMO"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Camarillo OpenData")
    print(
        f"Camarillo ingest: dropped sites {dict(COUNTS.sites)}, "
        f"{COUNTS.no_geometry} with no geometry",
        file=sys.stderr,
    )
    print(
        f"Camarillo ingest: DBH from its class on {COUNTS.banded:,} trees, "
        f"unmeasured on {COUNTS.no_dbh:,}",
        file=sys.stderr,
    )
    unparsed = sum(COUNTS.unparsed_dbh.values())
    if unparsed:
        print(
            f"Camarillo ingest: {unparsed} DBH classes unreadable: "
            f"{COUNTS.unparsed_dbh.most_common(10)}",
            file=sys.stderr,
        )
    if COUNTS.rows and unparsed / COUNTS.rows > MAX_UNPARSED_SHARE:
        raise RuntimeError(
            f"Camarillo ingest: {unparsed} of {COUNTS.rows} DBH classes unreadable; "
            "the DBH_RANGE format has changed"
        )
    table = validate_coordinates(table, city="Camarillo", city_code="USCMO")
    return enforce_tree_schema(table, city="Camarillo", data_source="CAMARILLO_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
