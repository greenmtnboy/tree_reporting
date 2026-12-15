#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///

import sys
import io
import requests
import pyarrow as pa
import pyarrow.csv as pv
from pathlib import Path
from trilogy.io import run
sys.path.insert(0, str(Path(__file__).parent.parent))

DATASET_ID = "buis-pvji"  # Individual Landmark Sites (LPC)
DATASET_URL = (
    f"https://data.cityofnewyork.us/api/views/{DATASET_ID}/rows.csv?accessType=DOWNLOAD"
)


def download_csv() -> io.BytesIO:
    r = requests.get(DATASET_URL, stream=True)
    r.raise_for_status()

    buf = io.BytesIO()
    for chunk in r.iter_content(chunk_size=1024 * 1024):
        if chunk:
            buf.write(chunk)
    buf.seek(0)
    return buf


def cast_columns(table: pa.Table) -> pa.Table:
    # Normalize column names to lowercase for consistent mapping
    table = table.rename_columns([c.lower() for c in table.schema.names])

    # Normalize ID → "landmark_id" with "nyc-" prefix
    # Prefer lpc_lpnumb (LP number like "LP-00011"), fall back to objectid
    id_col = next(
        (c for c in table.schema.names if c in ("lpc_lpnumb", "lp_number", "lm_id", "objectid")),
        None,
    )
    if id_col is not None:
        ids = table[id_col].to_pylist()
        prefixed = pa.array(
            [f"nyc-{v}" if v is not None else None for v in ids],
            type=pa.string(),
        )
        idx = table.schema.get_field_index(id_col)
        table = table.set_column(idx, id_col, prefixed)
        table = table.rename_columns(
            [("landmark_id" if c == id_col else c) for c in table.schema.names]
        )

    # Normalize name → "name" (buis-pvji uses "lpc_name")
    name_col = next(
        (c for c in table.schema.names if c in ("lpc_name", "scen_lm_na", "lm_name", "name")),
        None,
    )
    if name_col is not None and name_col != "name":
        table = table.rename_columns(
            [("name" if c == name_col else c) for c in table.schema.names]
        )

    return table


def load_arrow_table(csv_bytes: io.BytesIO) -> pa.Table:
    table = pv.read_csv(
        csv_bytes,
        convert_options=pv.ConvertOptions(strings_can_be_null=True),
    )
    return cast_columns(table)


def add_city_column(table: pa.Table) -> pa.Table:
    return table.append_column(
        "city", pa.array(["USNYC"] * table.num_rows, type=pa.string())
    )


def landmarks() -> pa.Table:
    csv_bytes = download_csv()
    table = load_arrow_table(csv_bytes)
    table = add_city_column(table)
    return table


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
