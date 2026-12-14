#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Pasadena, California's public (street right-of-way) trees.

LICENCE: no licence stated; displayed with attribution only, not licensed for
reuse.  The service's ArcGIS Online item (593b88391b614123890f54a1db8fbf55,
owner `CityOfPasadenaCAGIS`, "Street ROW Trees", snippet "the limited,
public-facing data set of the City's public tree inventory") has empty
`licenseInfo` and `accessInformation`, the service publishes no copyright
text, and the City's open data hub (data.cityofpasadena.net) states no terms
of use (its footer links are template placeholders).

Source: `Street_ROW_Trees/FeatureServer/0` on the City's ArcGIS Online
organisation (pasgis), the only tree inventory the City publishes: 57,070
rows on 2026-11-30, every one `Status_Text = Active` and
`Classification_Text = Street Tree`.  Park trees are not published (the
City's other tree layers are a 13-row 2014 collector test and an empty
Landmark Trees layer).  The layer was last edited 2023-03-14.  Geometry is
stored in California State Plane V feet (EPSG 2229) and read in WGS84
(`outSR=4326`).

**The id is `Tree_Rec`** (`pasadena-69861`), the tree's record number in the
City's tree management system: non-null and distinct on all 57,070 rows
(checked 2026-11-30 with a grouped `having COUNT > 1` query, which returned
nothing; a repeat refuses the build here).  `OBJECTID` (2..82,791) is the
hosted layer's own and would renumber on a republish; `Alt_Tree_ID` is a
per-street site number and repeats.

**Which rows are trees.**  The inventory records sites as species values in
`Genus`: `PLANTING SITE` (LARGE/MEDIUM/SMALL), `UNDER PROCESS /PLANT` (a
site queued for planting; recorded either as the genus or as `UNDER` +
`PROCESS /PLANT`), `HOMEOWNER REFUSED`, `NO ROOM FOR REPLANT` and `STUMP`.
Those rows are dropped and counted.

**Species is `Genus` + `Species`** (upper case, `QUERCUS` / `AGRIFOLIA`),
combined with `normalize_species_parts`.  `SPP`/`SPP.` epithets are genus
only; `PALM SPP.` is the Palm sentinel; `OTHER`, the `ZADD nn`/`Z ADD 01`
codes and the empty-genus `ZESE` rows are Unknown.  This inventory's
truncated or cultivar-bearing values are rewritten in `REWRITES` (`UNEDO
(MARINA)`, `VELUTINA 'modesto'`, `CUNNINGHAM`, `MAJESTIC`, ...).  Eighteen
rows have no genus and a common name only; the three named ones are
resolved in `COMMON_ONLY` from the inventory's own genus/common pairs.  The
`Common_Name` column is never published.  A genus/species pair that does
not read as a taxon counts as unreadable; above 1% the build is refused.

