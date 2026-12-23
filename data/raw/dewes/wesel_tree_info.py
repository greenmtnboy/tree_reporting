#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Wesel's tree register (Baumkataster des ASG Wesel), from the city's geoportal.

Source: `geoportal.wesel.de/opendata/Baumkataster/Baumkataster.csv`, catalogued
on opendata.ruhr as "Baumkataster des ASG Wesel" (dataset `05170048_0099`)
under Datenlizenz Deutschland – Zero – Version 2.0.  The ASG (Abwasser-,
Straßen- und Grünflächenbetrieb) keeps it for the trees on the city's own
ground; "regularly updated", and the file is rewritten every night.  **15,389
rows** when this was written: a semicolon CSV, UTF-8 with a byte-order mark.

**No stable id: keyed on the position.**  `ID` is 1..15,389 with no gaps, a
row number the export assigns, so the id is the rounded coordinate
(`coordinate_tree_id`, `wesel-{lon}_{lat}`).  The coordinates are
`RECHTSWERT`/`HOCHWERT`, ETRS89 / UTM 32N in whole metres, converted here
(`shared/utm.py`).  49 rows share 24 positions; where they agree on species
and trunk one is kept, the rest are dropped with a count
(`drop_stacked_coordinates`).

**Species is `GA_LANG`, the Latin name then the German one after a comma**
(`Quercus robur, Stieleiche`; `Prunus serrulata 'Kanzan', Zierkirsche
Kanzan`).  The Latin part is the text before the comma, or, with no comma,
up to the closing quote of a cultivar (`Fraxinus angustifolie 'Raywood'
Schmalblättrige Purpur Esche`).  The register's own habits handled here: a
parenthetical is a pruning form (`Platanus acerifolia (Dachform)`, roof-
trained) and is dropped; `spec.` is a tree known to its genus, whatever
follows it (`Salix spec. Kopfweide`, a pollarded willow); a capitalised word
after the genus is an unquoted cultivar (`Malus Kaiser Wilhelm`).  The
cultivar is passed as its own column, since an apostrophe inside one
(`'Westhof's Glorie'`) would close the shared parser's quote.  `GATTUNGART`
is the register's species code and `GATTUNG` the genus; neither is needed.

`Verschiedene` ("various"), `Obstgehölze divers` ("fruit trees, various"),
`unbekannt` and an empty name publish as `Unknown`.  Two values are not one
tree and are dropped with a count: `Waldartiger Bestand` (370 rows), a
point standing for a stand of woodland, and `LEER` ("empty"), a site with
no tree.

**`ST_DURCHM` is the trunk diameter in centimetres** (blank on 1,047 rows),
**`BAUMHOEHE` the height in metres** (published as `height_m`; whole metres,
often in steps of five) and **`KR_DURCHM` the crown diameter in metres**
(`crown_width_m`).  The register has no planting date, no stem count and no
status column.

A numeric column that stops parsing on more than 1% of its non-blank values
refuses the build.
"""

import csv
import io
import re
import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    cm_to_inches,
    coordinate_tree_id,
    drop_stacked_coordinates,
    enforce_tree_schema,
    get_with_retry,
    validate_coordinates,
)
from shared.utm import utm32_to_wgs84_checked

SOURCE_URL = "https://geoportal.wesel.de/opendata/Baumkataster/Baumkataster.csv"
TIMEOUT = 300
ID_PREFIX = "wesel"

FIELD_NAME = "GA_LANG"
FIELD_DIAMETER = "ST_DURCHM"
FIELD_HEIGHT = "BAUMHOEHE"
FIELD_CROWN = "KR_DURCHM"
FIELD_EASTING = "RECHTSWERT"
FIELD_NORTHING = "HOCHWERT"
REQUIRED_FIELDS = (FIELD_NAME, FIELD_DIAMETER, FIELD_HEIGHT, FIELD_CROWN, FIELD_EASTING, FIELD_NORTHING)

# A UTM 32N point anywhere near Wesel, tens of kilometres wider than the town.
EASTING_RANGE = (280_000.0, 390_000.0)
NORTHING_RANGE = (5_670_000.0, 5_780_000.0)

MAX_UNREADABLE_SHARE = 0.01

# Points that are not one tree.
NOT_A_TREE = frozenset({"waldartiger bestand", "leer"})
# Names of no taxon.
UNNAMED = frozenset({"verschiedene", "obstgehölze divers", "unbekannt"})

_QUOTES = "'‘’"
_PARENTHETICAL = re.compile(r"\s*\([^)]*\)")
_SPEC = re.compile(r"^([A-Z][a-z]+) spec\..*$")
# `'Westhof's Glorie'`: an apostrophe inside the cultivar.
_QUOTED = re.compile(r"'((?:[^']|'s\b)*)'")


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def parse_species(value) -> tuple[str | None, str | None]:
    """The Latin name and the cultivar, apart; (None, None) for no taxon."""
    text = clean(value)
    if text is None:
        return None, None
    for q in "‘’":
        text = text.replace(q, "'")
    cultivar = None
    quoted = _QUOTED.search(text)
    if quoted:
        cultivar = clean(quoted.group(1))
        text = text[: quoted.start()].strip()
    else:
        text = text.split(",", 1)[0].strip()
    text = _PARENTHETICAL.sub("", text).strip()
    if text.lower() in UNNAMED or not text:
        return None, None
    spec = _SPEC.match(text)
    if spec:
        return spec.group(1), cultivar
    words = text.split()
    # `Malus Kaiser Wilhelm`: an unquoted cultivar of the genus.
    if cultivar is None and len(words) > 1 and words[1][:1].isupper():
        return words[0], " ".join(words[1:])
    return text, cultivar


class NumberReader:
    """Reads the CSV's numbers and counts the ones it could not."""

    def __init__(self) -> None:
        self.seen: dict[str, int] = {}
        self.unreadable: dict[str, list[str]] = {}

    def read(self, row: dict, field: str) -> float | None:
        text = (row.get(field) or "").strip()
        if not text:
            return None
        self.seen[field] = self.seen.get(field, 0) + 1
        try:
            return float(text.replace(",", "."))
        except ValueError:
            self.unreadable.setdefault(field, []).append(text)
            return None

    def check(self) -> None:
        for field, bad in self.unreadable.items():
            total = self.seen.get(field, 0)
            if total and len(bad) / total > MAX_UNREADABLE_SHARE:
                raise RuntimeError(
                    f"Wesel: {len(bad)} of {total} non-blank {field} values are not "
                    f"numbers (e.g. {bad[:5]}); the column changed meaning"
                )
        if self.unreadable:
            counts = {f: len(v) for f, v in self.unreadable.items()}
            print(f"Wesel OpenData: unreadable numbers nulled: {counts}", file=sys.stderr)


