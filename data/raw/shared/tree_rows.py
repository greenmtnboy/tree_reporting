"""Plain dicts to the Arrow table a city's ingest emits.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.

A municipal ingest reads each source record into a dict of the canonical
columns it knows and leaves the rest out; `tree_table` types them, so an
absent column is a typed null and never an `INT32` one (an untyped null
`plant_date` breaks `year()` in the published parquet).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable

import pyarrow as pa

from shared.ingest import coordinate_tree_id

TREE_COLUMNS: dict[str, pa.DataType] = {
    "tree_id": pa.string(),
    "city": pa.string(),
    "species": pa.string(),
    "cultivar": pa.string(),
    "plant_date": pa.date32(),
    "latitude": pa.float64(),
    "longitude": pa.float64(),
    "diameter_at_breast_height": pa.float64(),
    "crown_width_m": pa.float64(),
    "height_m": pa.float64(),
    "stem_count": pa.int32(),
}


def tree_table(city_code: str, rows: Iterable[dict]) -> pa.Table:
    """*rows* as a table of `TREE_COLUMNS`; an unknown key is an error."""
    rows = list(rows)
    unknown = {key for row in rows for key in row} - TREE_COLUMNS.keys()
    if unknown:
        raise ValueError(f"{city_code}: not a tree column: {sorted(unknown)}")
    return pa.table(
        {
            name: pa.array(
                [city_code] * len(rows) if name == "city" else [row.get(name) for row in rows],
                type=dtype,
            )
            for name, dtype in TREE_COLUMNS.items()
        }
    )


def positive(value, *, below: float = math.inf) -> float | None:
    """A recorded size: None for blank, unreadable, zero, negative, or >= *below*.

    Reads a decimal comma (`3,5`), which the South American registers mix with
    the point.
    """
    if value is None:
        return None
    try:
        number = float(str(value).strip().replace(",", "."))
    except ValueError:
        return None
    return number if 0 < number < below else None


def number_or_position_ids(
    prefix: str, numbers: list[str | None], points: list[tuple[float, float]]
) -> list[str]:
    """`{prefix}-{number}` where the source's number names one row, else the position.

    A register that repeats or omits its own tree number on a few rows keeps
    the number everywhere it is an id.  *points* are (latitude, longitude).
    The caller still runs `drop_stacked_coordinates`, since two of the rows
    left on their position can share one.
    """
    seen = Counter(n for n in numbers if n)
    return [
        f"{prefix}-{number}" if number and seen[number] == 1 else coordinate_tree_id(prefix, lon, lat)
        for number, (lat, lon) in zip(numbers, points, strict=True)
    ]
