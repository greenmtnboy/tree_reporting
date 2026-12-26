#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Rostock's tree register (Baumkataster), from the city's open-data download.

Source: `geo.sv.rostock.de/download/opendata/baeume/baeume.csv`, the dataset
"Bäume" on OpenData.HRO (opendata.hro.de, catalogued on GovData as `baume`),
published by the Hanse- und Universitätsstadt Rostock under Creative Commons
Zero (CC0 1.0).  The trees of the city's register: streets, avenues, parks
and green spaces; **70,492 rows** when this was written.  The file is
regenerated every night (its Last-Modified read 05:01 UTC on the day this was
wired) and is ~10 MB; the CSV is WGS84 latitude and longitude to 13 decimal
places, so no projection is needed.

**Keyed on `uuid`**: a UUID per tree, unique and non-null over the whole file
(70,492 distinct).  Published as `rostock-{uuid}`.

**Species is `art_botanisch`**, the Latin name with the cultivar in German
quotation marks (`Tilia cordata „Greenspire“`); the quotes are folded to
ASCII apostrophes so the cultivar comes apart.  `Tilia species` is a tree
known to its genus, which the shared hygiene reads as the genus.  The German
names (`art_deutsch`, `gattung_deutsch`) are not mapped.

**Stands are not trees.**  About 1,270 rows are a stand or a stretch of
woodland recorded as one point (`Windschutz Laub-Mischbestand`,
`Weichholz-Weidenbestand`, `Buchen-Eichen-Mischwald`, ...); every name
containing `bestand` or `mischwald` is dropped, with a count.

**Trunk.**  `stammdurchmesser` is the trunk diameter in centimetres and
`stammumfang` the circumference; they agree (130 cm round is 41.38 cm
across).  The diameter is read, and the circumference only where it is
missing.  **`hoehe` is the height in metres** (`height_m`) and
**`kronendurchmesser` the crown diameter in metres** (`crown_width_m`); a few
values are a decimal slip (a 915 m tree, an 812 m crown), which the shared
guards null.  There is no planting date and no stem count.  `alleebaum` (an
avenue tree) and `baumpatenschaft` (a sponsored tree) are not mapped.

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
    circumference_cm_to_dbh_inches,
    cm_to_inches,
    enforce_tree_schema,
    get_with_retry,
    validate_coordinates,
)

SOURCE_URL = "https://geo.sv.rostock.de/download/opendata/baeume/baeume.csv"
TIMEOUT = 300
ID_PREFIX = "rostock-"

FIELD_ID = "uuid"
FIELD_NAME = "art_botanisch"
FIELD_LAT = "latitude"
FIELD_LON = "longitude"
FIELD_DIAMETER = "stammdurchmesser"
FIELD_CIRCUMFERENCE = "stammumfang"
FIELD_HEIGHT = "hoehe"
FIELD_CROWN = "kronendurchmesser"
REQUIRED_FIELDS = (
    FIELD_ID, FIELD_NAME, FIELD_LAT, FIELD_LON,
    FIELD_DIAMETER, FIELD_CIRCUMFERENCE, FIELD_HEIGHT, FIELD_CROWN,
)
NUMERIC_FIELDS = (FIELD_LAT, FIELD_LON, FIELD_DIAMETER, FIELD_CIRCUMFERENCE, FIELD_HEIGHT, FIELD_CROWN)

MAX_UNREADABLE_SHARE = 0.01

_STAND = re.compile(r"bestand|mischwald", re.IGNORECASE)
_QUOTES = str.maketrans({"„": "'", "“": "'", "”": "'", "‚": "'", "‘": "'", "’": "'", "`": "'"})
# `'Paul's Scarlet'`: an apostrophe inside the cultivar.
_QUOTED = re.compile(r"'((?:[^']|'s\b)*)'")


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def parse_species(value) -> tuple[str | None, str | None]:
    """The Latin name and its quoted cultivar, apart."""
    text = clean(value)
    if text is None:
        return None, None
    text = text.translate(_QUOTES)
    quoted = _QUOTED.search(text)
    if quoted:
        return text[: quoted.start()].strip() or None, clean(quoted.group(1))
    return text, None


def is_stand(value) -> bool:
    text = clean(value)
    return text is not None and bool(_STAND.search(text))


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
                    f"Rostock: {len(bad)} of {total} non-blank {field} values are not "
                    f"numbers (e.g. {bad[:5]}); the column changed meaning"
                )
        if self.unreadable:
            counts = {f: len(v) for f, v in self.unreadable.items()}
            print(f"Rostock OpenData: unreadable numbers nulled: {counts}", file=sys.stderr)


def positive(value: float | None) -> float | None:
    return value if value is not None and value > 0 else None


def parse_dbh(diameter_cm: float | None, circumference_cm: float | None) -> float | None:
    diameter = positive(diameter_cm)
    if diameter is not None:
        return cm_to_inches(diameter)
    circumference = positive(circumference_cm)
    if circumference is not None:
        return circumference_cm_to_dbh_inches(circumference)
    return None


def fetch_text() -> str:
    response = get_with_retry(SOURCE_URL, timeout=TIMEOUT)
    return response.content.decode("utf-8-sig")


def transform(text: str) -> pa.Table:
    reader = csv.DictReader(io.StringIO(text), delimiter=",")
    missing = set(REQUIRED_FIELDS) - set(reader.fieldnames or ())
    if missing:
        raise RuntimeError(f"Rostock ingest: the CSV is missing column(s) {sorted(missing)}")

    numbers = NumberReader()
    columns: dict[str, list] = {
        k: [] for k in ("tree_id", "species", "cultivar", "latitude", "longitude",
                        "diameter_at_breast_height", "height_m", "crown_width_m")
    }
    dropped = {"stand": 0, "no_id": 0, "no_point": 0}
    for row in reader:
        name = row.get(FIELD_NAME)
        if is_stand(name):
            dropped["stand"] += 1
            continue
        key = clean(row.get(FIELD_ID))
        if key is None:
            dropped["no_id"] += 1
            continue
        lat = numbers.read(row, FIELD_LAT)
        lon = numbers.read(row, FIELD_LON)
        if lat is None or lon is None:
            dropped["no_point"] += 1
            continue
        species, cultivar = parse_species(name)
        columns["tree_id"].append(f"{ID_PREFIX}{key.lower()}")
        columns["species"].append(species)
        columns["cultivar"].append(cultivar)
        columns["latitude"].append(lat)
        columns["longitude"].append(lon)
        columns["diameter_at_breast_height"].append(
            parse_dbh(numbers.read(row, FIELD_DIAMETER), numbers.read(row, FIELD_CIRCUMFERENCE))
        )
        columns["height_m"].append(positive(numbers.read(row, FIELD_HEIGHT)))
        columns["crown_width_m"].append(positive(numbers.read(row, FIELD_CROWN)))
    numbers.check()
    print(
        f"Rostock OpenData: dropped {dropped['stand']} stand row(s), {dropped['no_id']} with "
        f"no uuid and {dropped['no_point']} with no position",
        file=sys.stderr,
    )
    n = len(columns["tree_id"])
    return pa.table(
        {
            "tree_id": pa.array(columns["tree_id"], type=pa.string()),
            "city": pa.array(["DEROS"] * n, type=pa.string()),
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
    table = validate_coordinates(table, city="Rostock", city_code="DEROS")
    table = enforce_tree_schema(table, city="Rostock", data_source="ROSTOCK_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
