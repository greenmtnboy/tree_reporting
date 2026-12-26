#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Bucaramanga's urban trees: the municipal census on datos.gov.co (`puap-u3gu`).

71,505 trees counted between November 2022 and March 2023, CC BY-SA 4.0.

**Keyed on `n_arbol`**, the census number.  About a hundred numbers appear
twice, each a row repeated whole: those fall back to the position, where one
of the two is kept.

`nom_cient` is the binomial.  **`dap_1` to `dap_4` are the stems'
circumferences in centimetres**, whatever the name says, and `dap_total` is
the *sum* of their diameters (85 and 80 give 52.52, 165 over pi).  The
combined diameter is published instead (docs/MULTI_STEM.md), with
`n_dap_tota` as the stem count.  `alt_total` is the height and `d_copa_ecu`
the crown width in metres.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.diameters import combined_diameter, stem_count  # noqa: E402
from shared.ingest import (  # noqa: E402
    circumference_cm_to_dbh_inches,
    drop_stacked_coordinates,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.socrata import SocrataDataset, iter_rows  # noqa: E402
from shared.tree_rows import number_or_position_ids, positive, tree_table  # noqa: E402

DATASET = SocrataDataset("www.datos.gov.co", "puap-u3gu")
SELECT = "n_arbol,nom_cient,lat,long,dap_1,dap_2,dap_3,dap_4,n_dap_tota,alt_total,d_copa_ecu"


def transform(records: list[dict]) -> pa.Table:
    rows = []
    for record in records:
        stems = [cm for i in range(1, 5) if (cm := positive(record.get(f"dap_{i}"), below=1600))]
        circumference = combined_diameter(stems)
        rows.append(
            {
                "tree_id": (record.get("n_arbol") or "").strip(),
                "species": record.get("nom_cient"),
                "latitude": float(record["lat"]),
                "longitude": float(record["long"]),
                "diameter_at_breast_height": (
                    circumference_cm_to_dbh_inches(circumference) if circumference else None
                ),
                "stem_count": stem_count(record.get("n_dap_tota")),
                "height_m": positive(record.get("alt_total"), below=60),
                "crown_width_m": positive(record.get("d_copa_ecu"), below=40),
            }
        )
    return tree_table("COBGA", rows)


def tree_info() -> pa.Table:
    table = stream_to_table(iter_rows(DATASET, select=SELECT), transform, label="Bucaramanga")
    points = list(zip(table["latitude"].to_pylist(), table["longitude"].to_pylist()))
    ids = number_or_position_ids("bucaramanga", table["tree_id"].to_pylist(), points)
    table = table.set_column(0, "tree_id", pa.array(ids, type=pa.string()))
    table = drop_stacked_coordinates(table, label="Bucaramanga", identical=("species",))
    table = validate_coordinates(table, city="Bucaramanga", city_code="COBGA")
    return enforce_tree_schema(table, city="Bucaramanga", data_source="BUCARAMANGA_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
