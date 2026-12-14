#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Watertown MA public trees, from the city's 2022 inventory on MapGeo.

Watertown publishes no tree dataset on an open-data portal.  PlanIT Geo
inventoried the public trees in 2022 (streets, parks, public property) under a
state DCR grant, and the city shows the result as the "2022 Tree Inventory"
theme of its MapGeo site (https://watertownma.mapgeo.io).  That theme is a
public CARTO named map; how it is read is `shared.platforms.carto`.  The
city's older OpenTreeMap (opentreemap.org/watertownma) no longer serves data.

The inventory is a snapshot: every site was added and last modified in 2022.
So its probe emits that date (`watertown_update_time.py`); were the city to
edit the layer, the edit would publish with the weekly OSM extract.

Watertown borders Cambridge, Belmont and Boston (Brighton), which inventory
their own side of the shared streets; `validate_coordinates` clips each
inventory to its town's boundary, so a tree two of them record publishes once.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (  # noqa: E402
    enforce_tree_schema,
    is_not_a_tree,
    normalize_species,
    validate_coordinates,
)
from shared.platforms.carto import NamedMap, fetch_points  # noqa: E402

# The "2022 Tree Inventory" theme's layer, `watertownma_2022treeinventory`.
INVENTORY = NamedMap(
    "https://mapstudio.mapgeo.io/user/mapgeoprod",
    "tpl_4341bef6_c15b_11ed_bde7_8ec690ec29cb",
)
# Generously around the city (42.360-42.385N, 71.214-71.144W).
BBOX = (42.33, 42.40, -71.22, -71.12)

# `status` is Alive, Dead, Stump or "Proposed Site - {size}"; a dead tree is
# still a standing tree, as in every other inventory here.
TREE_STATUSES = {"Alive", "Dead"}
# The portal's "nothing here" for a text column.
BLANKS = {"", "NULL"}
# Values the shared species cleanup cannot read: 27 genus-level rows whose
# `scientific` is the common name (code ULS, Ulmus species), and one female
# ginkgo whose sex rides in the binomial after a comma.
SCIENTIFIC_FIXES = {"Elm": "Ulmus", "Gingko biloba, female": "Ginkgo biloba"}


def text(value) -> str | None:
    if value is None:
        return None
    value = str(value).strip()
    return None if value in BLANKS else value


def build_table(rows: list[dict]) -> tuple[pa.Table, dict[str, int]]:
    dropped = {"no species": 0, "not a tree": 0}
    tree_ids: list[str] = []
    species_list: list[str] = []
    latitudes: list[float | None] = []
    longitudes: list[float | None] = []
    dbhs: list[float | None] = []

    for row in rows:
        common = text(row.get("commonname"))
        # Three sites are marked Alive but named "Stump" or "Proposed Planting
        # Site"; the name is the better witness.
        if row.get("status") not in TREE_STATUSES or is_not_a_tree(common):
            dropped["not a tree"] += 1
            continue
        scientific = text(row.get("scientific"))
        species = normalize_species(SCIENTIFIC_FIXES.get(scientific, scientific))
        if species is None:
            dropped["no species"] += 1
            continue
        tree_ids.append(f"wat-{row['primaryid']}")
        species_list.append(species)
        latitudes.append(row["latitude"])
        longitudes.append(row["longitude"])
        dbh = row.get("dbh")
        dbhs.append(float(dbh) if dbh else None)

    table = pa.table(
        {
            "tree_id": pa.array(tree_ids, type=pa.string()),
            "city": pa.array(["USWAT"] * len(tree_ids), type=pa.string()),
            "species": pa.array(species_list, type=pa.string()),
            "latitude": pa.array(latitudes, type=pa.float64()),
            "longitude": pa.array(longitudes, type=pa.float64()),
            "diameter_at_breast_height": pa.array(dbhs, type=pa.float64()),
        }
    )
    return table, dropped


def tree_info() -> pa.Table:
    table, dropped = build_table(fetch_points(INVENTORY, bbox=BBOX))
    for reason, count in dropped.items():
        if count:
            print(f"Watertown ingest: dropped {count} sites with {reason}", file=sys.stderr)
    table = validate_coordinates(table, city="Watertown", city_code="USWAT")
    table = enforce_tree_schema(table, city="Watertown", data_source="WATERTOWN")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
