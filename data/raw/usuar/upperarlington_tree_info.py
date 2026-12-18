#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Upper Arlington, Ohio's street and park tree inventory.

Licence: none stated; displayed with attribution only, not licensed for
reuse.  The item's `licenseInfo`, `accessInformation` and `description` are
all empty (https://www.arcgis.com/home/item.html?id=df906c3349344416b47e278760f95c3f).
Nothing forbids redistribution.

Source: "Trees view" (ArcGIS item df906c3349344416b47e278760f95c3f, owner
`UpperArlingtonOhio`, the City's own account, tagged Park / parks / Upper
Arlington), the public view over the City's hosted tree layer:
`Trees_view/FeatureServer/0`, 32,913 point features on 2026-12-18 with
`dataLastEditDate` 2026-12-18.  Stored in Ohio State Plane South (EPSG:3735)
and read as WGS84 (`outSR=4326`).  The layer was loaded on the hosted service
in May 2026 (31,377 rows created by one staff account, `CreationDate`
2026-05, with a copied-in `geometry` GeoJSON text and the old system's
`uniqueid`); 1,536 rows have since been added by the City's contractor
account (`aidan.teagle_DRGPartner`, Davey Resource Group), and both keep
editing it.  It covers the City's right-of-way and park trees; 127 kept rows
(0.6%) stand inside Columbus's polygon, almost all on the Columbus side of
Kenny Road, the border street, and `validate_coordinates` drops them.
21,092 trees published on 2026-12-18.

**Which rows are trees.**  The layer keeps every tree it ever recorded:
`MT` (the maintenance task) `GONE` marks a removed tree (10,175 rows in Dec
2026, with its old species and size still filled in), and `Cond` `REMOVED`
another 94 (643 in all); both are dropped, as are `MT` `Stump` (3).  In
`SPP_bot`: `STUMP` (51), `Vacant Site` / `Vacant Site - Retired` (51) and
`PLANTING SITE-SMALL/MEDIUM/LARGE` (8) are sites, and `WOODED AREA` (179,
DBH 0) is a stand recorded as one point; all are dropped with a logged
count.  `N/A` with `Cond` `N/A` (or `null`) is a site with no tree recorded
(1,133: DBH 0 or null, the notes about private trees and resident requests)
and is dropped; `N/A` or an empty name with a real condition is a tree
nobody named (215) and publishes Unknown, as do `OTHER SPECIES` and
`COST SHARE` (a programme, not a taxon).  `HEDGE` (894) and `SHRUB`
(764) are the City's shrubs and publish the shared `Shrub` sentinel.
`Cond` `Dead` stays (a dead tree is a tree).  `Type` `Tree Trek` (186, the
City's tree-walk labels in its parks) are trees and stay.

**The id is the GlobalID** (`upperarlington-{guid}`), non-null and distinct
on all 32,913 rows; a repeated GlobalID refuses the build.  The GlobalIDs
were minted by the May 2026 load; `uniqueid`, the old system's id, is also
distinct and non-null on every row (numbers on the loaded rows, initials and
a timestamp on the contractor's), and is the fallback if the layer is ever
re-created.  `id` is null on the contractor's rows; OBJECTID is a row number.

**Species is `SPP_bot`**, the botanical name in capitals with the cultivar
unquoted after it: `SYRINGA RETICULATA IVORY SILK`, `ACER X TRUNCATUM PACIFIC
SUNSET`, `MALUS SPECIES SUGAR TYME`.  `species_of` rebuilds it as the
genus, the epithet (`x` kept for a named hybrid) and the rest quoted as the
cultivar, so the shared hygiene moves it to `cultivar`: `SPECIES` / `SP` /
`HYBRID` in the epithet slot means no epithet, an epithet written after
`SPECIES` (`AMELANCHIER SPECIES LAEVIS`) is read as the epithet, and a
hybrid formula (`THUJA STANDISHII X PLICATA GREEN GIANT`) keeps the genus
and the cultivar; `JUNIPERUS SPARTAN` and `QUERCUS CRIMSON SPIRE` name a
cultivar in the epithet slot.  Misspellings (`GLETITSIA`, `OCCIDENTALUS`,
`VELUTINIA`, `CHINESIS`) are left to the shared misspelling table.  `SPP_com` is the common name and
is not read.

**DBH is `DBH`, in inches** (median 7 among the trees with one; silver maple
26, Japanese tree lilac 4; a few tenths), 0 on most shrubs and unmeasured
rows, which the shared schema nulls.  `inv_date` is the inventory date (20,844
rows 2007-02), not a planting date: the layer has none.  There is no height
and no crown spread.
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
    "https://services5.arcgis.com/ImL8oyfZuCxsvjaT/arcgis/rest/services/"
    "Trees_view/FeatureServer/0",
    timeout=180,
)
OUT_FIELDS = "OBJECTID,GlobalID,MT,Cond,SPP_bot,DBH"
ID_PREFIX = "upperarlington"

# `MT` and `Cond` values (lower-cased) that mark a tree no longer standing.
REMOVED_MT = frozenset({"gone", "stump"})
REMOVED_COND = frozenset({"removed"})
# `SPP_bot` values (lower-cased) that are sites or stands, not trees.
NOT_TREES = frozenset({
    "stump",
    "vacant site",
    "vacant site - retired",
    "planting site-small",
    "planting site-medium",
    "planting site-large",
    "wooded area",
})
# `SPP_bot` placeholders: with no condition recorded the row is a site with
# no tree on it; with one it is a tree nobody named.
NO_NAME = frozenset({"n/a", "", "other species", "cost share"})
NO_CONDITION = frozenset({"n/a", "null", ""})
# Growth forms the shared hygiene turns into the `Shrub` sentinel.
SHRUBS = {"HEDGE": "Hedge", "SHRUB": "Shrub"}

NO_EPITHET = frozenset({"SPECIES", "SP", "SP.", "HYBRID"})
# Words in the epithet slot after `X` that begin a cultivar, not a hybrid's
# epithet (`CORNUS X STELLAR PINK`, `MAGNOLIA X JANE`), or begin one with no
# `X` at all (`QUERCUS CRIMSON SPIRE`).
CULTIVAR_WORDS = frozenset({"STELLAR", "JANE", "CRIMSON", "SPARTAN"})
# Epithets the layer writes after `SPECIES`.
EPITHETS_AFTER_SPECIES = frozenset({"LAEVIS", "LAMARKII"})
# Trailing words that are not a cultivar: a hedge note, a rank, a count.
NOT_CULTIVAR = re.compile(r"^(HEDGE|INERMIS|\d+)$")


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


class Counts:
    removed: Counter = Counter()
    sites: Counter = Counter()
    no_tree = 0
    no_id = 0
    no_geometry = 0
    rows = 0
    unnamed = 0


COUNTS = Counts()
SEEN_IDS: set[str] = set()


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    mt = (clean(attrs.get("MT")) or "").lower()
    cond = (clean(attrs.get("Cond")) or "").lower()
    if mt in REMOVED_MT:
        COUNTS.removed[f"MT {mt}"] += 1
        return False
    if cond in REMOVED_COND:
        COUNTS.removed[f"Cond {cond}"] += 1
        return False
    name = (clean(attrs.get("SPP_bot")) or "").lower()
    if name in NOT_TREES:
        COUNTS.sites[name] += 1
        return False
    if name in NO_NAME and cond in NO_CONDITION:
        COUNTS.no_tree += 1
        return False
    guid = str(attrs.get("GlobalID") or "").strip().strip("{}").lower()
    if not guid:
        COUNTS.no_id += 1
        return False
    if guid in SEEN_IDS:
        raise RuntimeError(f"Upper Arlington ingest: GlobalID {guid} is repeated")
    SEEN_IDS.add(guid)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def _cultivar(words: list[str]) -> str | None:
    words = [w for w in words if not NOT_CULTIVAR.match(w)]
    if not words:
        return None
    return " ".join(w.capitalize() for w in words)


def species_of(value) -> str | None:
    """The species value of a kept row, before the shared hygiene.

    Examples:
        "SYRINGA RETICULATA IVORY SILK"         -> "Syringa reticulata 'Ivory Silk'"
        "ACER X TRUNCATUM PACIFIC SUNSET"       -> "Acer x truncatum 'Pacific Sunset'"
        "MALUS SPECIES SUGAR TYME"              -> "Malus 'Sugar Tyme'"
        "MALUS SPECIES  2"                      -> "Malus"
        "AMELANCHIER SPECIES LAEVIS"            -> "Amelanchier laevis"
        "THUJA STANDISHII X PLICATA GREEN GIANT" -> "Thuja 'Green Giant'"
        "CORNUS X STELLAR PINK"                 -> "Cornus 'Stellar Pink'"
        "ACER GRANDIDENTATUM X SACCHARUM 'HIGHLAND PARK'" -> "Acer 'Highland Park'"
        "HEDGE"                                 -> "Hedge"
        "N/A"                                   -> None
    """
    text = clean(value)
    if text is None or text.lower() in NO_NAME:
        return None
    text = text.upper()
    if text in SHRUBS:
        return SHRUBS[text]
    # Quotes are dropped: a quoted cultivar is re-quoted below, and an
    # apostrophe inside one (`O'NEILL`) would end the quote early.
    words = text.replace("'", "").replace("’", "").split()
    genus, rest = words[0].capitalize(), words[1:]
    epithet = None
    if rest and rest[0] in NO_EPITHET:
        rest = rest[1:]
        if rest and rest[0] == "X":
            rest = rest[1:]
            if rest and rest[0] in NO_EPITHET:
                rest = rest[1:]
        if rest and rest[0] in EPITHETS_AFTER_SPECIES:
            epithet, rest = rest[0].lower(), rest[1:]
    elif rest and rest[0] == "X":
        if len(rest) > 1 and rest[1] in NO_EPITHET:
            rest = rest[2:]
        elif len(rest) > 1 and rest[1] not in CULTIVAR_WORDS:
            epithet, rest = f"x {rest[1].lower()}", rest[2:]
        else:
            rest = rest[1:]
    elif rest and rest[0] not in CULTIVAR_WORDS:
        epithet, rest = rest[0].lower(), rest[1:]
    if rest and rest[0] == "X":
        # A hybrid formula: the two parents are not one taxon, so only the
        # genus and the cultivar are kept.
        epithet, rest = None, rest[2:]
    name = genus if epithet is None else f"{genus} {epithet}"
    cultivar = _cultivar(rest)
    return f"{name} '{cultivar}'" if cultivar else name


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
        guid = str(attrs["GlobalID"]).strip().strip("{}").lower()
        COUNTS.rows += 1
        name = species_of(attrs.get("SPP_bot"))
        if name is None:
            COUNTS.unnamed += 1
        tree_id.append(f"{ID_PREFIX}-{guid}")
        species.append(name)
        latitude.append(lat)
        longitude.append(lon)
        value = attrs.get("DBH")
        dbh.append(float(value) if isinstance(value, (int, float)) else None)

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USUAR"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(
        iter_chunks(), transform, keep=keep, label="Upper Arlington OpenData"
    )
    print(
        f"Upper Arlington ingest: dropped removed trees {dict(COUNTS.removed)}, "
        f"sites {dict(COUNTS.sites)}, {COUNTS.no_tree} sites with no tree "
        f"(SPP_bot N/A, no condition), {COUNTS.no_id} with no GlobalID, "
        f"{COUNTS.no_geometry} with no geometry; {COUNTS.unnamed} kept trees "
        "unnamed",
        file=sys.stderr,
    )
    table = validate_coordinates(table, city="Upper Arlington", city_code="USUAR")
    return enforce_tree_schema(
        table, city="Upper Arlington", data_source="UPPER_ARLINGTON_OPENDATA"
    )


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
