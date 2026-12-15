#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Ontario, California's street trees, from the City's own ArcGIS Enterprise server.

LICENCE: no licence stated; displayed with attribution only, not licensed for
reuse.  The service's portal item (08c5be9f7efb4f9e9245e1b4f433b9b2 on
https://gisportal.ontarioca.gov/portal, owner `18578@ontarioca.gov`,
"Public Works Digital Twin_MIL1", snippet "City of Ontario - Digital Twin
Trees, street lights, Signal system, parks, assets, ect.") has empty
`licenseInfo` and `accessInformation`, and the service and layer publish no
copyright text.  The City runs no open-data portal.

Source: `Public_Works_Digital_Twin_MIL1/MapServer/37` (`Street_Trees`) on
gisportal.ontarioca.gov, the only tree layer on the server (no FeatureServer
twin; the other layers of the service are street lights, signals and parks):
70,827 rows on 2026-11-30.  It is the City's street, median and parkway tree
inventory surveyed by West Coast Arborists (`source` = `WCA, Inc. 2010` on
every row, survey dates 2009-03-31 .. 2010-04-08) -- a snapshot, not edited
since: the layer has no `editingInfo` and no edit-date column.  64,657 rows are
`sp_name = CITY MAINTAINED`, the rest landscape-maintenance districts
(California Commerce Center, Ontario Center, Edenglen ...), all inside the
City.

**The id is `treeid`** (`ontarioca-{treeid}`), WCA's tree number: non-null
and distinct on all 70,827 rows (checked 2026-11-30), 1..101,286 with gaps, so
not a reload counter.  A repeated `treeid` refuses the build.  The layer has
no GlobalID; `objectid_1`/`objectid` are the geodatabase's OIDs, and
`facilityid`/`Uniq_ID` repeat on 11 rows.

**Which rows are trees.**  `botanical = Vacant site` (11,083 rows, the
`maintenanc = Plant` rows: planting sites) and `Stump` (298, `Removal-Stump`)
are dropped.  `Dead Tree` (33) and `Other tree` (34) are trees of unknown
species and publish `Unknown`.  The other `Removal-*` maintenance codes are
the 2010 survey's recommendations (dead, declining, poorly structured) for a
standing tree, and stay.  39 points carry two rows -- one tree recorded under
two street addresses (`1800 SPRING HILL CT` and `1800 SIXTH ST`) with the same
species and DBH class -- and the lower `treeid` is kept; two rows at one point
that disagree would both be dropped (none on 2026-11-30).

**Species is `botanical`**, a clean scientific name with quoted cultivars
(`Platanus acerifolia 'Bloodgood'`) and `spp.` genera; the shared sanitiser
reads it (`Palm spp.` is the `Palm` sentinel).  `common` is never published.
A non-empty value that does not read as a taxon (other than the
Unknown-species markers above) is counted, and the run refuses above 1%.

**DBH is a class in whole inches** (`0-6`, `7-12`, `13-18`, `19-24`, `25-30`,
`>30`, and `------` on vacant sites).  Each class publishes its midpoint
(3, 9.5, 15.5, 21.5, 27.5), the open `>30` its bound plus half the 6-inch
width of the class below (33), Barrie's rule.  An unrecognised class is
counted, and the run refuses above 1%.  `height` is a class in feet with no
canonical column; no crown spread is recorded.

