#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Palo Alto, California's tree inventory, from the City's ArcGIS organisation.

Source: `TreeData/FeatureServer/0` (item b9e82567e85549cdbe8aee5b336a6295,
owner `CPA_iSpatial`), the "Tree Data" entry of the City's Open GIS Data site
(opengis.cityofpaloalto.org; that page still links the service's old name,
`Tree`, which answers "Invalid URL").  39,629 rows on 2026-12-28.

LICENCE: none named, and the item's `licenseInfo` is empty.  The City's Open
Data Terms of Use (2018-02-16, www.paloalto.gov) grant "any interested user
... access to and use of the Data", derivative works included, at the user's
own risk.  They do not address redistribution either way, so it is
published with attribution and labelled as having no named licence.

**It is an old survey.**  Re-uploaded in 2026-08, but no row was inventoried
after 2011-03: 29k street trees from a 2010 Davey survey (`PRIVATE = 1`) and
10.5k open-space, park and private-frontage rows from 1989-2009
(`PRIVATE = 0`).  Diameters are as of then, and trees planted or removed
since are not reflected.

**The id is `GID`**: distinct and non-null, and the same tree on all 39,629
rows of the City's 2023-02 shapefile, though `OBJECTID` was renumbered by the
upload between.  `TREEID` and `ID` each repeat once.

**Which rows are trees.**  `Vacant site (...)`, `Stump` and `OBSOLETE SITE`
are dropped.  A row with no `SPECIES` (558, nearly all rated Good) is a tree
of unknown species.

**Rows piled on one point are dropped.**  Trees in parks, schools and lots
were geocoded to their site's address, up to 358 on one point (3800
Middlefield Rd).  They are real trees the source never positioned, so a point
more than `MAX_AT_POINT` trees share publishes none of them.

**`DIAMETERBREASTHEIGHT` mixes two codings.**  Its domain is size classes
named by their upper bound (`18` is 12-18 in, `48 +` is over 48), which is
what the older survey wrote: only class codes appear on its rows.  The 2010
survey wrote whole inches (13, 14, 16, 17 as often as 12 and 18) in the same
column.  `CANOPYWIDTH` tells them apart: a bare class code (`30`) in the old
coding, a range (`15-30`) in the new.  A class publishes its midpoint
(Denver's rule), the open class its bound plus half a class.  `-1` and `0`
are not measured.

**`TRUNKCOUNT`** is read from the 2010 survey.  Its within-species curve is
0.71 / 0.66 / 0.64 / 0.61 at 2 / 3 / 4 / 5+ stems: the largest stem, so it is
converted to the combined diameter (docs/MULTI_STEM.md).

`INSTALLDATE` is set on 142 rows over five days, on trees up to 24 in across:
a data-entry stamp, not a planting, and not read.  `HEIGHTCODE` and
`CANOPYWIDTH` are 5 to 15 ft bands from the same surveys and are not
published.
"""

import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.diameters import combined_from_largest, stem_count  # noqa: E402
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.ingest import (  # noqa: E402
    UNKNOWN_SPECIES,
    coordinate_key,
    enforce_tree_schema,
    is_not_a_tree,
    sanitize_species,
    stream_to_table,
    validate_coordinates,
)

SOURCE_URL = (
    "https://services6.arcgis.com/evmyRZRrsopdeog7/arcgis/rest/services/"
    "TreeData/FeatureServer/0"
)
LAYER = FeatureLayer(SOURCE_URL, timeout=180)
OUT_FIELDS = "OBJECTID,GID,PRIVATE,SPECIES,DIAMETERBREASTHEIGHT,CANOPYWIDTH,TRUNKCOUNT"
ID_PREFIX = "paloalto"

NOT_TREE_SPECIES = frozenset({"obsolete site"})
UNKNOWN_VALUES = frozenset({"unknown", "unknown spp", "various spp", "other"})

# More trees than this on one point is a geocoded site, not a surveyed position.
MAX_AT_POINT = 2

# Size classes (upper bound, inches) -> midpoint.
DBH_CLASSES = {
    "3": 1.5, "6": 4.5, "9": 7.5, "12": 10.5, "18": 15.0, "24": 21.0,
    "30": 27.0, "36": 33.0, "42": 39.0, "48": 45.0, "48 +": 51.0,
}
CANOPY_CLASSES = frozenset({"15", "30", "45", "60", "75"})
NOT_MEASURED = frozenset({"-1", "0"})

# This inventory's own forms (keys lower-cased) the shared sanitiser would misread.
SPECIES_REWRITES = {
    "pyrus calleryana 'aristocrat": "Pyrus calleryana 'Aristocrat'",
    "malus 'cultivar'": "Malus",
}

MAX_UNPARSED_SHARE = 0.01


def clean(value) -> str | None:
    if value is None:
        return None
    return " ".join(str(value).split()) or None


class Counts:
    dropped: Counter = Counter()
    no_geometry = 0
    species: Counter = Counter()
    unreadable_species: Counter = Counter()
    dbh: Counter = Counter()
    unreadable_dbh: Counter = Counter()
    combined = 0


COUNTS = Counts()


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    species = clean(attrs.get("SPECIES"))
    if species and (species.lower() in NOT_TREE_SPECIES or is_not_a_tree(species)):
        COUNTS.dropped[species] += 1
        return False
    if attrs.get("GID") is None:
        raise RuntimeError("Palo Alto ingest: a row has no GID; the id column has changed")
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def parse_species(raw) -> str:
    """The species value for the shared sanitiser.

    Examples:
        "Platanus acerifolia 'Yarwood'" -> "Platanus acerifolia 'Yarwood'"
        "Pyrus calleryana 'Aristocrat"  -> "Pyrus calleryana 'Aristocrat'"
        "Various spp"                   -> "Unknown"
        None                            -> "Unknown"
    """
    text = clean(raw)
    if text is None or text.lower() in UNKNOWN_VALUES:
        COUNTS.species["unknown"] += 1
        return UNKNOWN_SPECIES
    text = SPECIES_REWRITES.get(text.lower(), text)
    if sanitize_species(text) is None:
        COUNTS.unreadable_species[text] += 1
        return UNKNOWN_SPECIES
    COUNTS.species["named"] += 1
    return text


def is_class_coded(attrs: dict) -> bool:
    """True where the row's sizes are class codes (the older survey's coding)."""
    return attrs.get("PRIVATE") == 0 or clean(attrs.get("CANOPYWIDTH")) in CANOPY_CLASSES


def stems(attrs: dict) -> int | None:
    return None if is_class_coded(attrs) else stem_count(attrs.get("TRUNKCOUNT"))


def diameter(attrs: dict) -> float | None:
    """Trunk diameter in inches: a class's midpoint, or the measured combined diameter."""
    raw = clean(attrs.get("DIAMETERBREASTHEIGHT"))
    if raw is None or raw in NOT_MEASURED:
        COUNTS.dbh["not measured"] += 1
        return None
    if is_class_coded(attrs) or raw == "48 +":
        midpoint = DBH_CLASSES.get(raw)
        if midpoint is None:
            COUNTS.unreadable_dbh[raw] += 1
            return None
        COUNTS.dbh["class midpoint"] += 1
        return midpoint
    try:
        inches = float(raw)
    except ValueError:
        COUNTS.unreadable_dbh[raw] += 1
        return None
    COUNTS.dbh["inches"] += 1
    n = stems(attrs)
    if n is not None and n > 1:
        COUNTS.combined += 1
        return round(combined_from_largest(inches, n), 1)
    return inches


