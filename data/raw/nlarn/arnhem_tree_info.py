#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Arnhem's municipal trees: Gemeente Arnhem's "Bomenkaart".

Source: layer 0 of the `OpenData/Bomenkaart` MapServer on the city's own
ArcGIS Server (geo.arnhem.nl), catalogued on data.overheid.nl as "Bomenkaart
Arnhem" (https://data.overheid.nl/dataset/bomenkaart-arnhem) under CC BY 4.0.
47,024 rows on 2026-12-09, read 2,000 to a page (the layer's
`maxRecordCount`) in OBJECTID order with geometry reprojected to WGS84.  The
layer is the city's tree-management register: `EIGENAAR` is Gemeente Arnhem
on 46,773 rows; the 251 others (third parties, unrecorded) are trees the city
inspects and are kept.

**`BOOMNUMMER` is the key** (`arnhem-{BOOMNUMMER}`), the tree number the
city's map shows, `{wijk}.{buurt}.B.{n}` (`04.02.B.0752`): non-null and
distinct over all 47,024 rows on 2026-12-09.  The layer publishes no GlobalID
and the MapServer's OBJECTID is dense 1..47,024, the sign of a layer reloaded
whole, so it is not used.  A row without a number is dropped with a count;
`enforce_tree_schema` refuses a repeat.

