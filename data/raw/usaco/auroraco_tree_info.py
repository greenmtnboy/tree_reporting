#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580", "tzdata"]
# ///
"""Aurora, Colorado's tree inventory, from the City's own ArcGIS Online organisation.

LICENCE: no licence stated; displayed with attribution only, not licensed for
reuse.  The open-data item (57e72a34af8348bfb7b9a24d5fbcd698, "Trees",
owner `rwitsell_CoA`, "Public trees in Aurora, CO", listed on Aurora Open
Data, data-auroraco.opendata.arcgis.com) carries only the "City of Aurora
Data Download Disclaimer" (no warranty, use at the requestor's risk,
indemnify the City); that is a disclaimer, not a licence, and it forbids
nothing.  The view's own service item (4c6d1d6a861c4f859259d05c3acde20d,
"Trees_public", owner `PROS_Shared`) quotes Esri's Apache 2.0 notice from the
ArcGIS Tree Inventory solution template: that licenses the template, not
the City's data.

Source: `Trees_public_d2e03763c35b47d1875d2b413c76fbda/FeatureServer/0` on
services3.arcgis.com/0Va1ID99NSrNyyPX (org "City of Aurora, Colorado Maps",
maintained by Parks, Recreation & Open Space Forestry), the public view of
the City's editable tree layer filtered to `publicview = Yes`: 72,432 rows on
2026-11-30, street, park, median, golf-course and some private trees.  The
layer is edited in place (editor tracking; `created_date` since the
2024-10-16 migration into the Esri Tree Inventory schema, OBJECTID
737,164..810,819 with gaps).

**The id is the GlobalID** (`auroraco-{guid}`), non-null and distinct on all
72,432 rows (checked 2026-11-30); a repeated GlobalID refuses the build.
`assetid` (the address-based "Tree ID", `1770NMACOST-04`) is null on 115
rows and repeated on 31, so it is not the grain.

**Which rows are trees.**  `spacestatus` is a planting-space state:
`Planted` (60,354) is a tree; `Other` (294, almost all ash under EAB
treatment, with genus and diameter) is a tree too.  `Available` (planting
sites), `Stump`, `Retired` (removed; 1,977 with a `retiredate`) and `NTA`
("Need To Attribute": mostly sites whose tree and stump removal is
completed) are dropped, as is the one row with no status.  `Residential
Private Tree` / `Private` rows (~3,000, `ownedby` Private) are trees the
inventory records and stay.

**Species is `genus` + `species` + `cultivar`**, three coded-value fields
whose domain codes are their display names (Title-case epithets,
`Pennsylvanica`).  Rewrites before the shared sanitiser: an epithet `spec.`
means genus only; an epithet that repeats the genus (`Catalpa speciosa`,
`Quercus Robur`) is cut; the genus `Acer x` is `Acer x {epithet}`; `×` is
`x`; `Cornis` is `Cornus`, `Serulata` is `serrulata`; `x gambelii` (cultivar
`Gila Monster`, a hybrid whose other parent is not recorded) is genus only.
The `cultivar` domain holds two author abbreviations (`Engelm`, `Warder Ex
Engelm.`) and a repeated epithet (`reticulata`), which are not cultivars and
are dropped.  The `commonname` column ("Maple; Norway") is never published;
it is read only where the genus is missing (a handful of rows, through
`LOCAL_COMMON_NAMES`, each checked against rows carrying both) or is a bare
genus that the common name pins to one species (`GENUS_REFINE`).  A genus
that does not read as a taxon counts as unreadable; above 1% the build is
refused.

**DBH is `diameter`, inches** (median 15, 99th percentile 39; 0 and the few
four-figure keying errors are nulled by the schema).  `height` is empty.
**`multistem` says single or multiple** (`No` on 38k trees, `Yes` on 5k,
blank on 21k), published as `stem_count` 1 or 2 (at least two); blank is no
count.  **A multi-stem tree's `diameter` is near the combined diameter**:
within a genus, multi-stem trees run 1.05x a single tree's, where a largest
stem would run about 0.6-0.75x and a sum 1.5x or more
(docs/MULTI_STEM.md, 2026-12-21); it is published as recorded.

**`installdate`** is set on ~6,000 rows: year-only plantings stored as
Mountain-time midnight on 1 January (07:00 UTC) or on the 21st of March or
September (a season), and recent plantings stamped at entry.  Read in
America/Denver so a Mountain midnight stays on its own day.  No placeholder
date is stamped across rows; the schema nulls the one future date.
"""

