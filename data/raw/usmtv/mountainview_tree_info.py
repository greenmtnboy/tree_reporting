#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Mountain View, California's tree inventory, from the City's own ArcGIS server.

LICENCE: the portal item (72667718eb9b427d95b6eb55e25c36a7 on ArcGIS Online,
owner `Cmvgis`, "Trees", "City of Mountain View tree inventory") states in
its `licenseInfo`: "The data available on this portal, including Geographic
Information Systems ("GIS") data, maps, tables, numbers, graphics, and text
(hereinafter collectively referred to as the "Information"), is provided AS
IS and for you to view, access, copy, distribute and otherwise use the
Information at your own risk. ..." followed by a no-warranty clause.  That is
an express permission to copy and distribute, not a named licence; credit is
"City of Mountain View, ESRI" (`accessInformation`).

Source: `Public/Trees/MapServer/0` on maps.mountainview.gov (City of Mountain
View GIS), the service's only layer: 35,192 rows on 2026-11-30, "Primarily
trees maintained by the City" -- street trees (`Subtype` 3), park trees
(11), vacant and other sites (4), a few hundred development and private
trees drawn from as-built plans and orthophotos (6, 20, 999).  `Subtype`
publishes no domain and the layer no `editingInfo`; `OBJECTID` runs
1..91,776 with gaps (edited in place, not reloaded).  Stored in California
State Plane III feet (EPSG 6420), read in WGS84 (`outSR=4326`).
`Public/Trees_old` is the same 35,192 rows and is not read.

**The id is `FACILITYID`** (`mountainview-{FACILITYID}`): non-null and
distinct on 34,269 rows (checked 2026-11-30); a repeat refuses the build.
882 rows have none and 41 carry the literal `private` -- development and
private trees from as-built plans, nearly all without species or size --
and are dropped with a count.  There is no GlobalID.

**Which rows are trees.**  `TREEGROUP = Vacant` (5,084 rows, `Subtype` 4)
is an empty planting site; ~580 of them still carry the species and size of
the tree that stood there, and are dropped all the same.  A `SPECIES` of
`Vacant` or `NONE` is dropped wherever it appears.  `NP-Parks`, `NP-PGE`
and `NP-Owner` groups (112 rows) carry species and sizes like any other
tree and stay.

**Species is `SPECIES`**, a Title-Cased binomial (`Platanus X Acerifolia`,
`Acer Xfreemanii`) that the shared sanitiser reads; this inventory's own
misspellings and non-taxon forms are rewritten in `SPECIES_REWRITES` first.
`Variety` is the cultivar (`Raywood` on 606 ashes) and is quoted onto the
name; `Texensis` and `Canadensis` on Cercis are botanical varieties, not
cultivars, and `Multi` is a stem form, so those are not.  Where `SPECIES` is
empty the common name `NAME` is resolved (this inventory's few forms the
shared English table lacks are in `LOCAL_COMMON_NAMES`); it is never
published.  A species value that does not read as a taxon counts as
unreadable; above 1% the build is refused.

**DBH is `DIAMETER`, whole inches** (median 9, 95th percentile 27, max
120); `Circumference` is in inches too (circumference / diameter = pi on
every row carrying both), so it fills `DIAMETER` where that is empty
(`circumference / pi`).  0 is nulled by the schema.  `HEIGHT` is set on 85
rows and is not read; `CANOPYSHP` is empty.

