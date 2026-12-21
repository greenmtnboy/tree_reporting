#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Michigan City, Indiana's public tree inventory.

Licence: none stated; displayed with attribution only, not licensed for
reuse.  The item's `licenseInfo`, `accessInformation` and `description` are
all empty (https://www.arcgis.com/home/item.html?id=85b7a9bdcb904f77b6815680b7c166de);
nothing forbids redistribution.

Source: "GLUF_Michigan_City_Trees_for_Public_View_8_19_25" (ArcGIS item
85b7a9bdcb904f77b6815680b7c166de, snippet "GDB for Michigan City Trees for
Public View", owner `abazil_MichiganCityIN`, in the City's `MichiganCityIN`
ArcGIS Online organisation, the same account that publishes the City's
parcels, zoning, wards, snow routes and historic-district maps), the layer
behind the City's "Michigan City Trees PUBLIC" web map, which the City
Forestry page links as its Tree Inventory Map.  `GLUF` is Great Lakes Urban
Forestry, the LaPorte County consultancy the City hired in spring 2024 to
inventory the trees on City property (street rights of way and parks) for
its urban forestry management plan; the coded-value domains are named
`Michigan_City_Trees_8_27_24_*`, the survey's working copy.  The service is
a dated snapshot: every row's `CreationDate` and `EditDate` is 2025-08-20
18:35 UTC (the publish), and the layer's `dataLastEditDate` is the same.  No
newer tree layer exists under the account or in the City's organisation on
2026-12-18; a re-survey would most likely arrive as a new dated service,
which this script would have to be pointed at by hand (the probe cannot see
it).  89 of these trees are also the City's "Self Guided Tree Tour" layer,
not read here.  Stored in Web Mercator, read as WGS84 (`outSR=4326`).

**Counts on 2026-12-18**: 21,667 rows.  `TREE_STATUS`: `ACTIVE TREE`
13,656, `PLANTING SPACE` 6,445, `STUMP` 686, `PS-VISITED` (a planting space
revisited) 544, `PRIORITY REMOVAL-VISITED` 333, `REMOVED TREE` 3.  Active
trees and priority-removal trees (standing, condition below average to dead,
`ARBORIST_REC = REMOVE-PRIORITY`) are published -- a dead tree is a tree;
the four site statuses are dropped with a logged count (7,678), and so is
the one priority-removal row that is a planting space (`COMMON_NAME`
`PLANTING SPACE`, `CONDITION` 0, the domain's planting-space code), leaving
13,988 trees.  A status the domain holds but the layer has not used
(`NO PLANT SITE` is dropped; `UNKNOWN SPP` is kept; `OTHER` or a value
outside the domain) is handled explicitly: an unknown one raises.

**The id is the GlobalID** (`michigancity-{guid}`): non-null and distinct
on all 21,667 rows; a repeat refuses the build.  The GlobalIDs were minted at
the 2025-08-20 publish, so a republished snapshot will remint them.
`TREE_ID` (the survey's tree number, 1..13,987 on the trees) is not a key:
it is null on the 60 planting spaces without a number, 3626 is on two
honeylocusts, and 99999 is a placeholder on a cottonwood trunk.  OBJECTIDs
are the publish order.  Three silver maples share one point (a stand logged
at one spot) and are kept, as each has its own GlobalID.

**Species is `LATIN_NAME`**, a coded-value domain of Latin names (`Acer
saccharinum`, `Morus spp`, `Acer miyabei 'Morton'`), with misspellings the
shared hygiene owns (`Syringia spp`, `Circidiphyllum japonicum`) and a
no-break space in `Sassafras albidum` that `clean` folds.  `OTHER` (6 rows)
and the one null on a tree publish Unknown.  `COMMON_NAME` (upper-cased
common names) and `STRATUM` (species codes) are not read; `VARIETY` is a
handful of free-text notes (`dwarf Alberta`) and is not read.

**DBH is `DBH` in whole inches** (the `CONDITION` domain's labels quote
inches, `SPECIMEN (>15")`): median 14 in, range 1-89 (the largest silver
maples and cottonwoods, several noted as estimated), null on none of the
trees.  **`HEIGHT` is the surveyor's height estimate in feet**, recorded as
a class of the shared `HGT/SPR/LCR` domain (0, 3, 5, 10, 15, then every 10
ft to 100; median 40 ft) and published as `height_m`; 0 is unrecorded and
nulled.  **`SPREAD` is the estimated crown spread in feet** on the same
classes (median 20 ft), published as `crown_width_m`; 0 is nulled.  `LCR`
(live crown ratio) and `CANOPY_VOL` are not read.  The layer has no planting
date.

**`STEMS` is the stem count** (1 on 12k trees, 2-20 on about 2k), published
as `stem_count`; null is no count.  **A multi-stem tree's `DBH` is its
stems' sum**: within a species, multi-stem trees run 1.13x a single tree's
diameter at two stems, 1.16x at three, 2.03x at four and 2.06x at five or
more -- the sum's curve, where the combined diameter's is flat near 0.9x
(docs/MULTI_STEM.md, 2026-12-21).  It is published as the combined
diameter, the sum over the square root of the count.
"""

import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features
from shared.diameters import combined_from_sum, stem_count
from shared.ingest import (
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://services8.arcgis.com/01oq2N3cUfdKDUBU/arcgis/rest/services/"
    "GLUF_Michigan_City_Trees_for_Public_View_8_19_25/FeatureServer/0",
    timeout=180,
)
OUT_FIELDS = "OBJECTID,GlobalID,TREE_STATUS,LATIN_NAME,COMMON_NAME,DBH,CONDITION,HEIGHT,SPREAD,STEMS"
FEET_TO_METRES = 0.3048
ID_PREFIX = "michigancity"

# `TREE_STATUS` values that are trees, and those that are sites.  Anything
# else raises: the domain changed.
TREE_STATUSES = frozenset({"ACTIVE TREE", "PRIORITY REMOVAL-VISITED", "UNKNOWN SPP"})
SITE_STATUSES = frozenset({"PLANTING SPACE", "PS-VISITED", "STUMP", "REMOVED TREE", "NO PLANT SITE"})
# `CONDITION` codes that are sites (the domain's STUMP and PLANTING SPACE).
SITE_CONDITIONS = frozenset({0, 9})
SITE_COMMON_NAMES = frozenset({"PLANTING SPACE", "STUMP"})
# `LATIN_NAME` values that name no taxon: the tree publishes Unknown.
NO_TAXON = frozenset({"other", "unknown"})


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).replace("‘", "'").replace("’", "'").split())
    return text or None


class Counts:
    sites: Counter = Counter()
    no_id = 0
    no_geometry = 0
    rows = 0


COUNTS = Counts()
SEEN_IDS: set[str] = set()


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    status = clean(attrs.get("TREE_STATUS"))
    if status in SITE_STATUSES:
        COUNTS.sites[status] += 1
        return False
    if status not in TREE_STATUSES:
        raise RuntimeError(f"Michigan City ingest: unknown TREE_STATUS {status!r}")
    if attrs.get("CONDITION") in SITE_CONDITIONS or clean(attrs.get("COMMON_NAME")) in SITE_COMMON_NAMES:
        COUNTS.sites[f"{status} recorded as a site"] += 1
        return False
    guid = str(attrs.get("GlobalID") or "").strip().strip("{}").lower()
    if not guid:
        COUNTS.no_id += 1
        return False
    if guid in SEEN_IDS:
        raise RuntimeError(f"Michigan City ingest: GlobalID {guid} is repeated")
    SEEN_IDS.add(guid)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def species_of(attrs: dict) -> str | None:
    """The `LATIN_NAME` of a kept row, before the shared hygiene.

    Examples:
        "Acer saccharinum"       -> "Acer saccharinum"
        "Sassafras\\xa0albidum"  -> "Sassafras albidum"
        "OTHER"                  -> None
    """
    latin = clean(attrs.get("LATIN_NAME"))
    if latin is None or latin.lower() in NO_TAXON:
        return None
    return latin


def feet_to_metres(value) -> float | None:
    """A positive class value in feet as metres; 0 and null are unrecorded."""
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    return round(float(value) * FEET_TO_METRES, 2)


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
    crown: list[float | None] = []
    stems: list[int | None] = []

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        guid = str(attrs["GlobalID"]).strip().strip("{}").lower()
        COUNTS.rows += 1
        tree_id.append(f"{ID_PREFIX}-{guid}")
        species.append(species_of(attrs))
        latitude.append(lat)
        longitude.append(lon)
        inches = attrs.get("DBH")
        count = stem_count(attrs.get("STEMS"))
        stems.append(count)
        measured = float(inches) if isinstance(inches, (int, float)) and inches > 0 else None
        dbh.append(combined_from_sum(measured, count))
        height.append(feet_to_metres(attrs.get("HEIGHT")))
        crown.append(feet_to_metres(attrs.get("SPREAD")))

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USMCI"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
        "height_m": pa.array(height, type=pa.float64()),
        "crown_width_m": pa.array(crown, type=pa.float64()),
        "stem_count": pa.array(stems, type=pa.int32()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Michigan City OpenData")
    print(
        f"Michigan City ingest: {COUNTS.rows:,} trees; dropped sites {dict(COUNTS.sites)}, "
        f"{COUNTS.no_id} with no GlobalID, {COUNTS.no_geometry} with no geometry",
        file=sys.stderr,
    )
    table = validate_coordinates(table, city="Michigan City", city_code="USMCI")
    return enforce_tree_schema(table, city="Michigan City", data_source="MICHIGAN_CITY_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
