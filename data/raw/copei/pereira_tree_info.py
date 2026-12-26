#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Pereira's urban trees: the municipal register on datos.gov.co (`re2w-tnph`).

45,308 trees, CC BY-SA 4.0.

**Keyed on `n_del_individuo_en_el`**, the tree's number in the register: unique
and non-null, 1 to 45,327 with gaps, and in no order of position or date.

The species is a Spanish common name (`pereira_species.py`); the register
records no binomial, size or planting date.  The position is one text cell,
`4.81,-75.69`; two rows read `0,0` and are dropped.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from pereira_species import species_from_pereira_name  # noqa: E402
from shared.ingest import (  # noqa: E402
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.socrata import SocrataDataset, iter_rows  # noqa: E402
from shared.tree_rows import tree_table  # noqa: E402

DATASET = SocrataDataset("www.datos.gov.co", "re2w-tnph")
SELECT = "n_del_individuo_en_el,nombre_comun_del_arbol,coordenadas_del_arbol"


def position(value: str | None) -> tuple[float | None, float | None]:
    lat, _, lon = (value or "").partition(",")
    try:
        return float(lat), float(lon)
    except ValueError:
        return None, None


def transform(records: list[dict]) -> pa.Table:
    rows = []
    for record in records:
        lat, lon = position(record.get("coordenadas_del_arbol"))
        rows.append(
            {
                "tree_id": f"pereira-{record['n_del_individuo_en_el']}",
                "species": species_from_pereira_name(record.get("nombre_comun_del_arbol")),
                "latitude": lat or None,
                "longitude": lon or None,
            }
        )
    return tree_table("COPEI", rows)


def tree_info() -> pa.Table:
    table = stream_to_table(iter_rows(DATASET, select=SELECT), transform, label="Pereira")
    table = validate_coordinates(table, city="Pereira", city_code="COPEI")
    return enforce_tree_schema(table, city="Pereira", data_source="PEREIRA_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