**Species is `BOOMSOORT`**, the scientific name with a quoted cultivar
(`Fraxinus excelsior 'Westhof's Glorie'`, 1,564 ashes).  `parse_name` takes
the cultivar from the first quote to the last, so the apostrophe inside
Westhof's, Paul's or Faassen's does not cut it, and reads straight, curly
and double quotes alike (`Malus domestica "Lunterse Pippeling'`,
`Pyrus pyrifolia'Chojuro'`).  It strips an all-caps trade name (`Acer
freemanii AUTUMN BLAZE ('Jeffersred')`, `Betula nigra DURA HEAT`) and a
placeholder cultivar (`cv.`, `sp.`: "some cultivar"), keeps a
`var.`/`subsp.`/`f.` pair, and reads an unquoted word after the epithet as the
cultivar (`Fraxinus excelsior Westhofs Glorie`).  `Niet ingevuld` ("not
filled in", 33) publishes as Unknown, as do the 88 rows with no species.
Spellings the shared sanitiser does not know are corrected in `NAME_FIXES`
and `EPITHET_FIXES` (`Nothafagus`, `Cornus kausa`, `Tilia hetrophylla`, ...);
`Prunus rubrum 'Red Point'` (Prunus welded to an Acer rubrum cultivar)
publishes as Unknown.  `NEDERLANDSE_NAAM`, the Dutch name, is not read.

**`STAMDIAMETERKLASSE` is a trunk-diameter class in cm** (`< 20 cm`, `20 tot
30 cm`, `30 tot 50 cm`, `50 tot 100 cm`, `100 tot 150 cm`, `>150 cm`),
published as the class midpoint in inches (`< 20` as 10 cm, the open top
class as 175).  `N.v.t.` ("not applicable", 98), `Niet te beoordelen`
("cannot be assessed", 30) and empty are null.  **`KROONDIAMETER_ACTUEEL`
is a crown-diameter class** (`< 5 m` .. `> 20 m`), published as the midpoint
in `crown_width_m` (`< 5` as 2.5, `> 20` as 22.5); `Leeg` ("empty", 1,214),
`Niet te beoordelen` and empty are null.  A class label this ingest does not
know is counted, and more than 1% of rows refuses the build.  **`PLANTJAAR`
is the planting year** as text (1750-2026, 255 empty), published as 1
January of it.

The register has no status value for a stump or an empty site, and nothing
in the species column says so either: every row is a tree.  Dead trees stay.
About two dozen rows carry a free-text remark that the tree is gone (`Boom
weg`, `Boompunt verwijderen`); remarks are not parsed, and those rows are
published until the city removes them.
"""

import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    UNKNOWN_SPECIES,
    cm_to_inches,
    enforce_tree_schema,
    parse_plant_date_year,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features

# Kept in step with `arnhem_update_time.py`.
LAYER = FeatureLayer(
    "https://geo.arnhem.nl/arcgis/rest/services/OpenData/Bomenkaart/MapServer/0",
    timeout=300,
)
OUT_FIELDS = "OBJECTID,BOOMNUMMER,BOOMSOORT,PLANTJAAR,STAMDIAMETERKLASSE,KROONDIAMETER_ACTUEEL"
ID_PREFIX = "arnhem-"

# `STAMDIAMETERKLASSE`, cm -> midpoint.  The open top class takes half the
# class below's width again.
DBH_CLASS_CM = {
    "< 20 cm": 10.0,
    "20 tot 30 cm": 25.0,
    "30 tot 50 cm": 40.0,
    "50 tot 100 cm": 75.0,
    "100 tot 150 cm": 125.0,
    "> 150 cm": 175.0,
}
# `KROONDIAMETER_ACTUEEL`, metres -> midpoint.
CROWN_CLASS_M = {
    "< 5 m": 2.5,
    "5 tot 10 m": 7.5,
    "10 tot 15 m": 12.5,
    "15 tot 20 m": 17.5,
    "> 20 m": 22.5,
}
NOT_MEASURED = frozenset({"", "n.v.t.", "niet te beoordelen", "leeg"})
MAX_CLASS_PARSE_FAILURES = 0.01

QUOTES = "'\"‘’“”`"
UNIDENTIFIED = frozenset({"niet ingevuld", "onbekend"})
PLACEHOLDER_WORDS = frozenset({"cv", "cv.", "sp", "sp."})
RANKS = {"var": "var.", "var.": "var.", "subsp": "subsp.", "subsp.": "subsp.",
         "ssp.": "subsp.", "f": "f.", "f.": "f."}
HYBRID = {"x", "×"}
# Whole values the parser cannot read right, mapped before parsing.
NAME_FIXES = {
    "Acer Norwegian 'Sunset'": "Acer 'Norwegian Sunset'",
    "Acer Norweigian 'Sunset'": "Acer 'Norwegian Sunset'",
    "Malus liset": "Malus 'Liset'",
    'Malus "Jaonagold"': "Malus domestica 'Jonagold'",
    "Prunus pandorra": "Prunus 'Pandora'",
    "Prunus 'Schmittii'": "Prunus x schmittii",
    "Prunus a. 'Sunburst'": "Prunus avium 'Sunburst'",
    "Pyrus communis caucasica": "Pyrus communis subsp. caucasica",
    # RESISTA is the trade series `'Rebona'` is sold in, not an epithet.
    "Ulmus resista 'Rebona'": "Ulmus 'Rebona'",
    # Prunus welded to an Acer rubrum cultivar.
    "Prunus rubrum 'Red Point'": UNKNOWN_SPECIES,
}
GENUS_FIXES = {"Nothafagus": "Nothofagus"}
# Misspelt binomials the shared sanitiser does not fold.
EPITHET_FIXES = {
    "Abies nordmaniana": "Abies nordmanniana",
    "Carya illinionensis": "Carya illinoinensis",
    "Cornus kausa": "Cornus kousa",
    "Cupressus arizona": "Cupressus arizonica",
    "Larix leptolepis": "Larix kaempferi",
    "Paulownia fortunie": "Paulownia fortunei",
    "Populus tricocarpa": "Populus trichocarpa",
    "Tetradium danielii": "Tetradium daniellii",
    "Tilia heryana": "Tilia henryana",
    "Tilia hetrophylla": "Tilia heterophylla",
    "Viburnum oppulus": "Viburnum opulus",
}

dropped: Counter[str] = Counter()


class ClassReader:
    """Reads one banded column, counting the labels it does not know."""

    def __init__(self, name: str, classes: dict[str, float]):
        self.name = name
        self.classes = {self._key(k): v for k, v in classes.items()}
        self.read = 0
        self.failures: Counter[str] = Counter()

    @staticmethod
    def _key(value: str) -> str:
        # `>150 cm` and `> 150 cm` are one class.
        return " ".join(value.replace("<", "< ").replace(">", "> ").split())

    def __call__(self, value: str | None) -> float | None:
        self.read += 1
        text = self._key(value or "")
        if text.lower() in NOT_MEASURED:
            return None
        mid = self.classes.get(text)
        if mid is None:
            self.failures[text] += 1
        return mid

    def check(self) -> None:
        bad = sum(self.failures.values())
        if not bad:
            return
        share = bad / max(self.read, 1)
        print(
            f"Arnhem: {bad} unreadable `{self.name}` values ({share:.2%}): "
            f"{self.failures.most_common(10)}",
            file=sys.stderr,
        )
        if share > MAX_CLASS_PARSE_FAILURES:
            raise RuntimeError(
                f"Arnhem `{self.name}`: {share:.2%} of rows carry a class this ingest "
                "does not know; the register has changed its classes"
            )


dbh_class = ClassReader("STAMDIAMETERKLASSE", DBH_CLASS_CM)
crown_class = ClassReader("KROONDIAMETER_ACTUEEL", CROWN_CLASS_M)


def parse_name(raw: str | None) -> tuple[str | None, str | None]:
    """`(species text, cultivar)` from one `BOOMSOORT` value."""
    text = " ".join((raw or "").split())
    if not text:
        return None, None
    text = NAME_FIXES.get(text, text)
    if text.lower() in UNIDENTIFIED or text == UNKNOWN_SPECIES:
        return UNKNOWN_SPECIES, None
    starts = [i for i, ch in enumerate(text) if ch in QUOTES]
    cultivar = None
    head = text
    if starts:
        first, last = starts[0], starts[-1]
        head = text[:first]
        inner = text[first + 1 : last] if last > first else text[first + 1 :]
        inner = " ".join(inner.split()).strip(" -()")
        if inner and any(c.isalpha() for c in inner):
            cultivar = inner
    # Drop an all-caps trade name and an opening bracket before the quote:
    # `Acer freemanii AUTUMN BLAZE ('Jeffersred')`, `Betula nigra DURA HEAT`.
    words = [
        w for w in head.replace("(", " ").replace("×", " × ").split()
        if not (len(w) > 2 and w.isupper())
    ]
    words = [w for w in words if w.lower() not in PLACEHOLDER_WORDS]
    if not words:
        return UNKNOWN_SPECIES, None
    genus = GENUS_FIXES.get(words[0].capitalize(), words[0].capitalize())
    name = [genus]
    rest = words[1:]
    if rest and rest[0].lower() in HYBRID:
        name.append("x")
        rest = rest[1:]
    if rest and rest[0][:1].islower():
        name.append(rest[0])
        rest = rest[1:]
        if len(rest) >= 2 and rest[0].lower() in RANKS:
            name += [RANKS[rest[0].lower()], rest[1].lower()]
            rest = rest[2:]
    # `Tilia flavescens x 'Glenleven'`: a stray hybrid sign before the quote.
    rest = [w for w in rest if w.lower() not in HYBRID]
    if rest and cultivar is None:
        # An unquoted cultivar: `Fraxinus excelsior Westhofs Glorie`.
        cultivar = " ".join(w if w[:1].isupper() else w.capitalize() for w in rest)
    if cultivar is not None and cultivar[:1].islower():
        cultivar = cultivar[:1].upper() + cultivar[1:]
    binomial = " ".join(name)
    return EPITHET_FIXES.get(binomial, binomial), cultivar


def keep(feature: dict) -> bool:
    rec = feature.get("attributes") or {}
    if not (rec.get("BOOMNUMMER") or "").strip():
        dropped["no BOOMNUMMER"] += 1
        return False
    return True


def transform(features: list[dict]) -> pa.Table:
    tree_id, species, cultivar, plant_date = [], [], [], []
    latitude, longitude, dbh, crown_width = [], [], [], []
    for feature in features:
        rec = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        name, selection = parse_name(rec.get("BOOMSOORT"))
        dbh_cm = dbh_class(rec.get("STAMDIAMETERKLASSE"))
        tree_id.append(f"{ID_PREFIX}{rec['BOOMNUMMER'].strip()}")
        species.append(name)
        cultivar.append(selection)
        plant_date.append(parse_plant_date_year((rec.get("PLANTJAAR") or "").strip() or None))
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(cm_to_inches(dbh_cm))
        crown_width.append(crown_class(rec.get("KROONDIAMETER_ACTUEEL")))
    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["NLARN"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "cultivar": pa.array(cultivar, type=pa.string()),
        "plant_date": pa.array(plant_date, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
        "crown_width_m": pa.array(crown_width, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    pages = iter_features(
        LAYER,
        out_fields=OUT_FIELDS,
        return_geometry=True,
        out_sr=4326,
        extra_params={"geometryPrecision": "7"},
    )
    table = stream_to_table(pages, transform, keep=keep, label="Arnhem Bomenkaart")
    if dropped:
        print(
            "Arnhem: dropped " + ", ".join(f"{n} ({why})" for why, n in dropped.items()),
            file=sys.stderr,
        )
    dbh_class.check()
    crown_class.check()
    table = validate_coordinates(table, city="Arnhem", city_code="NLARN")
    table = enforce_tree_schema(table, city="Arnhem", data_source="ARNHEM_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
