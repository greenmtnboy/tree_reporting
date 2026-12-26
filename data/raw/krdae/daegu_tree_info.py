#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Daegu's street trees, from the national open-data portal (data.go.kr 15109655).

"대구광역시 가로수 현황", published by the city's forest and green-space
division with no restriction on use: 107,144 trees over its eight districts.
The page was revised in September 2026; the survey itself is of December 2022.

**A tenth of the records are broken over two lines.**  9,526 rows end after
the road's end point, padded with empty cells, and the rest of the record
starts the next line with a quote.  `read_records` puts them back together,
and refuses a file in which more than 1% of the records stay unreadable.
The planted position is a free-text cell whose own commas shift what follows,
so the coordinates are found as the first two adjacent numbers inside Korea
rather than by column.

**Keyed on `관리번호`**, the city's tree number.  Species is the Korean name
(`shared.species.korean`).  `흉고직경` is the trunk diameter in metres (0.03
to 1.01).  `식재일` is the planting date.
"""

import csv
import re
import sys
from datetime import date
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (  # noqa: E402
    cm_to_inches,
    enforce_tree_schema,
    validate_coordinates,
)
from shared.platforms import data_go_kr  # noqa: E402
from shared.species.korean import cultivar_from_korean_name, species_from_korean_name  # noqa: E402
from shared.tree_rows import positive, tree_table  # noqa: E402

DATASET = data_go_kr.FileDataset("15109655")
MAX_UNREADABLE = 0.01

_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def read_records(text: str) -> tuple[list[str], list[list[str]]]:
    """The header and every record, split ones rejoined."""
    lines = text.splitlines()
    header = next(csv.reader(lines[:1]))
    records: list[list[str]] = []
    for line in lines[1:]:
        if line.startswith('"'):
            # The second half: `",<planted position>,...",,,,`
            rest = next(csv.reader([line.strip('",')]))
            records[-1] = _without_padding(records[-1]) + rest
        elif line.strip(",\" "):
            records.append(next(csv.reader([line])))
    return header, records


def _without_padding(cells: list[str]) -> list[str]:
    end = len(cells)
    while end and not cells[end - 1].strip():
        end -= 1
    return cells[:end]


def position(cells: list[str]) -> tuple[float, float] | None:
    """The first adjacent (latitude, longitude) pair in Korea."""
    for a, b in zip(cells, cells[1:]):
        try:
            lat, lon = float(a), float(b)
        except ValueError:
            continue
        if 33 < lat < 39 and 124 < lon < 132:
            return lat, lon
    return None


def parse_date(value: str) -> date | None:
    match = _DATE.match(value.strip())
    try:
        return date(*map(int, match.groups())) if match else None
    except ValueError:
        return None


def tree_info() -> pa.Table:
    header, records = read_records(data_go_kr.decode(data_go_kr.download(DATASET)))
    at = {name: i for i, name in enumerate(header)}
    number, name, planted, girth = (at[c] for c in ("관리번호", "수종", "식재일", "흉고직경"))
    rows, unreadable = [], 0
    for cells in records:
        point = position(cells)
        if point is None or not cells[number].strip():
            unreadable += 1
            continue
        metres = positive(cells[girth])
        rows.append(
            {
                "tree_id": f"daegu-{cells[number].strip()}",
                "species": species_from_korean_name(cells[name]),
                "cultivar": cultivar_from_korean_name(cells[name]),
                "plant_date": parse_date(cells[planted]),
                "latitude": point[0],
                "longitude": point[1],
                "diameter_at_breast_height": cm_to_inches(metres * 100) if metres else None,
            }
        )
    print(f"Daegu: {len(records)} record(s), {unreadable} unreadable", file=sys.stderr)
    if unreadable > MAX_UNREADABLE * len(records):
        raise RuntimeError(f"Daegu: {unreadable} of {len(records)} records are unreadable; the file changed shape")
    table = tree_table("KRDAE", rows)
    table = validate_coordinates(table, city="Daegu", city_code="KRDAE")
    return enforce_tree_schema(table, city="Daegu", data_source="DAEGU_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
