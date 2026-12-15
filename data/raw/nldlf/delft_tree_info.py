#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Delft's municipal trees: "Bomen in beheer door gemeente Delft".

Source: the hosted FeatureServer of that name on the city's ArcGIS Online
organisation (item d83a50486b384bfe8038c2d762f5e628), catalogued on
data.overheid.nl under CC BY 4.0 (the ArcGIS item itself says CC0; the
stricter of the two is assumed).  36,749 rows on 2026-12-09: the trees the
city manages, `GEMEENTE` Delft and `LIGGING` "binnen de bebouwde kom" on
every row.  `EIGENAAR` is the municipality on 36,489 rows and private, the TU
Delft geothermal project or third parties on the rest; they stand in Delft
and the city records them, so all are kept.

**Ids are `BEHEEROBJECTOMSCHRIJVING`** (`01.13.0005.bm425`: the management
area and the tree's number in it), non-null and distinct over every row
(2026-12-09), published as `delft-{value}`.  `ELEMENTNUMMER` alone repeats
across areas (2,514 distinct values), and `OBJECTID`/`ID` are the hosted
layer's row numbers.  A row without one is dropped with a count;
`enforce_tree_schema` refuses a repeat.

**Species is `BOOMSORTIMENT`**, the scientific name in mixed case with a
quoted cultivar (`Tilia x europaea 'Koningslinde'`; 492 values), the same
register habits as Utrecht's: `cv.` for "some cultivar" (`Ulmus x hollandica
cv.`, `Malus 'CV' (sierappel)`), a Dutch use note in parentheses
(`(consumptieappel)`, the eating apple), quotes stored as U+FFFD (`Ulmus
�New Horizon�`), a capitalised epithet (`Acer Platanoides 'Emerald
Queen'`) and an all-caps trade name (`(PRINCETON UPRI`).  `parse_name` takes
the cultivar from the first to the last quote (so `'Westhof's Glorie'` stays
whole), drops the placeholders, notes and trade names, and lower-cases the
epithet; a few free-text names are mapped in `NAME_FIXES` and a few
misspellings (`Qercus`, `rumbrum`) in `SPELLING`.  `Nader te
bepalen` ("to be determined", 2,259 rows) and `Onbekend` publish as Unknown.

**`AANLEGJAAR` is the planting year**, published as 1 January of it.  `1900`
is a stamped default -- 8,239 rows (22%), against 3 in 1895 and 5 in 1905 --
and `1600` sits only on 17 rows of undetermined species; both are nulled
(`PLACEHOLDER_PLANT_YEARS`).  The other round years (1948, 1987) are real
planting campaigns and kept.

**Diameter**: `DIAMETER` is the trunk diameter in whole centimetres, filled on
only 1,690 rows.  `EXTRA_INFORMATIE_2` is a diameter class in centimetres
(`< 20`, `20-30`, `30 - 50`, `50-100`, `> 100`): on the rows that carry both,
the measured diameter falls inside the class (or on its edge) on 75%, and
one class higher on most of the rest -- the class is the older reading and
the tree has grown since -- so the column is a diameter, if a dated one.  A measured `DIAMETER`
wins; otherwise the class midpoint is published (`< 20` as 10, `> 100` as
110).  A class this ingest cannot read is counted and the run refuses above
1% (`BandReader`); `-`, an empty cell and the note `Herplanten`
("replant") are no measurement.  `HOOGTE` is a height band and is not
published; no crown spread is recorded.

**Dropped**: `BOOMSTATUS` "Monumentaal (niet aanwezig)" (34 rows), a
monumental tree that is no longer there, most carrying `Herplanten`, and
`BOOMSORTIMENT` "Niet aanwezig" ("not present", 1).  Three free-text notes
in the class column (a tree cut back, one removed) are counted as unreadable
classes and the trees kept.
"""

import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features
from shared.ingest import (
    UNKNOWN_SPECIES,
    cm_to_inches,
    enforce_tree_schema,
    parse_plant_date_year,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://services3.arcgis.com/j07voPd56xoB4c87/arcgis/rest/services/"
    "Bomen%20in%20beheer%20door%20gemeente%20Delft/FeatureServer/0",
    timeout=300,
)
OUT_FIELDS = (
    "OBJECTID,BEHEEROBJECTOMSCHRIJVING,BOOMSORTIMENT,AANLEGJAAR,DIAMETER,"
    "EXTRA_INFORMATIE_2,BOOMSTATUS"
)
ID_PREFIX = "delft-"

# Stamped defaults, not planting years.
PLACEHOLDER_PLANT_YEARS = frozenset({1600, 1900})

# `BOOMSTATUS` values for a tree that is not there.
NOT_PRESENT = frozenset({"monumentaal (niet aanwezig)"})

# `BOOMSORTIMENT` values that record no identification.
UNIDENTIFIED = frozenset({"nader te bepalen", "onbekend", "niet bepaald"})
NAME_FIXES = {
    "Okkernoot": "Juglans regia",  # Dutch for walnut
    "Cedrela sinensis (Toona sinensis)": "Toona sinensis",
}
# Misspelt words, one to three rows each, that the schema's misspelling map
# does not fold.
SPELLING = {
    "qercus": "quercus",
    "rumbrum": "rubrum",
    "hernyana": "henryana",
    "catharica": "cathartica",
    "styreciflua": "styraciflua",
}
# `BOOMSORTIMENT` values that say there is no tree at the point.
NO_TREE = frozenset({"niet aanwezig"})
QUOTES = "'‘’`\"�"
PLACEHOLDER_CULTIVARS = frozenset({"cv", "cv."})
# A trailing note in parentheses: `(sierappel)`, `(Euchlora of Koningslinde)`,
# or one cut off at the column's width.
TRAILING_NOTE = re.compile(r"\s*\([^()]*\)?\s*$")
CV_WORD = re.compile(r"(?:^|\s)cv\.?(?=\s|$)", re.IGNORECASE)
RANKS = frozenset({"var.", "subsp.", "f."})

# Diameter classes in `EXTRA_INFORMATIE_2`, centimetres.
RANGE = re.compile(r"^(\d+)\s*-\s*(\d+)$")
BELOW = re.compile(r"^<\s*(\d+)$")
ABOVE = re.compile(r"^>\s*(\d+)$")
NO_CLASS = frozenset({"", "-", "herplanten"})
MAX_CLASS_PARSE_FAILURES = 0.01

dropped: Counter[str] = Counter()


def parse_name(raw: str | None) -> tuple[str, str | None]:
    """`(species text, cultivar)` from one `BOOMSORTIMENT` value.

    The species text still goes through `enforce_tree_schema`'s sanitiser,
    which reduces it to the accepted binomial.
    """
    text = " ".join((raw or "").split())
    text = NAME_FIXES.get(text, text)
    if not text or text.lower() in UNIDENTIFIED:
        return UNKNOWN_SPECIES, None
    starts = [i for i, ch in enumerate(text) if ch in QUOTES]
    cultivar = None
    head = text
    if starts:
        first, last = starts[0], starts[-1]
        head = text[:first]
        inner = text[first + 1 : last] if last > first else text[first + 1 :]
        inner = " ".join(inner.split()).strip(" -")
        if inner.lower() not in PLACEHOLDER_CULTIVARS and any(c.isalpha() for c in inner):
            cultivar = inner
    head = TRAILING_NOTE.sub("", head)
    head = CV_WORD.sub(" ", head)
    # An all-caps word is a trade name; the epithet is lower case whatever
    # the register typed (`Acer Platanoides`, `Quercus Coccinea`).
    words = [w for w in head.split() if not (len(w) > 2 and w.isupper())]
    if not words:
        return UNKNOWN_SPECIES, cultivar
    words = [SPELLING.get(w.lower(), w) for w in words]
    name = [words[0].capitalize()] + [
        w if w in RANKS else w.lower() for w in words[1:]
    ]
    return " ".join(name), cultivar


class ClassReader:
    """Reads `EXTRA_INFORMATIE_2` diameter classes, counting the ones it cannot."""

    def __init__(self) -> None:
        self.read = 0
        self.failures: Counter[str] = Counter()

    def __call__(self, value: str | None) -> float | None:
        self.read += 1
        # `50-100\r\nHerplanten`: the class, then a note on the next line.
        text = (value or "").strip().split("\n")[0].strip()
        if text.lower() in NO_CLASS:
            return None
        if m := RANGE.match(text):
            return (int(m.group(1)) + int(m.group(2))) / 2
        if m := BELOW.match(text):
            return int(m.group(1)) / 2
        if m := ABOVE.match(text):
            return int(m.group(1)) * 1.1
        self.failures[text] += 1
        return None

    def check(self) -> None:
        bad = sum(self.failures.values())
        if not bad:
            return
        share = bad / max(self.read, 1)
        print(
            f"Delft ingest: {bad} unreadable diameter classes ({share:.2%}): "
            f"{self.failures.most_common(10)}",
            file=sys.stderr,
        )
        if share > MAX_CLASS_PARSE_FAILURES:
            raise RuntimeError(
                f"Delft `EXTRA_INFORMATIE_2`: {share:.2%} of rows carry a class "
                "this ingest cannot read; the register has changed the column"
            )


diameter_class = ClassReader()


def diameter_inches(rec: dict) -> float | None:
    band = diameter_class(rec.get("EXTRA_INFORMATIE_2"))
    measured = rec.get("DIAMETER")
    if measured:
        return cm_to_inches(float(measured))
    return cm_to_inches(band) if band is not None else None


def planting(year) -> date | None:
    if year is None or int(year) in PLACEHOLDER_PLANT_YEARS:
        return None
    return parse_plant_date_year(year)


def keep(feature: dict) -> bool:
    rec = feature.get("attributes") or {}
    if not (rec.get("BEHEEROBJECTOMSCHRIJVING") or "").strip():
        dropped["no BEHEEROBJECTOMSCHRIJVING"] += 1
        return False
    if (rec.get("BOOMSTATUS") or "").strip().lower() in NOT_PRESENT:
        dropped["monumental tree no longer present"] += 1
        return False
    if " ".join((rec.get("BOOMSORTIMENT") or "").split()).lower() in NO_TREE:
        dropped["species column says no tree"] += 1
        return False
    return True


def transform(features: list[dict]) -> pa.Table:
    tree_id: list[str] = []
    species: list[str] = []
    cultivar: list[str | None] = []
    plant_date: list[date | None] = []
    latitude: list[float | None] = []
    longitude: list[float | None] = []
    dbh: list[float | None] = []

    for feature in features:
        rec = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        name, selection = parse_name(rec.get("BOOMSORTIMENT"))
        tree_id.append(f"{ID_PREFIX}{rec['BEHEEROBJECTOMSCHRIJVING'].strip()}")
        species.append(name)
        cultivar.append(selection)
        plant_date.append(planting(rec.get("AANLEGJAAR")))
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(diameter_inches(rec))

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["NLDLF"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "cultivar": pa.array(cultivar, type=pa.string()),
        "plant_date": pa.array(plant_date, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    pages = iter_features(
        LAYER, out_fields=OUT_FIELDS, return_geometry=True, out_sr=4326
    )
    table = stream_to_table(pages, transform, keep=keep, label="Delft Bomen")
    diameter_class.check()
    if dropped:
        print(
            "Delft: dropped " + ", ".join(f"{n} ({why})" for why, n in dropped.items()),
            file=sys.stderr,
        )
    table = validate_coordinates(table, city="Delft", city_code="NLDLF")
    table = enforce_tree_schema(table, city="Delft", data_source="DELFT_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
