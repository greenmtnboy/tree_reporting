#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Fremont, California's tree inventory, from the City's own ArcGIS server.

LICENCE: no licence stated; displayed with attribution only, not licensed for
reuse.  The layer is not on the City's open-data portal (whose items carry
the licence text "City of Fremont Open Data"); the service's
`copyrightText` and description are empty, and the City's ArcGIS Online web
map that serves it ("City of Fremont - Tree Inventory Delivery",
295147170de0449e9077b8335ca26284) has empty `licenseInfo` and
`accessInformation`.

Source: `CRM/TreeInventory/MapServer/1` ("Trees") on egis.fremont.gov, the
City of Fremont eGIS service its Accela CRM reads: the City-wide street and
park tree inventory delivered by the survey contractor in November 2020
(`DELIVERY_DATE` / `RUN_DATE` 2020-11-06; every `DATEADDED` is a 2020 survey
day).  70,755 rows on 2026-11-30, all `ARCHIVED = No`; `MAINTEN_02` says
12,389 are City maintained and 58,366 privately maintained (Fremont's street
trees are the adjacent owner's to maintain) -- all are inventory trees and
all are kept.  Layer 0 of the same service is the vacant planting sites and
is not read.  The `Landscape/Tree_Inventory` FeatureServer on the same host
is a 331-row work-order collection (action items, replacements), not an
inventory, and is not read either.

**The id is `PRIMARYID`** (`fremont-{PRIMARYID}`), the survey's own tree
number: non-null and distinct on all 70,755 rows, 6,676..103,955 with gaps
(checked 2026-11-30); a repeat refuses the build.  `OBJECTID` and `TREE_KEY`
are both a dense 1..70,755 row number of the delivery load.

**Which rows are trees.**  `STATUS` is `Alive`, `Dead` or `Stump`; a
`Stump` status or a `SCIENTIFIC` of `Stump` is dropped (814 rows; 701 have
both).  Dead trees are standing trees and stay, under their recorded species.

**Species is `SCIENTIFIC`**, a binomial with the cultivar already quoted
(`Fraxinus angustifolia 'Raywood'`); `GENUS` is an older copy (`Arecastrum`
for Syagrus) and `CULTIVAR` only repeats the quoted cultivar (its two
unquoted extras, `Acer x freemanii` + `Freeman` and one `Modesto` on a
Maytenus, are not cultivars), so neither is read.  i-Tree growth-form
placeholders (`Broadleaf Deciduous Small`, `Conifer Evergreen Large`,
`Palm Evergreen Medium`) publish as the leaf-habit sentinels and `Palm`;
`Unidentified spp.` and `Other tree` are `Unknown`.  Mis-encoded characters
are dropped (`Erythrina crista-\\xc2\\x90galli`, a mangled U+2010 hyphen,
reads `Erythrina crista-galli`), and the few non-standard forms are
rewritten in `SCIENTIFIC_REWRITES`.  A value that does not read as a taxon
counts as unreadable; above 1% the build is refused.  `COMMONNAME` is not
mapped.

**DBH is `DBH`, whole inches** (median 10, 99th percentile 37, max 125;
the `DBHRANGE` class beside it, `6-12in` ..., agrees); the 86 zeros are
nulled by the schema.  No planting date (`DATEADDED` is the survey day), no
height and no crown spread are recorded.  Geometry is stored in California
State Plane III feet (EPSG 2227) and read in WGS84 (`outSR=4326`).
"""

import re
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.ingest import (  # noqa: E402
    PALM_SPECIES,
    UNKNOWN_CONIFER_SPECIES,
    UNKNOWN_DECIDUOUS_SPECIES,
    UNKNOWN_EVERGREEN_SPECIES,
    UNKNOWN_SPECIES,
    enforce_tree_schema,
    sanitize_species,
    stream_to_table,
    validate_coordinates,
)

SOURCE_URL = "https://egis.fremont.gov/accela/rest/services/CRM/TreeInventory/MapServer/1"
LAYER = FeatureLayer(SOURCE_URL, timeout=180)
OUT_FIELDS = "OBJECTID,PRIMARYID,SCIENTIFIC,STATUS,DBH"
ID_PREFIX = "fremont"

NOT_TREE_STATUS = frozenset({"stump"})
NOT_TREE_SPECIES = frozenset({"stump"})
UNKNOWN_VALUES = frozenset({"unidentified spp.", "other tree", "unknown"})

# i-Tree growth-form placeholders: `{Broadleaf|Conifer|Palm} {Deciduous|
# Evergreen} {Small|Medium|Large}`.
FORM_PLACEHOLDER = re.compile(
    r"^(broadleaf|conifer|palm) (deciduous|evergreen) (small|medium|large)$"
)
FORM_SENTINELS = {
    ("broadleaf", "deciduous"): UNKNOWN_DECIDUOUS_SPECIES,
    ("broadleaf", "evergreen"): UNKNOWN_EVERGREEN_SPECIES,
    ("conifer", "evergreen"): UNKNOWN_CONIFER_SPECIES,
    ("conifer", "deciduous"): UNKNOWN_CONIFER_SPECIES,
    ("palm", "evergreen"): PALM_SPECIES,
}

# Values whose shape the shared sanitiser would misread.
SCIENTIFIC_REWRITES = {
    # `Arbutus 'Marina'` is a hybrid cultivar, not a variety.
    "Arbutus var. marina": "Arbutus 'Marina'",
    "Malus x 'Louisa'": "Malus 'Louisa'",
    # The intergeneric hybrid; a leading `x` reads as a genus.
    "x Chiranthofremontia lenzii": "Chiranthofremontia lenzii",
}

MAX_UNPARSED_SHARE = 0.01


def clean(value) -> str | None:
    if value is None:
        return None
    text = str(value).replace("\xa0", " ")
    # Drop characters mangled by a wrong decode (a U+2010 hyphen published as
    # `\xc2\x90` in `Erythrina crista-galli`).
    text = "".join(ch for ch in text if ord(ch) < 128)
    text = " ".join(text.split())
    return text or None


class Counts:
    no_id = 0
    no_geometry = 0
    rows = 0
    dropped: Counter = Counter()
    unparsed: Counter = Counter()
    source: Counter = Counter()


COUNTS = Counts()
_SEEN_IDS: set[str] = set()


def id_of(attrs: dict) -> str | None:
    value = attrs.get("PRIMARYID")
    if value is None:
        return None
    number = float(value)
    if not number.is_integer() or number <= 0:
        return None
    return str(int(number))


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    COUNTS.rows += 1
    status = (clean(attrs.get("STATUS")) or "").lower()
    scientific = (clean(attrs.get("SCIENTIFIC")) or "").lower()
    if status in NOT_TREE_STATUS or scientific in NOT_TREE_SPECIES:
        COUNTS.dropped["stump"] += 1
        return False
    ident = id_of(attrs)
    if ident is None:
        COUNTS.no_id += 1
        return False
    if ident in _SEEN_IDS:
        raise RuntimeError(f"Fremont ingest: PRIMARYID {ident} is repeated")
    _SEEN_IDS.add(ident)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def parse_species(raw) -> str | None:
    """The species value for the shared sanitiser.

    Examples:
        "Fraxinus angustifolia 'Raywood'" -> "Fraxinus angustifolia 'Raywood'"
        "Broadleaf Deciduous Small"       -> "Unknown deciduous"
        "Palm Evergreen Large"            -> "Palm"
        "Unidentified spp."               -> "Unknown"
        "Arbutus var. marina"             -> "Arbutus 'Marina'"
        None                              -> None
    """
    text = clean(raw)
    if text is None:
        COUNTS.source["no species"] += 1
        return None
    form = FORM_PLACEHOLDER.match(text.lower())
    if form:
        COUNTS.source["growth-form placeholder"] += 1
        return FORM_SENTINELS[(form.group(1), form.group(2))]
    if text.lower() in UNKNOWN_VALUES:
        COUNTS.source["unknown"] += 1
        return UNKNOWN_SPECIES
    text = SCIENTIFIC_REWRITES.get(text, text)
    if sanitize_species(text) is None:
        COUNTS.unparsed[text] += 1
        return UNKNOWN_SPECIES
    COUNTS.source["scientific name"] += 1
    return text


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
        tree_id.append(f"{ID_PREFIX}-{id_of(attrs)}")
        species.append(parse_species(attrs.get("SCIENTIFIC")))
        latitude.append(lat)
        longitude.append(lon)
        diameter = attrs.get("DBH")
        dbh.append(float(diameter) if diameter is not None else None)

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USFMT"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Fremont OpenData")
    print(
        f"Fremont ingest: read {COUNTS.rows:,} rows; dropped "
        f"{sum(COUNTS.dropped.values()):,} that are not trees "
        f"({dict(COUNTS.dropped)}), {COUNTS.no_id} with no PRIMARYID, "
        f"{COUNTS.no_geometry} with no geometry; species from {dict(COUNTS.source)}",
        file=sys.stderr,
    )
    unparsed = sum(COUNTS.unparsed.values())
    if unparsed:
        print(
            f"Fremont ingest: {unparsed} scientific names unreadable: "
            f"{COUNTS.unparsed.most_common(10)}",
            file=sys.stderr,
        )
    if table.num_rows and unparsed / table.num_rows > MAX_UNPARSED_SHARE:
        raise RuntimeError(
            f"Fremont ingest: {unparsed} of {table.num_rows} scientific names "
            "unreadable; the SCIENTIFIC field's format has changed"
        )
    table = validate_coordinates(table, city="Fremont", city_code="USFMT")
    table = enforce_tree_schema(table, city="Fremont", data_source="FREMONT_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
