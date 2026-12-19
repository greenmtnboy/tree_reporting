#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Mesa, Arizona's tree inventory: the City's parks, transportation and
facilities trees.

Licence: none stated; displayed with attribution only, not licensed for
reuse.  The item's `licenseInfo` is a general-reference disclaimer, not a
licence: "The data and information presented here is for general reference
only.  The maps and applications are based upon currently available
information and industry standard techniques, and is constantly being
updated.  Any use or representation of this data must cite the City of Mesa.
Please contact Mesa Urban Forestry with any questions or concerns regarding
the data, images, and information presented"
(https://www.arcgis.com/home/item.html?id=1ffffa1b76ee46a7bc8dbce482f6d0a9).
It does not forbid redistribution; it asks for a citation, which the
source label gives.  `accessInformation`: "City of Mesa with West Coast
Arborists, Inc. 2025."

Source: "MesaAZiTreeInventory" (ArcGIS item 1ffffa1b76ee46a7bc8dbce482f6d0a9,
owner `MesaAz`, the City's own organisation), a hosted FeatureServer layer:
33,311 rows on 2026-12-18, last edited 2024-11-14 (`editingInfo`).  The item
describes "trees maintained by the City of Mesa, collected and provided by
West Coast Arborists, Inc. (WCA) as of September 2024", joined to an i-Tree
Eco run (the benefit columns, not read).  It is the City's maintained trees
(parks, medians, streets, facilities), not every street tree in Mesa: the
owners are `Parks` (18,062), `COM Trans` (10,966), `Facilities` (4,165),
`COM Transit` (109) and `Transportation` (9).  Every point lies inside
Mesa's envelope; `ISACTIVE` is 1 on every row.  Read as WGS84 (`outSR=4326`);
the geometry agrees with the `Latitude`/`Longitude` columns on every row.

**The id is `FACILITYID`** (`mesa-{FACILITYID}`), the City's asset number,
non-null and distinct on all 33,311 rows, with three prefixes: `PKVG`
(parks vegetation, 22,236), `TSTR` (street trees, 6,998) and `TLVG`
(transportation landscape vegetation, 4,077); a repeated or missing one
refuses the build.  `Tree_ID` is equal to `OBJECTID` on every row (1..33,311),
the row number of the 2024 export that the i-Tree join was keyed on, so it
would not survive a re-export and is not used.  There is no GlobalID.

**Which rows are trees.**  `VEG_CATEGORY` is the plant's habit, and the
transportation landscape records every plant in a median bed: `Shrub`
(1,117: Salvia, Calliandra, Leucophyllum ...), `Groundcover` (498, all
Lantana), `Accent` (302: Hesperaloe, Agave, Yucca, Dasylirion) and `Cactus`
(78: Opuntia, Ferocactus, Echinocereus and 30 small saguaros) are dropped,
as Atlanta drops its shrub and groundcover layers.  `Tree` (31,316) stays,
including the 173 saguaros and 146 oleanders the City records as trees.
`COMMENT` marks 5 `Stump`, 5 `Removal-Stump` and 1 `Tree no longer here`;
they are dropped too.  The other comments are work notes (`Grid/Routine
Trim`, `Removal-Dead Tree` as a recommendation, `Dead`, `Plant`) and their
trees stay.  Twelve points hold two asset numbers each (Riverview Park's ash
pairs, two palms at Falcon Field Park, ...); both rows are kept, since each
is a distinct asset and the shared merge clusters by position.  That leaves
31,305 trees on 2026-12-18.

**Species is `BOTANICAL_NAME`**, the City's Latin name with the cultivar
quoted (`Pistacia chinensis 'Red Push'`), which the shared hygiene splits;
a doubled quote (`''Fantex''`) is folded to one.  `Other tree` (5) names no
taxon and publishes Unknown.  `Species_Name` is the i-Tree match and coarser
(`Citrus` for `Citrus sinensis`), and `COMMON_NAME` is not read.

**DBH is in inches**, `DBH__in_` ("DBH (in)"): ten values only
(3, 6, 7, 9, 10, 15, 22, 27, 33 and 2), the WCA 6-inch classes read as one
number each (3 = 0-6, 10 = 7-12, 15 = 13-18, 22 = 19-24, 27 = 25-30,
33 = 31+), non-null on every row; median 10.  Published as given; a
non-numeric value counts as unreadable, and more than 1% unreadable refuses
the build.  The layer has no planting date (`CREATED_DATE` is the record's,
2013-2024), no measured height (`VEG_HEIGHT` and `TREE_DBH` are date-typed
columns holding inspection stamps; the i-Tree height the item describes is
not in the layer) and no crown spread.
"""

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
    "https://services2.arcgis.com/1gVyYKfYgW5Nxb1V/arcgis/rest/services/"
    "MesaAZiTreeInventory/FeatureServer/0",
    timeout=180,
)
OUT_FIELDS = "OBJECTID,FACILITYID,BOTANICAL_NAME,VEG_CATEGORY,COMMENT,DBH__in_"
ID_PREFIX = "mesa"

# Refuse to publish when more than this share of rows cannot be read.
MAX_UNPARSED_SHARE = 0.01

# `VEG_CATEGORY` values that are trees; the known others are dropped and an
# unseen one raises.
TREE_CATEGORIES = frozenset({"Tree"})
NOT_TREE_CATEGORIES = frozenset({"Shrub", "Groundcover", "Accent", "Cactus"})
# `COMMENT` values (lower-cased) that say the tree is gone.
GONE_COMMENTS = frozenset({"stump", "removal-stump", "tree no longer here"})
# `BOTANICAL_NAME` values that name no taxon: the tree publishes Unknown.
NO_TAXON = frozenset({"other tree"})


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).replace("‘", "'").replace("’", "'").split())
    return text or None


class Counts:
    no_geometry = 0
    not_trees: Counter = Counter()
    gone: Counter = Counter()
    rows = 0
    unparsed_dbh: Counter = Counter()


COUNTS = Counts()
SEEN_IDS: set[str] = set()


def facility_id(attrs: dict) -> str:
    fid = clean(attrs.get("FACILITYID"))
    if not fid:
        raise RuntimeError(f"Mesa ingest: OBJECTID {attrs.get('OBJECTID')} has no FACILITYID")
    return fid


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    fid = facility_id(attrs)
    if fid in SEEN_IDS:
        raise RuntimeError(f"Mesa ingest: FACILITYID {fid} is repeated")
    SEEN_IDS.add(fid)
    category = clean(attrs.get("VEG_CATEGORY"))
    if category in NOT_TREE_CATEGORIES:
        COUNTS.not_trees[category] += 1
        return False
    if category not in TREE_CATEGORIES:
        raise RuntimeError(f"Mesa ingest: unseen VEG_CATEGORY {category!r}")
    comment = clean(attrs.get("COMMENT"))
    if comment and comment.lower() in GONE_COMMENTS:
        COUNTS.gone[comment] += 1
        return False
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def species_of(attrs: dict) -> str | None:
    """The species value of a kept row, before the shared hygiene.

    Examples:
        "Pistacia chinensis 'Red Push'"  -> "Pistacia chinensis 'Red Push'"
        "Fraxinus velutina ''Fantex''"   -> "Fraxinus velutina 'Fantex'"
        "Other tree"                     -> None
    """
    botanical = clean(attrs.get("BOTANICAL_NAME"))
    if botanical is None or botanical.lower() in NO_TAXON:
        return None
    return botanical.replace("''", "'")


def dbh_inches(attrs: dict) -> float | None:
    """`DBH__in_`, the class value in inches; 0 or null is no measurement."""
    value = attrs.get("DBH__in_")
    if value is None:
        return None
    try:
        inches = float(value)
    except (TypeError, ValueError):
        COUNTS.unparsed_dbh[str(value)] += 1
        return None
    return inches if inches > 0 else None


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
        tree_id.append(f"{ID_PREFIX}-{facility_id(attrs)}")
        species.append(species_of(attrs))
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(dbh_inches(attrs))

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USMES"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Mesa OpenData")
    print(
        f"Mesa ingest: dropped non-tree plants {dict(COUNTS.not_trees)}, gone trees "
        f"{dict(COUNTS.gone)}, {COUNTS.no_geometry} with no geometry; "
        f"{COUNTS.rows:,} trees",
        file=sys.stderr,
    )
    unparsed = sum(COUNTS.unparsed_dbh.values())
    if unparsed:
        print(
            f"Mesa ingest: {unparsed} DBH values unreadable: "
            f"{COUNTS.unparsed_dbh.most_common(10)}",
            file=sys.stderr,
        )
    if COUNTS.rows and unparsed / COUNTS.rows > MAX_UNPARSED_SHARE:
        raise RuntimeError(
            f"Mesa ingest: {unparsed} of {COUNTS.rows} DBH values unreadable; "
            "the DBH__in_ format has changed"
        )
    table = validate_coordinates(table, city="Mesa", city_code="USMES")
    return enforce_tree_schema(table, city="Mesa", data_source="MESA_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
