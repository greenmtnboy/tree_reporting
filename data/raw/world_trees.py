#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
#
# [tool.trilogy]
# contract = 2
# ///
"""The listed trees that stand in no city, for world_trees.preql.

    file `./world_trees.py#rows`;      the trees
    file `./world_trees.py#updated`;   when the register or the enrichment table last published

One inside a city is that city's, placed by its world tile
(shared/tile_build.py add_notables), so it is left out here.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent))
from shared import individual_trees  # noqa: E402
from shared.city_derived import DATA_VERSION, TREES_BASE_URL  # noqa: E402
from shared.ingest import CITY_TERRITORY, freshness_table, staging_modified_at  # noqa: E402
from shared.registers import object_name, staged_features  # noqa: E402
from shared.tile_build import claimant, last_modified  # noqa: E402

SCHEMA = pa.schema([
    ("tree_id", pa.string()),
    ("city", pa.string()),
    ("data_source", pa.string()),
    ("species", pa.string()),
    ("tree_name", pa.string()),
    ("significance", pa.string()),
    ("significance_source", pa.string()),
    ("latitude", pa.float64()),
    ("longitude", pa.float64()),
    # What the list does not give: null here, read by the map as unmeasured.
    ("plant_date", pa.date32()),
    ("diameter_at_breast_height", pa.float64()),
    ("predicted_crown_width_m", pa.float64()),
])


def rows() -> pa.Table:
    # No trees, rather than a failed job, before the register's first run; a
    # copy that vanished later is refused by the model's own `@kept`.
    if staging_modified_at(object_name(individual_trees.REGISTER)).timestamp() <= 0:
        return SCHEMA.empty_table()
    listed = [individual_trees.placed(t) for t in staged_features(individual_trees.REGISTER, individual_trees.LAYER)]
    outside = [t for t in listed if claimant(t["latitude"], t["longitude"], list(CITY_TERRITORY)) is None]
    print(f"{len(outside)} of {len(listed)} listed trees stand in no city", file=sys.stderr)
    return pa.Table.from_pylist(
        [
            {
                **{name: t.get(name) for name in SCHEMA.names},
                "city": individual_trees.NO_CITY,
                "data_source": individual_trees.DATA_SOURCE,
                "species": t["species"] or "Unknown",
                "tree_name": t["name"],
                "significance": t["description"],
                "significance_source": t["article"] if t["description"] else None,
            }
            for t in outside
        ],
        schema=SCHEMA,
    )


def updated() -> pa.Table:
    def newest():
        enriched = last_modified(f"{TREES_BASE_URL}/tree_enrichment_v{DATA_VERSION}.parquet")
        return max(t for t in (staging_modified_at(object_name(individual_trees.REGISTER)), enriched) if t)

    return freshness_table(None, newest, label="trees outside every city")


SOURCES = {"rows": rows, "updated": updated}


if __name__ == "__main__":
    raise SystemExit(run(SOURCES))
