#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Berkeley, California's City tree inventory, from the City's own ArcGIS server.

LICENCE: no licence stated; displayed with attribution only, not licensed for
reuse.  The map service publishes no copyright text, it has no portal item,
and the City's open-data portal (data.cityofberkeley.info, Socrata), whose
terms would otherwise apply, no longer lists a tree dataset: its old "City
Trees" view (x39z-ushg) now redirects to a login page.

Source: `Parks/Trees/MapServer/0`, "City_Trees_Inventory_2013", on the City's
public server gis.cityofberkeley.info (service description "Production tree
inventory editable layer"; layer description "City of Berkeley's urban forest
tree inventory.  The dataset contains trees, planting sites and stumps.  The
inventory was completed on April 30, 2013.").  The City's current Tree
Removals web map (2026) draws this service.  46,037 rows on 2026-11-30:
street, median and park trees, planting sites and stumps, surveyed by
Arborwell in 2012-13 and edited by Parks to April 2016 (`LASTUPDATE`).  It
is old, but it is the City's own system of record.  Geometry is stored in
UTM 10N (EPSG 32610) and read in WGS84 (`outSR=4326`).

The hosted copy `Trees_Test/FeatureServer/0` on the City's ArcGIS Online
(owner MFalade@cityofberkeley.info, last edited 2022-02-09) is this layer
re-keyed (`FACILITYID` `TRE-19143` for `19143`) plus 695 trees planted in
2019; it is named a test and is not read.

**The id is `FACILITYID`** (`berkeley-19143`), the inventory's own asset
number, non-null and distinct on all 46,037 rows (checked 2026-11-30); a
repeated one refuses the build.  The layer has no GlobalID, and `OBJECTID`
is a dense 1..46,037 renumbering.

**Which rows are trees.**  `ICON_TYPE` is the site kind: `T` tree (34,612),
`P` planting site (10,620), `S` stump (519), `R` removed (286).  Only `T` is
kept; a `T` row with a `Date_Removed`, a `SPECIES` of `Stump` or `Planting
Site`, or an `OTHER_TREE` note saying `stump` is dropped too.  An unseen
`ICON_TYPE` refuses the build.  `CONDITION` (percent, `0` = dead) is not
read: a dead tree is still a tree at that spot.

**Species is `SPECIES`**, a Latin name with i-Tree's conventions: `Genus
species` (two spaces) for a tree known to genus, and growth-form
placeholders (`Broadleaf Deciduous Small`, `Palm Evergreen Medium`, ...)
that publish as the leaf-habit sentinels and `Palm`.  `OTHER_TREE`, the
crew's free-text refinement, is read conservatively: a quoted cultivar
(`'Fastigiata'`) goes to `cultivar`; a full binomial (or a bare epithet
under a genus-only `SPECIES`, `Fraxinus  species` + `latifolia`) replaces a
genus-only or growth-form `SPECIES` of the same genus or form; a binomial
under a binomial `SPECIES` of the same genus lends only its cultivar.  Notes
with a `?`, a comma, a digit or a hedge (`maybe`, `like`) are ignored, as
are genus-only notes (`Ulmus spp.`) and binomials neither this inventory's
`SPECIES` column nor the shared English name table uses (`Ficus nitidia`),
so free text never invents a name.
`dead` under a growth form publishes as `Dead`.  Synonyms and misspellings
(`Platanus hybrida`, `Arecastrum romanzoffianum`) fold in the shared
schema.  `NAME` is the common name and is not mapped.  A `SPECIES` that is
not a Latin name or a known placeholder counts as unreadable; above 1% the
build is refused.

**DBH is `DBH_IN`, inches** (a string: median 7, 99th percentile 42, max
135; `NA` is unmeasured); a non-numeric value other than `NA` counts as
unreadable, above 1% refused.  **Crown spread is `SPREAD_FT`, feet**, in
3-ft classes (3..90), converted to metres.  **`HEIGHT` is total height in
feet**, estimated in 5-ft steps (5..180), converted to metres and published
as `recorded_height_m`, the inventory's own measurement kept apart from the
LIDAR lookup's `height_m`; 0 is unmeasured and nulled.  34,352 of
the 34,445 published trees carry one (median 20 ft, 6.1 m; checked
2026-12-16); the tallest, 150-180 ft, are blue gums and redwoods.
`INSTALLDATE` is empty on every row: no planting dates.
"""

import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_ms_to_date, esri_point, iter_features  # noqa: E402
from shared.ingest import (  # noqa: E402
    DEAD_SPECIES,
    PALM_SPECIES,
    UNKNOWN_CONIFER_SPECIES,
    UNKNOWN_DECIDUOUS_SPECIES,
    UNKNOWN_EVERGREEN_SPECIES,
    UNKNOWN_SPECIES,
    enforce_tree_schema,
    extract_cultivar,
    get_json_with_retry,
    sanitize_species,
    stream_to_table,
    validate_coordinates,
)
from shared.species.english import COMMON_NAME_SPECIES  # noqa: E402

SOURCE_URL = "https://gis.cityofberkeley.info/arcgis3/rest/services/Parks/Trees/MapServer/0"
LAYER = FeatureLayer(SOURCE_URL, timeout=180)
OUT_FIELDS = "OBJECTID,FACILITYID,SPECIES,OTHER_TREE,ICON_TYPE,DBH_IN,SPREAD_FT,HEIGHT,Date_Removed,INSTALLDATE"
ID_PREFIX = "berkeley"

KEPT_ICONS = frozenset({"T"})
DROPPED_ICONS = {"P": "planting site", "S": "stump", "R": "removed"}
NOT_TREE_SPECIES = frozenset({"stump", "planting site", "vacant"})
UNKNOWN_VALUES = frozenset({"#value!", "#n/a", "na", "unknown", "other"})

FEET_TO_METRES = 0.3048
MAX_UNPARSED_SHARE = 0.01

# i-Tree growth-form placeholders: `{Broadleaf|Conifer|Palm} {Deciduous|
# Evergreen} {Small|Medium|Large}`.
FORM_PLACEHOLDER = re.compile(
    r"^(broadleaf|conifer|palm) (deciduous|evergreen) (small|medium|large)( other)?$"
)
FORM_SENTINELS = {
    ("broadleaf", "deciduous"): UNKNOWN_DECIDUOUS_SPECIES,
    ("broadleaf", "evergreen"): UNKNOWN_EVERGREEN_SPECIES,
    ("conifer", "evergreen"): UNKNOWN_CONIFER_SPECIES,
    ("conifer", "deciduous"): UNKNOWN_CONIFER_SPECIES,
    ("palm", "evergreen"): PALM_SPECIES,
    ("palm", "deciduous"): PALM_SPECIES,
}

# Whole `SPECIES` values (after whitespace clean-up) the general reading gets
# wrong: a subspecies written as a cultivar, a placeholder cultivar.
SPECIES_REWRITES = {
    "Pinus contorta 'bolanderi'": "Pinus contorta",  # subsp. bolanderi, not a cultivar
    "Acer rubrum 'var'": "Acer rubrum",
}

# Genus and epithet typos in the crew's `OTHER_TREE` notes, fixed before the
# note is read (lower-cased word -> spelling).
OTHER_WORD_FIXES = {
    "chianothus": "Chionanthus",
    "cyagrus": "Syagrus",
    "chamaeciparis": "Chamaecyparis",
    "crateagus": "Crataegus",
    "lagersroemia": "Lagerstroemia",
    "lageroemia": "Lagerstroemia",
    "communus": "communis",
    "abium": "avium",
    "tometosa": "tomentosa",
    "tenuiflium": "tenuifolium",
    "parvofolia": "parvifolia",
    "propingua": "propinqua",
    "wislizenii": "wislizeni",
}
# A note that hedges or describes rather than names.
HEDGE = re.compile(r"[?,\d]|\b(maybe|like|see|prior|grove|dead|stump)\b", re.IGNORECASE)
DEAD_NOTE = re.compile(r"^dead( tree)?$", re.IGNORECASE)
STUMP_NOTE = re.compile(r"^stump$", re.IGNORECASE)
EPITHET = re.compile(r"^[a-z]+(-[a-z]+)?$")


def clean(value) -> str | None:
    if value is None:
        return None
    text = str(value).replace("×", "x").replace("\xa0", " ")
    text = " ".join(text.split())
    return text or None


class Counts:
    no_id = 0
    no_geometry = 0
    dropped: Counter = Counter()
    unparsed: Counter = Counter()
    named = 0
    source: Counter = Counter()
    dbh_unread: Counter = Counter()
    dbh_given = 0
    plant_dates = 0


COUNTS = Counts()
_SEEN_IDS: set[str] = set()


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    icon = clean(attrs.get("ICON_TYPE"))
    if icon in DROPPED_ICONS:
        COUNTS.dropped[f"ICON_TYPE {icon} ({DROPPED_ICONS[icon]})"] += 1
        return False
    if icon not in KEPT_ICONS:
        raise RuntimeError(
            f"Berkeley ingest: unseen ICON_TYPE {attrs.get('ICON_TYPE')!r}; "
            "decide whether it is a standing tree"
        )
    if attrs.get("Date_Removed") is not None:
        COUNTS.dropped["Date_Removed set"] += 1
        return False
    species = (clean(attrs.get("SPECIES")) or "").lower()
    if species in NOT_TREE_SPECIES:
        COUNTS.dropped[f"SPECIES {species}"] += 1
        return False
    if STUMP_NOTE.match(clean(attrs.get("OTHER_TREE")) or ""):
        COUNTS.dropped["OTHER_TREE stump"] += 1
        return False
    facility = clean(attrs.get("FACILITYID"))
    if facility is None:
        COUNTS.no_id += 1
        return False
    if facility in _SEEN_IDS:
        raise RuntimeError(f"Berkeley ingest: FACILITYID {facility} is repeated")
    _SEEN_IDS.add(facility)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def form_of(text: str | None) -> str | None:
    """The growth-form sentinel an i-Tree placeholder names, or None."""
    if text is None:
        return None
    match = FORM_PLACEHOLDER.match(text.lower())
    return FORM_SENTINELS[(match.group(1), match.group(2))] if match else None


def read_note(note: str | None, genus: str | None) -> str | None:
    """`OTHER_TREE` as a species string, or None when it names nothing usable.

    Examples:
        "'Fastigiata'", "Carpinus"       -> "'Fastigiata'"
        "latifolia", "Fraxinus"          -> "Fraxinus latifolia"
        "Crataegus laevigata", None      -> "Crataegus laevigata"
        "Ulmus x parvofolia 'Frontier'"  -> "Ulmus x parvifolia 'Frontier'"
        "pennsylvanica?", "Fraxinus"     -> None
        "Ulmus spp.", None               -> None  (genus only)
        "alternate, simple, ovate", None -> None
    """
    note = clean(note)
    if note is None or note.upper() == "NA":
        return None
    if note[0] in "'\"":
        return note
    if HEDGE.search(note):
        return None
    words = [OTHER_WORD_FIXES.get(w.lower(), w) for w in note.split()]
    note = " ".join(words)
    if genus is not None and len(words) == 1 and EPITHET.match(note):
        note = f"{genus} {note}"
    taxon = sanitize_species(note)
    if taxon is None or " " not in taxon:
        return None
    return note[0].upper() + note[1:]


_KNOWN_TAXA: set[str] = set()


def known_taxa() -> set[str]:
    """The binomials a crew note may name: every taxon this inventory's own
    `SPECIES` column uses, plus every taxon the shared English common-name
    table resolves to.  A note naming anything else (`Ficus nitidia`, `Pinus
    tenuifolium` -- a Pittosporum epithet under a pine) is not read, so free
    text never publishes a name no inventory or reference uses."""
    if not _KNOWN_TAXA:
        payload = get_json_with_retry(
            LAYER.query_url,
            params={
                "where": "1=1",
                "outFields": "SPECIES",
                "returnDistinctValues": "true",
                "returnGeometry": "false",
                "f": "json",
            },
            timeout=LAYER.timeout,
        )
        values = [(f.get("attributes") or {}).get("SPECIES") for f in payload.get("features") or []]
        if not values:
            raise RuntimeError("Berkeley ingest: no distinct SPECIES values returned")
        names = [clean(v) for v in values] + list(COMMON_NAME_SPECIES.values())
        _KNOWN_TAXA.update(t for t in (sanitize_species(n) for n in names if n) if t)
    return _KNOWN_TAXA


def parse_species(raw, note) -> str | None:
    """The species value for the shared sanitiser.

    Examples:
        "Acer rubrum", None                            -> "Acer rubrum"
        "Carpinus betulus", "'Fastigiata'"             -> "Carpinus betulus 'Fastigiata'"
        "Ulmus parvifolia", "Ulmus x parvifolia 'Frontier'" -> "Ulmus parvifolia 'Frontier'"
        "Fraxinus  species", "latifolia"               -> "Fraxinus latifolia"
        "Broadleaf Deciduous Small", "Cercis occidentalis" -> "Cercis occidentalis"
        "Broadleaf Deciduous Small", "dead"            -> "Dead"
        "Broadleaf Deciduous Small", None              -> "Unknown deciduous"
        "#VALUE!", None                                -> "Unknown"
    """
    text = clean(raw)
    if text is not None:
        COUNTS.named += 1
        text = SPECIES_REWRITES.get(text, text)
    form = form_of(text)
    base = None if form or text is None else sanitize_species(text)
    if text is not None and form is None and base is None and text.lower() not in UNKNOWN_VALUES:
        COUNTS.unparsed[text] += 1
    genus = base.split()[0] if base else None
    genus_only = base is not None and " " not in base

    note_text = clean(note) or ""
    refined = read_note(note, genus if genus_only else None)
    if refined is not None and refined[0] in "'\"":
        if base is not None:
            COUNTS.source["SPECIES + OTHER_TREE cultivar"] += 1
            return f"{text} {refined}"
    elif refined is not None:
        refined_taxon = sanitize_species(refined)
        refined_genus = refined_taxon.split()[0]
        known = refined_taxon in known_taxa()
        if known and (form is not None or (genus_only and refined_genus == genus)):
            COUNTS.source["OTHER_TREE refines SPECIES"] += 1
            return refined
        if base is not None and refined_genus == genus:
            cultivar = extract_cultivar(refined)
            if cultivar:
                COUNTS.source["SPECIES + OTHER_TREE cultivar"] += 1
                return f"{text} '{cultivar}'"
    if form is not None:
        if DEAD_NOTE.match(note_text):
            COUNTS.source["growth form, noted dead"] += 1
            return DEAD_SPECIES
        COUNTS.source["growth form"] += 1
        return form
    if base is None:
        if text is None:
            COUNTS.source["no species"] += 1
            return None
        COUNTS.source["unknown"] += 1
        return UNKNOWN_SPECIES
    COUNTS.source["SPECIES"] += 1
    return text


def diameter(raw) -> float | None:
    text = clean(raw)
    if text is None or text.upper() == "NA":
        return None
    COUNTS.dbh_given += 1
    try:
        value = float(text)
    except ValueError:
        COUNTS.dbh_unread[text] += 1
        return None
    return value if value > 0 else None


def crown_width(raw) -> float | None:
    text = clean(raw)
    if text is None or text.upper() == "NA":
        return None
    try:
        feet = float(text)
    except ValueError:
        return None
    return round(feet * FEET_TO_METRES, 3) if feet > 0 else None


def height(raw) -> float | None:
    return round(float(raw) * FEET_TO_METRES, 2) if raw is not None and raw > 0 else None


def plant_date(raw) -> date | None:
    value = esri_ms_to_date(raw)
    if value is not None:
        COUNTS.plant_dates += 1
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
    species: list[str | None] = []
    planted: list[date | None] = []
    latitude: list[float] = []
    longitude: list[float] = []
    dbh: list[float | None] = []
    crown: list[float | None] = []
    heights: list[float | None] = []

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        tree_id.append(f"{ID_PREFIX}-{clean(attrs['FACILITYID'])}")
        species.append(parse_species(attrs.get("SPECIES"), attrs.get("OTHER_TREE")))
        planted.append(plant_date(attrs.get("INSTALLDATE")))
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(diameter(attrs.get("DBH_IN")))
        crown.append(crown_width(attrs.get("SPREAD_FT")))
        heights.append(height(attrs.get("HEIGHT")))

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USBRK"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array(planted, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
        "crown_width_m": pa.array(crown, type=pa.float64()),
        "recorded_height_m": pa.array(heights, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Berkeley OpenData")
    dropped = ", ".join(f"{n:,} {why}" for why, n in COUNTS.dropped.most_common())
    print(
        f"Berkeley ingest: dropped {sum(COUNTS.dropped.values()):,} rows that are not "
        f"standing trees ({dropped}), {COUNTS.no_id} with no FACILITYID, "
        f"{COUNTS.no_geometry} with no geometry; {COUNTS.plant_dates} planting dates; "
        f"species from {dict(COUNTS.source)}",
        file=sys.stderr,
    )
    unparsed = sum(COUNTS.unparsed.values())
    if unparsed:
        print(
            f"Berkeley ingest: {unparsed} SPECIES values unreadable: "
            f"{COUNTS.unparsed.most_common(10)}",
            file=sys.stderr,
        )
    if COUNTS.named and unparsed / COUNTS.named > MAX_UNPARSED_SHARE:
        raise RuntimeError(
            f"Berkeley ingest: {unparsed} of {COUNTS.named} SPECIES values "
            "unreadable; the field's format has changed"
        )
    dbh_unread = sum(COUNTS.dbh_unread.values())
    if COUNTS.dbh_given and dbh_unread / COUNTS.dbh_given > MAX_UNPARSED_SHARE:
        raise RuntimeError(
            f"Berkeley ingest: {dbh_unread} of {COUNTS.dbh_given} DBH_IN values "
            f"unreadable ({COUNTS.dbh_unread.most_common(5)}); the field's format has changed"
        )
    table = validate_coordinates(table, city="Berkeley", city_code="USBRK")
    table = enforce_tree_schema(table, city="Berkeley", data_source="BERKELEY_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
