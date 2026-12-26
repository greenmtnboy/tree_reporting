#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Uijeongbu's street and park trees, from the national open-data portal.

Two files of the city's data team on data.go.kr, no restriction on use: the
street trees (15095497, 19,919) and the park trees (15095501, 9,201), both of
July 2026.  They share their column names where it matters.

**Keyed on `관리번호`**, unique in each file and prefixed here by the file.
Species is the Korean name (`shared.species.korean`).  `흉고직경` is the trunk
diameter in centimetres, `수고` the height and `수관폭` the crown width in
metres; 0 is unrecorded.

**`식재일` 2009-04-01 is a stamp, not a planting date**: 14,270 of the street
trees carry it, and it is nulled.
"""

import csv
import io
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

DATASETS = {
    "uijeongbu-street": data_go_kr.FileDataset("15095497"),
    "uijeongbu-park": data_go_kr.FileDataset("15095501"),
}
PLACEHOLDER_PLANT_DATE = date(2009, 4, 1)

_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def parse_date(value: str | None) -> date | None:
    match = _DATE.match((value or "").strip())
    try:
        planted = date(*map(int, match.groups())) if match else None
    except ValueError:
        return None
    return None if planted == PLACEHOLDER_PLANT_DATE else planted


def read_rows(prefix: str, text: str) -> list[dict]:
    rows = []
    for record in csv.DictReader(io.StringIO(text, newline="")):
        centimetres = positive(record["흉고직경"])
        rows.append(
            {
                "tree_id": f"{prefix}-{record['관리번호'].strip()}",
                "species": species_from_korean_name(record["수목명"]),
                "cultivar": cultivar_from_korean_name(record["수목명"]),
                "plant_date": parse_date(record["식재일"]),
                "latitude": positive(record["수목위도"]),
                "longitude": positive(record["수목경도"]),
                "diameter_at_breast_height": cm_to_inches(centimetres) if centimetres else None,
                "height_m": positive(record["수고"]),
                "crown_width_m": positive(record["수관폭"]),
            }
        )
    return rows


def tree_info() -> pa.Table:
    rows = [
        row
        for prefix, dataset in DATASETS.items()
        for row in read_rows(prefix, data_go_kr.decode(data_go_kr.download(dataset)))
    ]
    table = tree_table("KRUJB", rows)
    table = validate_coordinates(table, city="Uijeongbu", city_code="KRUJB")
    return enforce_tree_schema(table, city="Uijeongbu", data_source="UIJEONGBU_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
