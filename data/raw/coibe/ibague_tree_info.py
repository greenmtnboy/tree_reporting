#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Ibagué's urban trees: the municipal inventory on datos.gov.co (`am4p-tz7w`).

101,285 trees surveyed in three phases to February 2022, CC BY-SA 4.0.

**Every number in the dataset lost its decimal point.**  `x` 8686694239 is the
easting 868669.4239 on Colombia's MAGNA-SIRGAS Bogotá grid (EPSG:3116).  Both
axes have six whole digits over the whole city, so the point goes back after
the sixth, and all 101,285 trees then stand inside the municipality.

The same is not true of the sizes: a `diametro_normal` of 25 is 2.5 or 25 cm,
and nothing on the row says which.  Diameter, height and crown are therefore
**not published**.

**Keyed on `num_arbol`**, the inventory number; the 135 numbers that name two
trees fall back to the position.  `nom_cientifico` is the binomial with an
underscore for the space, or in two names a broken no-break space.
"""

import re
import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (  # noqa: E402
    drop_stacked_coordinates,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.socrata import SocrataDataset, iter_rows  # noqa: E402
from shared.transverse_mercator import MAGNA_BOGOTA  # noqa: E402
from shared.tree_rows import number_or_position_ids, tree_table  # noqa: E402

WHOLE_DIGITS = 6
# An underscore, or the no-break space two names were saved with (`?\ufffd`).
_SEPARATOR = re.compile(r"_|\?\ufffd")

DATASET = SocrataDataset("www.datos.gov.co", "am4p-tz7w")
SELECT = "num_arbol,nom_cientifico,x,y"


def metres(digits: str) -> float:
    """`8686694239` -> 868669.4239."""
    if not digits.isdigit() or len(digits) < WHOLE_DIGITS:
        raise RuntimeError(f"Ibagué: {digits!r} is not a coordinate without its point; the format changed")
    return float(f"{digits[:WHOLE_DIGITS]}.{digits[WHOLE_DIGITS:]}")


def species(value: str | None) -> str | None:
    """`Licania_tomentosa` -> `Licania tomentosa`."""
    return _SEPARATOR.sub(" ", value or "").strip() or None


def transform(records: list[dict]) -> pa.Table:
    rows = []
    for record in records:
        lat, lon = MAGNA_BOGOTA.to_wgs84(metres(record["x"]), metres(record["y"]))
        rows.append(
            {
                "tree_id": (record.get("num_arbol") or "").strip(),
                "species": species(record.get("nom_cientifico")),
                "latitude": lat,
                "longitude": lon,
            }
        )
    return tree_table("COIBE", rows)


def tree_info() -> pa.Table:
    table = stream_to_table(iter_rows(DATASET, select=SELECT), transform, label="Ibagué")
    points = list(zip(table["latitude"].to_pylist(), table["longitude"].to_pylist()))
    ids = number_or_position_ids("ibague", table["tree_id"].to_pylist(), points)
    table = table.set_column(0, "tree_id", pa.array(ids, type=pa.string()))
    table = drop_stacked_coordinates(table, label="Ibagué", identical=("species",))
    table = validate_coordinates(table, city="Ibagué", city_code="COIBE")
    return enforce_tree_schema(table, city="Ibagué", data_source="IBAGUE_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
