#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Breda's municipal trees: the Gemeente Breda "Bomen" layer.

Source: the hosted `Bomen` FeatureServer (layer 0) on the city's ArcGIS
Online organisation, published through data-breda.hub.arcgis.com and
catalogued on data.overheid.nl as "Bomen Breda"
(https://data.overheid.nl/dataset/bomen-breda) under CC0 1.0 ("locaties van
de bomen in Breda", updated "onregelmatig", irregularly).  117,103 rows on
2026-12-09, read 1,000 a page in EPSG:4326.

**`HB_ADM_boomnummer` is the key** (`breda-{boomnummer}`, e.g.
`breda-B00000001`): the catalogue's "Boomnummer: Uniek nummer", a `B` and
eight digits on every row, non-null and distinct over all 117,103.  The
layer's `GlobalID` is distinct too but is the hosted layer's own, regenerated
when the City overwrites the layer, and `OBJECTID` is 1..N.  A row without a
number is dropped with a count.  The number was distinct until 2026-12-16,
when one (`B00122509`) came back on two rows; a repeat now keeps its first row
and is dropped with a count, since `enforce_tree_schema` refuses a repeat and
one stray row would otherwise stop the whole city.

**Species is `HB_SRT_soortwet`**, the scientific name with a quoted cultivar
(`Tilia europaea 'Pallida'`; 574 values).  `parse_name` takes the cultivar to
the LAST quote, so `'Westhof's Glorie'` and `'Paul's Scarlet'` survive their
apostrophes (the shared extractor stops at the first), and the few misspelt,
abbreviated or unterminated values are mapped by hand in `NAME_FIXES`.
`Weet niet` ("don't know", 14,146 rows), `Onbekend` ("unknown", 19), the
placeholder `name` (22) and `ZoDoetieDaNie` (1) publish as `Unknown`, as do
the 1,848 rows with no name at all.  `HB_SRT_soortned`, the Dutch name, is not
read (it is loosely joined: 3,937 `Fagus sylvatica` points are labelled
`Beukenhaag`, "beech hedge", yet stand a median 6 m from their nearest
neighbour like any street tree, and are kept).

The layer publishes no diameter, height, crown spread or planting date, and
no status column; no species value names a stump or an empty site.  Only the
key, the RD coordinates (not read; the geometry is requested in WGS84) and
the two names are published.
"""

import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features
from shared.ingest import (
    UNKNOWN_SPECIES,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/SgHNk1qzR4I13Wum/arcgis/rest/services/"
    "Bomen/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,HB_ADM_boomnummer,HB_SRT_soortwet"
ID_PREFIX = "breda-"

# `HB_SRT_soortwet` values that name no taxon.
UNIDENTIFIED = frozenset({"weet niet", "onbekend", "niet bekend", "name", "zodoetiedanie"})
QUOTES = "'‘’"

# Whole values (whitespace collapsed): misspellings, abbreviations,
# unterminated quotes and an unquoted cultivar.
NAME_FIXES = {
    "Aesculus hippocastannum Baumanni": "Aesculus hippocastanum 'Baumannii'",
    "Crataegus laevigata Masekii": "Crataegus laevigata 'Masekii'",
    "Gymnocladus dioica": "Gymnocladus dioicus",
    "Morus nigra (veredeling)": "Morus nigra",  # "(grafted)"
    "Platanus acerifolia 'Alphens Globe'": "Platanus acerifolia 'Alphen's Globe'",
    "Populus canescens 'Witte v. Haamstede": "Populus canescens 'Witte van Haamstede'",
    "Prunus serr. 'Sunset Boulevard": "Prunus serrulata 'Sunset Boulevard'",
    "Quercus robur 'Fastigiate Koster'": "Quercus robur 'Fastigiata Koster'",
    "Salix sepulcralis 'Trisitis'": "Salix sepulcralis 'Tristis'",
    "Ulmus hollandica 'Vegetata'": "Ulmus hollandica 'Vegeta'",
    # `Zilverlinde`, silver lime, in the Dutch column: T. tomentosa 'Petiolaris'.
    "Tilia 'Petiolaris'": "Tilia tomentosa 'Petiolaris'",
    # Euchlora is its own hybrid, not a selection of T. x europaea.
    "Tilia europaea 'Euchlora'": "Tilia x euchlora",
    "Tilia x europaea 'Euchlora'": "Tilia x euchlora",
    # "Zwarte linde", black lime: a Dutch name in the cultivar's place.
    "Tilia europaea 'Zwarte Linde'": "Tilia x europaea",
    "Cedrus libani 'Atlantica Glauca'": "Cedrus atlantica 'Glauca'",
    "Fraxinus xanthoxyloides 'dumosa'": "Fraxinus xanthoxyloides var. dumosa",
}

dropped: Counter[str] = Counter()
seen: set[str] = set()


def parse_name(raw: str | None) -> tuple[str | None, str | None]:
    """`(species text, cultivar)` from one `HB_SRT_soortwet` value."""
    text = " ".join((raw or "").split())
    if not text:
        return None, None
    if text.lower() in UNIDENTIFIED:
        return UNKNOWN_SPECIES, None
    text = NAME_FIXES.get(text, text)
    starts = [i for i, ch in enumerate(text) if ch in QUOTES]
    if not starts:
        return text, None
    first, last = starts[0], starts[-1]
    inner = text[first + 1 : last] if last > first else text[first + 1 :]
    inner = " ".join(inner.split()).strip(" -")
    cultivar = None
    if inner and any(c.isalpha() for c in inner):
        cultivar = inner[:1].upper() + inner[1:]
    return text[:first].strip() or None, cultivar


def keep(feature: dict) -> bool:
    rec = feature.get("attributes") or {}
    if not (rec.get("HB_ADM_boomnummer") or "").strip():
        dropped["no HB_ADM_boomnummer"] += 1
        return False
    number = rec["HB_ADM_boomnummer"].strip()
    if number in seen:
        dropped["repeated HB_ADM_boomnummer"] += 1
        return False
    seen.add(number)
    return True


def transform(features: list[dict]) -> pa.Table:
    tree_id, species, cultivar, latitude, longitude = [], [], [], [], []
    for feature in features:
        rec = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        name, selection = parse_name(rec.get("HB_SRT_soortwet"))
        tree_id.append(f"{ID_PREFIX}{rec['HB_ADM_boomnummer'].strip()}")
        species.append(name if name is not None else UNKNOWN_SPECIES)
        cultivar.append(selection)
        latitude.append(lat)
        longitude.append(lon)
    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["NLBRD"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "cultivar": pa.array(cultivar, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array([None] * n, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(
        iter_features(LAYER, out_fields=FIELDS, return_geometry=True, out_sr=4326),
        transform, keep=keep, label="Breda Bomen",
    )
    if dropped:
        print(
            "Breda: dropped " + ", ".join(f"{n} ({why})" for why, n in dropped.items()),
            file=sys.stderr,
        )
    table = validate_coordinates(table, city="Breda", city_code="NLBRD")
    table = enforce_tree_schema(table, city="Breda", data_source="BREDA_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