def positive(value: float | None) -> float | None:
    return value if value is not None and value > 0 else None


def fetch_text() -> str:
    response = get_with_retry(SOURCE_URL, timeout=TIMEOUT)
    return response.content.decode("utf-8-sig")


def transform(text: str) -> pa.Table:
    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    missing = set(REQUIRED_FIELDS) - set(reader.fieldnames or ())
    if missing:
        raise RuntimeError(f"Wesel ingest: the CSV is missing column(s) {sorted(missing)}")

    numbers = NumberReader()
    columns: dict[str, list] = {
        k: [] for k in ("tree_id", "species", "cultivar", "latitude", "longitude",
                        "diameter_at_breast_height", "height_m", "crown_width_m")
    }
    dropped = {"not_a_tree": 0, "no_point": 0}
    for row in reader:
        name = clean(row.get(FIELD_NAME))
        if name is not None and name.lower() in NOT_A_TREE:
            dropped["not_a_tree"] += 1
            continue
        easting = numbers.read(row, FIELD_EASTING)
        northing = numbers.read(row, FIELD_NORTHING)
        if easting is None or northing is None:
            dropped["no_point"] += 1
            continue
        lat, lon = utm32_to_wgs84_checked(
            easting, northing,
            easting_range=EASTING_RANGE, northing_range=NORTHING_RANGE, label="Wesel",
        )
        species, cultivar = parse_species(name)
        diameter = positive(numbers.read(row, FIELD_DIAMETER))
        columns["tree_id"].append(coordinate_tree_id(ID_PREFIX, lon, lat))
        columns["species"].append(species)
        columns["cultivar"].append(cultivar)
        columns["latitude"].append(lat)
        columns["longitude"].append(lon)
        columns["diameter_at_breast_height"].append(cm_to_inches(diameter) if diameter else None)
        columns["height_m"].append(positive(numbers.read(row, FIELD_HEIGHT)))
        columns["crown_width_m"].append(positive(numbers.read(row, FIELD_CROWN)))
    numbers.check()
    print(
        f"Wesel OpenData: dropped {dropped['not_a_tree']} woodland-stand or empty-site "
        f"row(s) and {dropped['no_point']} with no position",
        file=sys.stderr,
    )
    n = len(columns["tree_id"])
    return pa.table(
        {
            "tree_id": pa.array(columns["tree_id"], type=pa.string()),
            "city": pa.array(["DEWES"] * n, type=pa.string()),
            "species": pa.array(columns["species"], type=pa.string()),
            "cultivar": pa.array(columns["cultivar"], type=pa.string()),
            "plant_date": pa.nulls(n, type=pa.date32()),
            "latitude": pa.array(columns["latitude"], type=pa.float64()),
            "longitude": pa.array(columns["longitude"], type=pa.float64()),
            "diameter_at_breast_height": pa.array(columns["diameter_at_breast_height"], type=pa.float64()),
            "height_m": pa.array(columns["height_m"], type=pa.float64()),
            "crown_width_m": pa.array(columns["crown_width_m"], type=pa.float64()),
        }
    )


def tree_info() -> pa.Table:
    table = transform(fetch_text())
    table = drop_stacked_coordinates(
        table, label="Wesel OpenData", identical=("species", "diameter_at_breast_height")
    )
    table = validate_coordinates(table, city="Wesel", city_code="DEWES")
    table = enforce_tree_schema(table, city="Wesel", data_source="WESEL_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