import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import (  # noqa: E402
    FeatureLayer,
    esri_ms_to_datetime,
    esri_point,
    iter_features,
)
from shared.diameters import stem_count  # noqa: E402
from shared.ingest import (  # noqa: E402
    UNKNOWN_SPECIES,
    enforce_tree_schema,
    sanitize_species,
    stream_to_table,
    validate_coordinates,
)

SOURCE_URL = (
    "https://services3.arcgis.com/0Va1ID99NSrNyyPX/arcgis/rest/services/"
    "Trees_public_d2e03763c35b47d1875d2b413c76fbda/FeatureServer/0"
)
LAYER = FeatureLayer(SOURCE_URL, timeout=180)
OUT_FIELDS = "OBJECTID,globalid,genus,species,cultivar,commonname,diameter,installdate,spacestatus,multistem"
ID_PREFIX = "auroraco"
MOUNTAIN = ZoneInfo("America/Denver")

# `spacestatus` values that hold a tree.
TREE_STATUS = frozenset({"Planted", "Other"})

GENUS_REWRITES = {"Cornis": "Cornus"}
EPITHET_REWRITES = {"serulata": "serrulata"}
# Epithets that say "no species" (`spec.`) or that are a hybrid with an
# unrecorded other parent.
GENUS_ONLY_EPITHETS = frozenset({"spec.", "spec", "sp.", "sp", "x gambelii"})
# `cultivar` domain values that are not cultivars.
NOT_CULTIVARS = frozenset({"engelm", "warder ex engelm.", "reticulata"})

# `commonname` values for rows with no genus.  Each is a value the inventory
# also carries beside a genus and epithet, and these are those pairings.
LOCAL_COMMON_NAMES = {
    "Catalpa; Western": "Catalpa speciosa",
    "Chokecherry; Sucker Punch": "Prunus virginiana 'Sucker Punch'",
    "Linden; American": "Tilia americana",
    "Oak; Bur": "Quercus macrocarpa",
    "Oak; Swamp White": "Quercus bicolor",
}
UNKNOWN_COMMON = frozenset({"unknown", "other", "fruit", "sapindaceae"})
# A bare genus whose common name names one species of it.
GENUS_REFINE = {
    ("Acer", "Maple; Red"): "Acer rubrum",
    ("Carya", "Pecan"): "Carya illinoinensis",
    ("Liriodendron", "Tulip Tree"): "Liriodendron tulipifera",
    ("Pinus", "Pine; Bristlecone"): "Pinus aristata",
}

GENUS_SHAPE = re.compile(r"^[A-Z][a-z]+( x)?$")
MAX_UNPARSED_SHARE = 0.01


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).replace("\xa0", " ").split())
    return text or None


class Counts:
    no_id = 0
    no_geometry = 0
    dropped: Counter = Counter()
    unparsed: Counter = Counter()
    named = 0
    source: Counter = Counter()


COUNTS = Counts()
_SEEN_IDS: set[str] = set()


def guid_of(attrs: dict) -> str | None:
    guid = str(attrs.get("globalid") or "").strip().strip("{}").lower()
    return guid or None


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    status = clean(attrs.get("spacestatus"))
    if status not in TREE_STATUS:
        COUNTS.dropped[f"status {status or 'empty'}"] += 1
        return False
    guid = guid_of(attrs)
    if guid is None:
        COUNTS.no_id += 1
        return False
    if guid in _SEEN_IDS:
        raise RuntimeError(f"Aurora, CO ingest: GlobalID {guid} is repeated")
    _SEEN_IDS.add(guid)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def botanical_name(genus_code, epithet_code, cultivar_code) -> str | None:
    """The inventory's three name fields as one string for the sanitiser.

    Examples:
        "Gleditsia", "Triacanthos", "Shademaster" -> "Gleditsia triacanthos 'Shademaster'"
        "Malus", "spec.", "Spring Snow"           -> "Malus 'Spring Snow'"
        "Catalpa", "Catalpa speciosa", None        -> "Catalpa speciosa"
        "Acer x", "freemanii", "Autumn Blaze"      -> "Acer x freemanii 'Autumn Blaze'"
        "Picea", "Pungens", "Engelm"               -> "Picea pungens"
        None, None, None                           -> None
    """
    genus = clean(genus_code)
    if genus is None:
        return None
    genus = GENUS_REWRITES.get(genus, genus)
    hybrid = genus.endswith(" x")
    genus = genus.removesuffix(" x")
    epithet = (clean(epithet_code) or "").replace("×", "x").lower() or None
    if epithet is not None:
        if epithet.startswith(genus.lower() + " "):
            epithet = epithet[len(genus) + 1:]
        if epithet in GENUS_ONLY_EPITHETS:
            epithet = None
    if epithet is not None:
        epithet = EPITHET_REWRITES.get(epithet, epithet)
        if hybrid and not epithet.startswith("x "):
            epithet = f"x {epithet}"
    name = " ".join(part for part in (genus, epithet) if part)
    cultivar = clean(cultivar_code)
    if cultivar and cultivar.lower() not in NOT_CULTIVARS:
        name = f"{name} '{cultivar}'"
    return name