def transform(features: list[dict]) -> pa.Table:
    attributes = [f.get("attributes") or {} for f in features]
    points = [esri_point(f.get("geometry")) for f in features]
    n = len(features)
    return pa.table({
        "tree_id": pa.array([f"{ID_PREFIX}-{a['GID']}" for a in attributes], type=pa.string()),
        "city": pa.array(["USPAO"] * n, type=pa.string()),
        "species": pa.array([parse_species(a.get("SPECIES")) for a in attributes], type=pa.string()),
        "plant_date": pa.nulls(n, type=pa.date32()),
        "latitude": pa.array([lat for lat, _ in points], type=pa.float64()),
        "longitude": pa.array([lon for _, lon in points], type=pa.float64()),
        "diameter_at_breast_height": pa.array([diameter(a) for a in attributes], type=pa.float64()),
        "stem_count": pa.array([stems(a) for a in attributes], type=pa.int32()),
    })


def drop_piled_points(table: pa.Table) -> pa.Table:
    """Drop every tree at a point more than `MAX_AT_POINT` trees share."""
    keys = [
        coordinate_key(lon, lat)
        for lon, lat in zip(table["longitude"].to_pylist(), table["latitude"].to_pylist())
    ]
    at_point = Counter(keys)
    kept = table.filter(pa.array([at_point[k] <= MAX_AT_POINT for k in keys]))
    piles = sum(1 for n in at_point.values() if n > MAX_AT_POINT)
    print(
        f"Palo Alto ingest: dropped {table.num_rows - kept.num_rows:,} trees geocoded to "
        f"{piles} shared site points, leaving {kept.num_rows:,}",
        file=sys.stderr,
    )
    return kept


def check_readable(what: str, unreadable: Counter, total: int) -> None:
    count = sum(unreadable.values())
    if not count:
        return
    print(f"Palo Alto ingest: {count} {what} unreadable: {unreadable.most_common(10)}", file=sys.stderr)
    if count > MAX_UNPARSED_SHARE * total:
        raise RuntimeError(
            f"Palo Alto ingest: {count} of {total} {what} unreadable; the column's format has changed"
        )


def tree_info() -> pa.Table:
    pages = iter_features(
        LAYER, out_fields=OUT_FIELDS, return_geometry=True, out_sr=4326, order_by="OBJECTID"
    )
    table = stream_to_table(pages, transform, keep=keep, label="Palo Alto OpenData")
    print(
        f"Palo Alto ingest: dropped {sum(COUNTS.dropped.values()):,} rows that are not trees "
        f"({dict(COUNTS.dropped)}), {COUNTS.no_geometry} with no geometry; species "
        f"{dict(COUNTS.species)}; DBH {dict(COUNTS.dbh)}, {COUNTS.combined:,} combined from "
        "the largest stem",
        file=sys.stderr,
    )
    check_readable("species values", COUNTS.unreadable_species, table.num_rows)
    check_readable("diameters", COUNTS.unreadable_dbh, table.num_rows)
    table = drop_piled_points(table)
    table = validate_coordinates(table, city="Palo Alto", city_code="USPAO")
    return enforce_tree_schema(table, city="Palo Alto", data_source="PALO_ALTO_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