**`INSTALLDATE`** is a plant date only from the 2000s on.  17,364 rows carry
a day in 1993 (nearly all April-May; median DBH 13 in): the inventory survey, not a
planting; and 7,199 carry 2006-12-31 (median DBH 5 in), a bulk-load stamp.
Both are nulled.  Stamps are UTC midnight (three are Pacific midnight,
07:00 UTC), so the UTC calendar date is the date entered.
"""

import math
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import (  # noqa: E402
    FeatureLayer,
    esri_ms_to_date,
    esri_point,
    iter_features,
)
from shared.ingest import (  # noqa: E402
    UNKNOWN_SPECIES,
    enforce_tree_schema,
    sanitize_species,
    stream_to_table,
    validate_coordinates,
)
from shared.species.english import species_from_common_name  # noqa: E402

SOURCE_URL = "https://maps.mountainview.gov/arcgis/rest/services/Public/Trees/MapServer/0"
LAYER = FeatureLayer(SOURCE_URL, timeout=180)
OUT_FIELDS = (
    "OBJECTID,FACILITYID,NAME,SPECIES,Variety,DIAMETER,Circumference,"
    "INSTALLDATE,TREEGROUP"
)
ID_PREFIX = "mountainview"

NOT_TREE_GROUPS = frozenset({"vacant"})
NOT_TREE_SPECIES = frozenset({"vacant", "none"})
NO_ID = frozenset({"private"})
UNKNOWN_VALUES = frozenset({"unknown"})

# `INSTALLDATE` stamps that are not plantings: the 1993 survey year and the
# 2006 bulk-load day.
SURVEY_YEAR = 1993
PLACEHOLDER_DATE = date(2006, 12, 31)

# This inventory's own spellings (keys lower-cased) the shared sanitiser
# would misread or keep as a false binomial.
SPECIES_REWRITES = {
    "fraxinus augustifola": "Fraxinus angustifolia",
    "fraxinus angustifola": "Fraxinus angustifolia",
    "fraxinus holo": "Fraxinus angustifolia",  # F. holotricha, a synonym
    "fraxinus holo. 'moraine'": "Fraxinus angustifolia 'Moraine'",
    "arbutus marina": "Arbutus 'Marina'",  # a hybrid cultivar, NAME `Marina Madrone`
    "arbutas marina": "Arbutus 'Marina'",
    "betulautilis jacquemontii": "Betula utilis",  # var. jacquemontii
    "cedrus dearara": "Cedrus deodara",
    "feijoe sellowiana": "Feijoa sellowiana",
    "geijera parvilflora": "Geijera parviflora",
    "lyonothamnus f. asplenifol.": "Lyonothamnus floribundus",  # subsp. aspleniifolius
    "notholithocarpus densifilorus": "Notholithocarpus densiflorus",
    "pistache chinensis": "Pistacia chinensis",
    "podpcarpis gracilior": "Podocarpus gracilior",
    "suquoia sempervirens": "Sequoia sempervirens",
    "tristania confertra": "Tristania conferta",
    "prunus kwanzan": "Prunus serrulata 'Kanzan'",
    "prunus nucipersica": "Prunus persica",  # nectarine, var. nucipersica
    "parkinsonia x desert-museum": "Parkinsonia 'Desert Museum'",
    "lycianthus rantonneti": "Lycianthes rantonnetii",
    # Italian cypress under a New World genus: NAME is `Italian Cypress`.
    "hesperocyparis sempervirens": "Cupressus sempervirens",
    # Common names typed into the botanical column.
    "chinese pistache": "Pistacia chinensis",
    "evergreen pear": "Pyrus kawakamii",
    "mexican fan palm": "Washingtonia robusta",
    "oak species": "Quercus",
}

# `Variety` values that are not cultivars.
NOT_CULTIVARS = frozenset({"texensis", "canadensis", "multi"})

# `NAME` values the shared English table does not resolve (used only where
# `SPECIES` is empty).
LOCAL_COMMON_NAMES = {
    "coast redwood": "Sequoia sempervirens",
    "valley oak": "Quercus lobata",
    "sour gum": "Nyssa sylvatica",
    "western sycamore": "Platanus racemosa",
    "chinese fringe": "Chionanthus retusus",
    "chitalpa": "Chitalpa tashkentensis",
    "silk (mimosa)": "Albizia julibrissin",
    "strawberry": "Arbutus unedo",
}

MAX_UNPARSED_SHARE = 0.01


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).replace("\xa0", " ").split())
    return text or None


class Counts:
    no_id: Counter = Counter()
    no_geometry = 0
    dropped: Counter = Counter()
    unparsed: Counter = Counter()
    named = 0
    source: Counter = Counter()
    survey_dates = 0
    placeholder_dates = 0
    from_circumference = 0


COUNTS = Counts()
_SEEN_IDS: set[str] = set()


def facility_id(attrs: dict) -> str | None:
    value = clean(attrs.get("FACILITYID"))
    if value is None or value.lower() in NO_ID:
        return None
    return value


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    group = (clean(attrs.get("TREEGROUP")) or "").lower()
    species = (clean(attrs.get("SPECIES")) or "").lower()
    if group in NOT_TREE_GROUPS:
        COUNTS.dropped[f"TREEGROUP {group}"] += 1
        return False
    if species in NOT_TREE_SPECIES:
        COUNTS.dropped[f"SPECIES {species}"] += 1
        return False
    fid = facility_id(attrs)
    if fid is None:
        COUNTS.no_id[clean(attrs.get("FACILITYID")) or "null"] += 1
        return False
    if fid in _SEEN_IDS:
        raise RuntimeError(f"Mountain View ingest: FACILITYID {fid} is repeated")
    _SEEN_IDS.add(fid)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def resolve_common(name: str | None) -> str | None:
    if name is None:
        return None
    local = LOCAL_COMMON_NAMES.get(name.lower())
    if local is not None:
        return local
    resolved = species_from_common_name(name)
    return resolved if resolved and sanitize_species(resolved) else None


def parse_species(raw, variety, name) -> str | None:
    """The species value for the shared sanitiser, cultivar quoted on.

    Examples:
        "Fraxinus Augustifola", "Raywood", None -> "Fraxinus angustifolia 'Raywood'"
        "Cercis Canadensis", "Texensis", None   -> "Cercis Canadensis"
        "Arbutus Marina", None, None            -> "Arbutus 'Marina'"
        None, None, "London Plane"              -> "Platanus x hispanica"
        "Unknown", None, None                   -> "Unknown"
        None, None, None                        -> None
    """
    text = clean(raw)
    cultivar = clean(variety)
    if text is not None:
        COUNTS.named += 1
        text = SPECIES_REWRITES.get(text.lower(), text)
        if text.lower() in UNKNOWN_VALUES:
            COUNTS.source["unknown"] += 1
            return UNKNOWN_SPECIES
        if sanitize_species(text) is None:
            COUNTS.unparsed[text] += 1
            COUNTS.source["unreadable"] += 1
            return None
        COUNTS.source["SPECIES"] += 1
        if cultivar and cultivar.lower() not in NOT_CULTIVARS and "'" not in text:
            return f"{text} '{cultivar.strip(chr(34))}'"
        return text
    # A `Variety` that is itself a full quoted name (`Lagerstroemia x
    # "Tuscarora"`) on a row with no `SPECIES`.
    if cultivar and '"' in cultivar:
        COUNTS.source["Variety"] += 1
        return cultivar.replace('"', "'").replace(" x '", " '")
    common = resolve_common(clean(name))
    if common is not None:
        COUNTS.source["NAME (no SPECIES)"] += 1
        return common
    COUNTS.source["no species"] += 1
    return None


def plant_date(value) -> date | None:
    day = esri_ms_to_date(value)
    if day is None:
        return None
    if day.year == SURVEY_YEAR:
        COUNTS.survey_dates += 1
        return None
    if day == PLACEHOLDER_DATE:
        COUNTS.placeholder_dates += 1
        return None
    return day


def diameter(attrs: dict) -> float | None:
    value = attrs.get("DIAMETER")
    if value is not None:
        return float(value)
    circumference = attrs.get("Circumference")
    if circumference:
        COUNTS.from_circumference += 1
        return round(float(circumference) / math.pi, 1)
    return None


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

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        tree_id.append(f"{ID_PREFIX}-{facility_id(attrs)}")
        species.append(parse_species(attrs.get("SPECIES"), attrs.get("Variety"), attrs.get("NAME")))
        planted.append(plant_date(attrs.get("INSTALLDATE")))
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(diameter(attrs))

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USMTV"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array(planted, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Mountain View OpenData")
    dropped = ", ".join(f"{n:,} {why}" for why, n in COUNTS.dropped.most_common())
    print(
        f"Mountain View ingest: dropped {sum(COUNTS.dropped.values()):,} rows that are "
        f"not trees ({dropped}), {sum(COUNTS.no_id.values()):,} with no FACILITYID "
        f"({dict(COUNTS.no_id)}), {COUNTS.no_geometry} with no geometry; "
        f"{COUNTS.survey_dates:,} {SURVEY_YEAR} survey dates and "
        f"{COUNTS.placeholder_dates:,} {PLACEHOLDER_DATE} stamps nulled; "
        f"{COUNTS.from_circumference} DBH from circumference; species from "
        f"{dict(COUNTS.source)}",
        file=sys.stderr,
    )
    unparsed = sum(COUNTS.unparsed.values())
    if unparsed:
        print(
            f"Mountain View ingest: {unparsed} species values unreadable: "
            f"{COUNTS.unparsed.most_common(10)}",
            file=sys.stderr,
        )
    if COUNTS.named and unparsed / COUNTS.named > MAX_UNPARSED_SHARE:
        raise RuntimeError(
            f"Mountain View ingest: {unparsed} of {COUNTS.named} species values "
            "unreadable; the SPECIES column's format has changed"
        )
    table = validate_coordinates(table, city="Mountain View", city_code="USMTV")
    table = enforce_tree_schema(
        table, city="Mountain View", data_source="MOUNTAIN_VIEW_OPENDATA"
    )
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
