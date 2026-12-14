#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///

import sys
import io
import requests
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pv
from pathlib import Path
from trilogy.io import run
sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    enforce_tree_schema,
    normalize_species,
    validate_coordinates,
)

DATASET_URL = (
    "https://data.boston.gov/dataset/e4c76e72-dcf1-40a0-b426-97c52214a9fe"
    "/resource/995cd80f-2489-41bf-b16b-113dba4f2797/download/bprd_trees.csv"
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
    # id: prefix with "bos-" for global uniqueness across cities
    id_col = next((c for c in table.schema.names if c.lower() == "id"), None)
    if id_col is not None:
        ids = table[id_col].to_pylist()
        prefixed = pa.array(
            [f"bos-{v}" if v is not None else None for v in ids],
            type=pa.string(),
        )
        table = table.set_column(table.schema.get_field_index(id_col), id_col, prefixed)

    # date_plant: try ISO-8601 date format (YYYY-MM-DD), null on failure
    date_col = next((c for c in table.schema.names if c.lower() == "date_plant"), None)
    if date_col is not None:
        idx = table.schema.get_field_index(date_col)
        raw = table[date_col].to_pylist()
        parsed = []
        for v in raw:
            if v is None or not isinstance(v, str) or len(v) < 10:
                parsed.append(None)
            else:
                try:
                    from datetime import date
                    parsed.append(date.fromisoformat(v[:10]))
                except ValueError:
                    parsed.append(None)
        table = table.set_column(idx, date_col, pa.array(parsed, type=pa.date32()))

    # dbh arrives as text; parse to the canonical float64 (see enforce_tree_schema).
    # Keep the fractional part — `_raw_dbh` is declared float in boston_tree_info.preql.
    dbh_col = next((c for c in table.schema.names if c.lower() == "dbh"), None)
    if dbh_col is not None:
        idx = table.schema.get_field_index(dbh_col)
        table = table.set_column(idx, dbh_col, pc.cast(table[dbh_col], pa.float64()))

    # Normalize spp_bot (scientific name) casing
    spp_bot_col = next((c for c in table.schema.names if c.lower() == "spp_bot"), None)
    if spp_bot_col is not None:
        idx = table.schema.get_field_index(spp_bot_col)
        table = table.set_column(
            idx, spp_bot_col,
            pa.array([normalize_species(v) for v in table[spp_bot_col].to_pylist()], type=pa.string()),
        )

    # Normalize all column names to lowercase
    table = table.rename_columns([c.lower() for c in table.schema.names])

    for old_name, new_name in (("y_latitude", "latitude"), ("x_longitude", "longitude")):
        if old_name in table.schema.names:
            table = table.set_column(
                table.schema.get_field_index(old_name),
                new_name,
                table[old_name],
            )

    return table


def load_arrow_table(csv_bytes: io.BytesIO) -> pa.Table:
    table = pv.read_csv(
        csv_bytes,
        convert_options=pv.ConvertOptions(
            strings_can_be_null=True,
            column_types={
                "id": pa.string(),
                "spp_com": pa.string(),
                "date_plant": pa.string(),
                "dbh": pa.string(),
            },
        ),
    )
    return cast_columns(table)


def add_city_column(table: pa.Table) -> pa.Table:
    return table.append_column(
        "city", pa.array(["USBOS"] * table.num_rows, type=pa.string())
    )


def drop_unidentified(table: pa.Table) -> pa.Table:
    """Drop rows the city has not assigned an id to.

    43 of ~55k rows in Boston's export have an empty `id`. They were already
    being lost -- `tree_id` is the datasource grain, Trilogy joins it with a
    plain `=`, and `NULL = NULL` is never true, so those rows vanished from the
    Parquet with nothing reporting it. Dropping them here is the same outcome
    with a count in the log.

    Not synthesised from position instead: an id we invent is one the city
    cannot confirm, and it would churn the moment Boston assigns a real one.
    """
    id_col = next((c for c in table.schema.names if c.lower() == "id"), None)
    if id_col is None:
        return table
    keep = pc.and_(
        pc.is_valid(table[id_col]), pc.not_equal(table[id_col], "")
    )
    kept = table.filter(pc.fill_null(keep, False))
    dropped = table.num_rows - kept.num_rows
    if dropped:
        print(
            f"Boston ingest: dropped {dropped} row(s) the city has not assigned "
            f"an id to; they cannot be keyed and were already being lost in the "
            f"grain join",
            file=sys.stderr,
        )
    return kept


def load_published() -> pa.Table:
    """The inventory exactly as this partition publishes it.

    treeboston_big_old_trees.py links the Big Old Trees registry to these
    rows, so it must see the same ids after the same filters.
    """
    table = load_arrow_table(download_csv())
    table = add_city_column(table)
    table = drop_unidentified(table)
    table = validate_coordinates(table, city="Boston", city_code="USBOS")
    return enforce_tree_schema(
        table,
        city="Boston",
        data_source="CITY_OF_BOSTON",
        columns={
            "tree_id": "id",
            "species": "spp_bot",
            "plant_date": "date_plant",
            "diameter_at_breast_height": "dbh",
        },
    )


if __name__ == "__main__":
    raise SystemExit(run(load_published))