def parse_species(attrs: dict) -> str | None:
    common = clean(attrs.get("commonname"))
    genus = clean(attrs.get("genus"))
    name = botanical_name(attrs.get("genus"), attrs.get("species"), attrs.get("cultivar"))
    if name is None:
        if common in LOCAL_COMMON_NAMES:
            COUNTS.source["common name (no genus)"] += 1
            return LOCAL_COMMON_NAMES[common]
        if common is not None and common.lower() in UNKNOWN_COMMON:
            COUNTS.source["unknown"] += 1
            return UNKNOWN_SPECIES
        if common is not None:
            COUNTS.unparsed[f"common {common}"] += 1
        COUNTS.source["no species"] += 1
        return None
    COUNTS.named += 1
    if not GENUS_SHAPE.match(GENUS_REWRITES.get(genus, genus)) or sanitize_species(name) is None:
        COUNTS.unparsed[name] += 1
    refined = GENUS_REFINE.get((genus, common))
    if refined is not None and clean(attrs.get("species")) is None:
        COUNTS.source["common name refines genus"] += 1
        return refined
    COUNTS.source["botanical name"] += 1
    return name


def plant_date(value) -> date | None:
    stamp = esri_ms_to_datetime(value)
    return stamp.astimezone(MOUNTAIN).date() if stamp else None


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
    planted: list[date | None] = []
    latitude: list[float] = []
    longitude: list[float] = []
    dbh: list[float | None] = []
    stems: list[int | None] = []

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        tree_id.append(f"{ID_PREFIX}-{guid_of(attrs)}")
        species.append(parse_species(attrs))
        planted.append(plant_date(attrs.get("installdate")))
        latitude.append(lat)
        longitude.append(lon)
        diameter = attrs.get("diameter")
        dbh.append(float(diameter) if diameter is not None else None)
        stems.append(stem_count(attrs.get('multistem')))

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USACO"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array(planted, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
        "stem_count": pa.array(stems, type=pa.int32()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Aurora, CO OpenData")
    dropped = ", ".join(f"{n:,} {why}" for why, n in COUNTS.dropped.most_common())
    print(
        f"Aurora, CO ingest: dropped {sum(COUNTS.dropped.values()):,} rows that are "
        f"not trees ({dropped}), {COUNTS.no_id} with no GlobalID, "
        f"{COUNTS.no_geometry} with no geometry; species from {dict(COUNTS.source)}",
        file=sys.stderr,
    )
    unparsed = sum(COUNTS.unparsed.values())
    if unparsed:
        print(
            f"Aurora, CO ingest: {unparsed} species values unreadable: "
            f"{COUNTS.unparsed.most_common(10)}",
            file=sys.stderr,
        )
    if COUNTS.named and unparsed / COUNTS.named > MAX_UNPARSED_SHARE:
        raise RuntimeError(
            f"Aurora, CO ingest: {unparsed} of {COUNTS.named} species values "
            "unreadable; the genus/species domains' format has changed"
        )
    table = validate_coordinates(table, city="Aurora, CO", city_code="USACO")
    table = enforce_tree_schema(
        table, city="Aurora, CO", data_source="AURORA_CO_OPENDATA"
    )
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
