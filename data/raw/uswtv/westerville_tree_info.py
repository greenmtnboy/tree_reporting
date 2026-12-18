#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Westerville, Ohio's city tree inventory.

Licence: none stated; displayed with attribution only, not licensed for
reuse.  The item's `licenseInfo`, `accessInformation` and `description` are
all null (https://www.arcgis.com/home/item.html?id=63e094e5e18742d4a70f5c4bb02c246a);
nothing on it forbids redistribution.

Source: "Westerville Trees (Public)" (ArcGIS item
63e094e5e18742d4a70f5c4bb02c246a, owner `westerville76`, the City of
Westerville's own organisation, snippet "City of Westerville trees.",
categories Public Data / Authoritative Data), a hosted view layer with one
sublayer, `Westerville Trees` (layer 1; there is no layer 0).  35,542 rows
on 2026-12-18, `dataLastEditDate` 2026-12-18.  The City's separate "Plantable
Sites for City Trees" item (Tree_Planting_Sites) is a view of the same table
holding only its 4,109 `Plantable Site` rows and is not read.  Stored in
EPSG:3735 (Ohio South ftUS) and read as WGS84 (`outSR=4326`).

**Which rows are trees.**  The table is one row per site, and `tree_status`
says what stands on it.  Only `Tree Planted Existing` (21,523 rows on
2026-12-18) is a tree; every other status is dropped with a logged count:
`Retired` (8,250; removed, no replacement planned; 7,022 carry a
`removeDate`), `Retired Replace` (789; removed, replacement planned),
`Plantable Site` (4,109), `Unfunded Site` (336), `Planting Site` (322),
`Stump Site` (198), `Homeowner Declined` (13), `Reclamation` (1) and one row
with no status (1).  368 standing trees carry a `removeDate`: the site's
earlier tree's, kept when the site was replanted, so it does not drop them.
`condition` `Dead` (32 standing trees) stays: a dead tree is a tree.
**Unlocated rows.**  One row (a `Plantable Site`) sits at (0, 0); it is
dropped with the sites.  Standing trees lie within 40.09..40.171 N,
-82.98..-82.88 W; on 2026-12-18 the shared coordinate check dropped the one
just north of the manifest's 40.17 bound and 27 that stand in a
neighbouring city's territory.

Published on 2026-12-18: 21,495 trees (21,523 standing, less those 28).
16 standing trees carry a placeholder planting date (nulled); DBH is null on
0.7%.

**The id is the GlobalID** (`westerville-{guid}`), non-null and distinct on
all 35,542 rows; a repeated GlobalID refuses the build.  OBJECTIDs run
1..35,849 with gaps (the table is edited in place, not reloaded).

**Species is `tree_scientific_name`**, a coded-value field whose domain is
Latin names with the cultivar between underscores (`Syringa reticulata
_Ivory Silk_`, `Ulmus _Frontier_`, `Prunus virginiana - _Canada Red
Select_`); the underscores become quotes, which the shared hygiene splits
into `cultivar`.  `Chamaecyparis_Noo_Pen_Glauca` (2 trees) is a Nootka
cypress ("Noo Pen Glauca": nootkatensis 'Pendula'/'Glauca') and publishes
the species alone.  `{genus} species` is genus rank.  `Unknown` (105),
`Other` (13) and empty (13) name no taxon and publish Unknown.
`tree_common_name` is not read.

**DBH is in inches.**  `dbh` (an integer, median 6 over the 21,366 standing
trees that have one, top 74) sits inside its `dbh_group` class on nearly
every row, which is how the unit was checked, and wins where positive.
Otherwise `dbh_group`, a class written two ways (`03<`/`3`, `03-06`/`3_6`,
... `42>`/`42`), is read as the class midpoint, and the open top class takes
45 in (half a band past its floor).  `measure` ("measure dbh") and blank are
no measurement.  An unseen class counts as unreadable, and more than 1%
unreadable refuses the build.

**`plantDate` is the planting date** (8,123 standing trees), read as its UTC
day; `1900-01-01` (1,050 rows over the table) and `1970-01-01` (1) are
stamped defaults and are nulled, and the one `2818` typo falls to the shared
future-date guard.  There is no height and no measured crown: `at_maturity`
is a canopy class for the species at maturity, not a measurement.
`designation` (Street, Park, Honor, Heritage) is not read.
"""

import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_ms_to_datetime, esri_point, iter_features
from shared.ingest import (
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://services.arcgis.com/OrM4sGBhxpl5PoQe/arcgis/rest/services/"
    "Westerville_Trees_(Public)/FeatureServer/1",
    timeout=180,
)
OUT_FIELDS = "OBJECTID,globalid,tree_status,tree_scientific_name,dbh,dbh_group,plantDate"
ID_PREFIX = "westerville"

# Refuse to publish when more than this share of rows cannot be read.
MAX_UNPARSED_SHARE = 0.01

# The one `tree_status` that is a standing tree; every other is a site.
TREE_STATUS = "Tree Planted Existing"

# `tree_scientific_name` values (lower-cased) that name no taxon.
NO_TAXON = frozenset({"unknown", "other"})
# Domain codes that are not a name and a quoted cultivar.
NAME_FIXES = {"Chamaecyparis_Noo_Pen_Glauca": "Chamaecyparis nootkatensis"}
# `_Cultivar_`, with the stray ` - ` one code puts before it.
CULTIVAR = re.compile(r"\s*-?\s*_([^_]+)_")

# `dbh_group` class -> midpoint in inches.  Each class is written two ways.
DBH_CLASSES = {
    "03<": 1.5, "3": 1.5,
    "03-06": 4.5, "3_6": 4.5,
    "06-12": 9.0, "6_12": 9.0,
    "12-18": 15.0, "12_18": 15.0,
    "18-24": 21.0, "18_24": 21.0,
    "24-30": 27.0, "24_30": 27.0,
    "30-36": 33.0, "30_36": 33.0,
    "36-42": 39.0, "36_42": 39.0,
    "42>": 45.0, "42": 45.0,
}
NO_DBH = frozenset({"measure"})

PLACEHOLDER_PLANT_DATES = frozenset({date(1900, 1, 1), date(1970, 1, 1)})


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


class Counts:
    no_geometry = 0
    no_id = 0
    sites: Counter = Counter()
    rows = 0
    unparsed_dbh: Counter = Counter()
    measured = 0
    banded = 0
    placeholder_dates = 0


COUNTS = Counts()
SEEN_IDS: set[str] = set()


def guid_of(attrs: dict) -> str:
    return str(attrs.get("globalid") or "").strip().strip("{}").lower()


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    status = clean(attrs.get("tree_status"))
    if status != TREE_STATUS:
        COUNTS.sites[status] += 1
        return False
    guid = guid_of(attrs)
    if not guid:
        COUNTS.no_id += 1
        return False
    if guid in SEEN_IDS:
        raise RuntimeError(f"Westerville ingest: GlobalID {guid} is repeated")
    SEEN_IDS.add(guid)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None or (abs(lat) < 1 and abs(lon) < 1):
        COUNTS.no_geometry += 1
        return False
    return True


def species_of(attrs: dict) -> str | None:
    """The species value of a kept row, before the shared hygiene.

    Examples:
        "Syringa reticulata _Ivory Silk_"          -> "Syringa reticulata 'Ivory Silk'"
        "Prunus virginiana - _Canada Red Select_"  -> "Prunus virginiana 'Canada Red Select'"
        "Chamaecyparis_Noo_Pen_Glauca"             -> "Chamaecyparis nootkatensis"
        "Other"                                    -> None
    """
    name = clean(attrs.get("tree_scientific_name"))
    if name is None or name.lower() in NO_TAXON:
        return None
    if name in NAME_FIXES:
        return NAME_FIXES[name]
    return clean(CULTIVAR.sub(lambda m: f" '{m.group(1).strip()}'", name))


def dbh_inches(attrs: dict) -> float | None:
    """Measured `dbh` if positive, else the `dbh_group` class midpoint.

    Examples:
        dbh 7, dbh_group "06-12"  -> 7.0
        dbh 0, dbh_group "12_18"  -> 15.0
        dbh None, dbh_group "42>" -> 45.0
        dbh None, dbh_group "measure" -> None
    """
    measured = attrs.get("dbh")
    if isinstance(measured, (int, float)) and measured > 0:
        COUNTS.measured += 1
        return float(measured)
    band = clean(attrs.get("dbh_group"))
    if band is None or band in NO_DBH:
        return None
    if band not in DBH_CLASSES:
        COUNTS.unparsed_dbh[band] += 1
        return None
    COUNTS.banded += 1
    return DBH_CLASSES[band]


def plant_date_of(attrs: dict) -> date | None:
    stamp = esri_ms_to_datetime(attrs.get("plantDate"))
    if stamp is None:
        return None
    day = stamp.date()
    if day in PLACEHOLDER_PLANT_DATES:
        COUNTS.placeholder_dates += 1
        return None
    return day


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
    plant_date: list[date | None] = []
    latitude: list[float] = []
    longitude: list[float] = []
    dbh: list[float | None] = []

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        COUNTS.rows += 1
        tree_id.append(f"{ID_PREFIX}-{guid_of(attrs)}")
        species.append(species_of(attrs))
        plant_date.append(plant_date_of(attrs))
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(dbh_inches(attrs))

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USWTV"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array(plant_date, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Westerville OpenData")
    print(
        f"Westerville ingest: dropped by tree_status {dict(COUNTS.sites)}, "
        f"{COUNTS.no_id} with no GlobalID, {COUNTS.no_geometry} unlocated",
        file=sys.stderr,
    )
    print(
        f"Westerville ingest: DBH measured on {COUNTS.measured:,} trees, from its class "
        f"on {COUNTS.banded:,}; {COUNTS.placeholder_dates:,} placeholder planting dates nulled",
        file=sys.stderr,
    )
    unparsed = sum(COUNTS.unparsed_dbh.values())
    if unparsed:
        print(
            f"Westerville ingest: {unparsed} DBH classes unreadable: "
            f"{COUNTS.unparsed_dbh.most_common(10)}",
            file=sys.stderr,
        )
    if COUNTS.rows and unparsed / COUNTS.rows > MAX_UNPARSED_SHARE:
        raise RuntimeError(
            f"Westerville ingest: {unparsed} of {COUNTS.rows} DBH classes unreadable; "
            "the dbh_group domain has changed"
        )
    table = validate_coordinates(table, city="Westerville", city_code="USWTV")
    return enforce_tree_schema(table, city="Westerville", data_source="WESTERVILLE_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