**`plant_date` is null**: `date_` is the survey date, not a planting.
"""

import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.ingest import (  # noqa: E402
    UNKNOWN_SPECIES,
    coordinate_key,
    enforce_tree_schema,
    sanitize_species,
    stream_to_table,
    validate_coordinates,
)

SOURCE_URL = (
    "https://gisportal.ontarioca.gov/server/rest/services/"
    "Public_Works_Digital_Twin_MIL1/MapServer/37"
)
LAYER = FeatureLayer(SOURCE_URL, timeout=180)
OUT_FIELDS = "objectid_1,treeid,botanical,dbh,maintenanc"
ID_PREFIX = "ontarioca"

# `botanical` values that are a site, not a tree (lowercased).
NOT_TREE_BOTANICAL = frozenset({"vacant site", "stump"})
# `botanical` values that are a tree of unknown species (lowercased).
UNKNOWN_BOTANICAL = frozenset({"dead tree", "other tree"})

# `dbh` class -> diameter midpoint, inches.
DBH_CLASS_IN: dict[str, float] = {
    "0-6": 3.0,
    "7-12": 9.5,
    "13-18": 15.5,
    "19-24": 21.5,
    "25-30": 27.5,
    ">30": 33.0,
}
DBH_NOT_RECORDED = frozenset({"", "------"})

MAX_UNREADABLE_SHARE = 0.01


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).replace("\xa0", " ").split())
    return text or None


class Counts:
    no_id = 0
    no_geometry = 0
    dropped: Counter = Counter()
    named = 0
    unparsed: Counter = Counter()
    dbh_recorded = 0
    dbh_unreadable: Counter = Counter()
    repeats = 0
    conflicts = 0


COUNTS = Counts()
_SEEN_IDS: set[str] = set()
# coordinate key -> (botanical, dbh) of the first row kept there.
_AT_POINT: dict[tuple[float, float], tuple] = {}
_CONFLICTED: set[tuple[float, float]] = set()


def tree_number(attrs: dict) -> str | None:
    value = attrs.get("treeid")
    if value in (None, ""):
        return None
    number = float(value)
    if number != int(number):
        raise RuntimeError(f"Ontario, CA ingest: treeid {value!r} is not a whole number")
    return str(int(number))


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    botanical = clean(attrs.get("botanical"))
    if (botanical or "").lower() in NOT_TREE_BOTANICAL:
        COUNTS.dropped[botanical] += 1
        return False
    number = tree_number(attrs)
    if number is None:
        COUNTS.no_id += 1
        return False
    if number in _SEEN_IDS:
        raise RuntimeError(f"Ontario, CA ingest: treeid {number} is repeated")
    _SEEN_IDS.add(number)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    key = coordinate_key(lon, lat)
    signature = (botanical, clean(attrs.get("dbh")))
    if key in _AT_POINT:
        if _AT_POINT[key] == signature:
            COUNTS.repeats += 1
        else:
            # Two different trees at one point: the position cannot tell them
            # apart.  The first row is already out; refuse rather than publish
            # one of them as if it were placed.
            COUNTS.conflicts += 1
            _CONFLICTED.add(key)
        return False
    _AT_POINT[key] = signature
    return True


def parse_species(value) -> str | None:
    """The species value for the schema.

    Examples:
        "Platanus acerifolia 'Bloodgood'" -> "Platanus acerifolia 'Bloodgood'"
        "Citrus spp."                     -> "Citrus spp."
        "Dead Tree"                       -> "Unknown"
        None                              -> None
    """
    botanical = clean(value)
    if botanical is None:
        return None
    if botanical.lower() in UNKNOWN_BOTANICAL:
        return UNKNOWN_SPECIES
    COUNTS.named += 1
    if sanitize_species(botanical) is None:
        COUNTS.unparsed[botanical] += 1
    return botanical


def parse_dbh(value) -> float | None:
    text = (clean(value) or "").replace(" ", "")
    if text in DBH_NOT_RECORDED:
        return None
    COUNTS.dbh_recorded += 1
    if text in DBH_CLASS_IN:
        return DBH_CLASS_IN[text]
    COUNTS.dbh_unreadable[text] += 1
    return None


def iter_chunks():
    # Ordered by tree number, so of two rows recorded at one point the lower
    # number is the one kept, run after run.
    yield from iter_features(
        LAYER,
        out_fields=OUT_FIELDS,
        return_geometry=True,
        out_sr=4326,
        order_by="treeid,objectid_1",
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
        tree_id.append(f"{ID_PREFIX}-{tree_number(attrs)}")
        species.append(parse_species(attrs.get("botanical")))
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(parse_dbh(attrs.get("dbh")))

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USONT"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
    })


def drop_conflicted(table: pa.Table) -> pa.Table:
    """Drop the first-kept row at every point a disagreeing row also claimed."""
    if not _CONFLICTED:
        return table
    lons = table["longitude"].to_pylist()
    lats = table["latitude"].to_pylist()
    mask = [coordinate_key(lon, lat) not in _CONFLICTED for lon, lat in zip(lons, lats)]
    return table.filter(pa.array(mask))


def refuse_unreadable(what: str, bad: Counter, total: int) -> None:
    count = sum(bad.values())
    if not count:
        return
    print(f"Ontario, CA ingest: {count} {what} unreadable: {bad.most_common(10)}", file=sys.stderr)
    if total and count / total > MAX_UNREADABLE_SHARE:
        raise RuntimeError(
            f"Ontario, CA ingest: {count} of {total} {what} unreadable "
            f"(over {MAX_UNREADABLE_SHARE:.0%}); the layer's format has changed"
        )


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Ontario, CA OpenData")
    table = drop_conflicted(table)
    dropped = ", ".join(f"{n:,} {why}" for why, n in COUNTS.dropped.most_common())
    print(
        f"Ontario, CA ingest: dropped {sum(COUNTS.dropped.values()):,} rows that are "
        f"not trees ({dropped}), {COUNTS.no_id} with no treeid, "
        f"{COUNTS.no_geometry} with no geometry, {COUNTS.repeats} repeats of a tree "
        f"at the same point, {COUNTS.conflicts + len(_CONFLICTED)} rows at "
        f"{len(_CONFLICTED)} points two different trees share",
        file=sys.stderr,
    )
    refuse_unreadable("botanical names", COUNTS.unparsed, COUNTS.named)
    refuse_unreadable("DBH classes", COUNTS.dbh_unreadable, COUNTS.dbh_recorded)
    table = validate_coordinates(table, city="Ontario, CA", city_code="USONT")
    table = enforce_tree_schema(
        table, city="Ontario, CA", data_source="ONTARIO_CA_OPENDATA"
    )
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