**DBH is `Trunk_Dia`, whole inches** (mean 14, max 130; camphor trees
average 21, crape myrtles 5); 0 is nulled by the schema.  No planting date,
height or crown spread is recorded.
"""

import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.ingest import (  # noqa: E402
    PALM_SPECIES,
    UNKNOWN_SPECIES,
    enforce_tree_schema,
    normalize_species_parts,
    sanitize_species,
    stream_to_table,
    validate_coordinates,
)

SOURCE_URL = (
    "https://services2.arcgis.com/zNjnZafDYCAJAbN0/arcgis/rest/services/"
    "Street_ROW_Trees/FeatureServer/0"
)
LAYER = FeatureLayer(SOURCE_URL, timeout=180)
OUT_FIELDS = "OBJECTID,Tree_Rec,Common_Name,Genus,Species,Status_Text,Trunk_Dia"
ID_PREFIX = "pasadena"

# Statuses that are a standing tree.  Every row was `Active` on 2026-11-30; a
# new status value is refused rather than guessed at.
TREE_STATUS = frozenset({"ACTIVE"})

# Genus values that record a site, not a tree.
NOT_TREE_GENUS = frozenset({"PLANTING SITE", "UNDER PROCESS /PLANT", "UNDER", "HOMEOWNER", "STUMP"})
# `NO` + `ROOM FOR REPLANT`: a site the City cannot replant.
NOT_TREE_PAIRS = frozenset({("NO", "ROOM FOR REPLANT")})

UNKNOWN_GENUS = frozenset({"OTHER", "ZADD", "Z"})
PALM_GENUS = frozenset({"PALM"})
GENUS_ONLY_EPITHETS = frozenset({"", "SPP", "SPP."})

# (GENUS, SPECIES) pairs, upper-cased, that are not a plain binomial.
REWRITES = {
    ("PALO", "VERDE"): "Parkinsonia",  # common name PALO VERDE; a genus, not a pair
    ("APPLE", "SPP"): "Malus domestica",  # common name `MALUS DOMESTICA`
    ("ARBUTUS", "UNEDO (MARINA)"): "Arbutus 'Marina'",
    ("FRAXINUS", "VELUTINA 'MODESTO'"): "Fraxinus velutina 'Modesto'",
    ("JUNIPERUS", "CHINENSIS 'TORULOSA'"): "Juniperus chinensis 'Torulosa'",
    ("ERIOBOTRYA", "JAPONICA - COPPERTONE"): "Eriobotrya japonica 'Coppertone'",
    ("ARCHONTOPHOENIX", "CUNNINGHAM"): "Archontophoenix cunninghamiana",
    ("RHAPHIOLEPIS", "MAJESTIC"): "Rhaphiolepis 'Majestic Beauty'",  # INDIAN HAWTHORN
    ("VITEX", "AGNUS"): "Vitex agnus-castus",
    # 467 rows, LAVENDER BLOOM; no other city spells it, so species_audit
    # cannot pair it.  The shared synonym map takes the name from here.
    ("TABEBUIA", "AVELLANDAE"): "Tabebuia avellanedae",
}

# Rows with an empty `Genus` that carry a common name; each resolved from the
# rows of this inventory that carry both (INCENSE CEDAR is CALOCEDRUS
# DECURRENS on 248 rows, RED OAK is QUERCUS BOREALIS on 36).  `ZESE` (6 rows)
# names nothing and is Unknown.
COMMON_ONLY = {
    "INCENSE CEDAR": "Calocedrus decurrens",
    "RED OAK": "Quercus rubra",
    "CHINESE FRINGE": "Chionanthus retusus",
}

MAX_UNPARSED_SHARE = 0.01


def clean(value) -> str:
    if value is None:
        return ""
    return " ".join(str(value).replace("\xa0", " ").split())


class Counts:
    no_id = 0
    no_geometry = 0
    dropped: Counter = Counter()
    unparsed: Counter = Counter()
    named = 0
    source: Counter = Counter()


COUNTS = Counts()
_SEEN_IDS: set[int] = set()


def tree_rec(attrs: dict) -> int | None:
    value = attrs.get("Tree_Rec")
    return int(value) if value is not None else None


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    status = clean(attrs.get("Status_Text")).upper()
    if status not in TREE_STATUS:
        raise RuntimeError(
            f"Pasadena ingest: unexpected Status_Text {status!r}; decide whether "
            "it is a standing tree before publishing it"
        )
    genus = clean(attrs.get("Genus")).upper()
    epithet = clean(attrs.get("Species")).upper()
    if genus in NOT_TREE_GENUS or genus.startswith("PLANTING SITE") or (genus, epithet) in NOT_TREE_PAIRS:
        COUNTS.dropped[" ".join(p for p in (genus, epithet) if p)] += 1
        return False
    rec = tree_rec(attrs)
    if rec is None:
        COUNTS.no_id += 1
        return False
    if rec in _SEEN_IDS:
        raise RuntimeError(f"Pasadena ingest: Tree_Rec {rec} is repeated")
    _SEEN_IDS.add(rec)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def parse_species(genus_raw, epithet_raw, common_raw) -> str:
    """The species value for the shared sanitiser.

    Examples:
        "QUERCUS", "AGRIFOLIA", "LIVE OAK"         -> "Quercus agrifolia"
        "EUCALYPTUS", "SPP.", "EUCALYPTUS SPECIES" -> "Eucalyptus"
        "FRAXINUS", "VELUTINA 'modesto'", ...      -> "Fraxinus velutina 'Modesto'"
        "PALM", "SPP.", "PALM SPECIES"             -> "Palm"
        "ZADD", "09", "ZADD 09"                    -> "Unknown"
        "", "", "INCENSE CEDAR"                    -> "Calocedrus decurrens"
    """
    genus = clean(genus_raw)
    epithet = clean(epithet_raw)
    key = (genus.upper(), epithet.upper())
    if not genus:
        resolved = COMMON_ONLY.get(clean(common_raw).upper())
        COUNTS.source["common name (no genus)" if resolved else "unknown"] += 1
        return resolved or UNKNOWN_SPECIES
    if key[0] in UNKNOWN_GENUS:
        COUNTS.source["unknown"] += 1
        return UNKNOWN_SPECIES
    if key[0] in PALM_GENUS:
        COUNTS.source["palm"] += 1
        return PALM_SPECIES
    COUNTS.named += 1
    if key in REWRITES:
        value = REWRITES[key]
    elif key[1] in GENUS_ONLY_EPITHETS:
        value = normalize_species_parts(genus, None)
    else:
        value = normalize_species_parts(genus, epithet)
    if sanitize_species(value) is None:
        COUNTS.unparsed[f"{genus} {epithet}"] += 1
        COUNTS.source["unknown"] += 1
        return UNKNOWN_SPECIES
    COUNTS.source["genus + species"] += 1
    return value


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
    species: list[str] = []
    latitude: list[float] = []
    longitude: list[float] = []
    dbh: list[float | None] = []

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        tree_id.append(f"{ID_PREFIX}-{tree_rec(attrs)}")
        species.append(parse_species(attrs.get("Genus"), attrs.get("Species"), attrs.get("Common_Name")))
        latitude.append(lat)
        longitude.append(lon)
        diameter = attrs.get("Trunk_Dia")
        dbh.append(float(diameter) if diameter is not None else None)

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USPAS"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Pasadena OpenData")
    dropped = ", ".join(f"{n:,} {why}" for why, n in COUNTS.dropped.most_common())
    print(
        f"Pasadena ingest: dropped {sum(COUNTS.dropped.values()):,} rows that are "
        f"not trees ({dropped}), {COUNTS.no_id} with no Tree_Rec, "
        f"{COUNTS.no_geometry} with no geometry; species from {dict(COUNTS.source)}",
        file=sys.stderr,
    )
    unparsed = sum(COUNTS.unparsed.values())
    if unparsed:
        print(
            f"Pasadena ingest: {unparsed} genus/species pairs unreadable: "
            f"{COUNTS.unparsed.most_common(10)}",
            file=sys.stderr,
        )
    if COUNTS.named and unparsed / COUNTS.named > MAX_UNPARSED_SHARE:
        raise RuntimeError(
            f"Pasadena ingest: {unparsed} of {COUNTS.named} genus/species pairs "
            "unreadable; the layer's species format has changed"
        )
    table = validate_coordinates(table, city="Pasadena", city_code="USPAS")
    table = enforce_tree_schema(
        table, city="Pasadena", data_source="PASADENA_OPENDATA"
    )
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
