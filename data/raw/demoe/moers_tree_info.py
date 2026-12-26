#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Moers's tree register (Baumkataster), from the KRZN tree WFS.

Source: `gis:moer_baum` on the Kommunales Rechenzentrum Niederrhein's WFS
(`shared/krzn_trees.py`), catalogued on Open.NRW / GovData as "Bäume -
Moers", published by ENNI Stadt & Service Niederrhein AöR (Grünanlagen und
Spielplätze), which keeps the town's green spaces, under Datenlizenz
Deutschland – Zero – Version 2.0.  The town's trees in the built-up area
that are inspected for road safety, plus woodland trees beside roads;
private trees are not in it.  **31,939 rows** when this was written.

**Keyed on position** (`coordinate_tree_id`): the feature id is the server's
row number, and `BAUMNUMMER` is a number within a site (`OBJEKT`, a street or
park name that a rename would change).  No two rows share a point.

**Groups are not trees.**  `GRUPPIERUNG` `Baumgruppe` (473) is one point for
a group of trees, most named `verschiedene` (various) or `Bestand` (stand),
and is dropped, as are the two `Einzelbaum` rows with those names.
`unbekannt` (27) publishes as `Unknown`.

**Species is `BOTANISCHER_NAME`**, the Latin name with the cultivar quoted
(`Tilia intermedia 'Pallida'`) or the genus alone (`Tilia`); see
`shared/krzn_trees.parse_species`.  `BAUMART` is the German name and is not
mapped.

**`PFLANZJAHR` is the planting year**, published as January 1 of the year;
0 (26,814 rows) is unrecorded.  The layer records no trunk, height or crown.
`BESONDERES` (13 sponsored trees, 3 natural monuments) is not mapped.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    coordinate_tree_id,
    drop_stacked_coordinates,
    enforce_tree_schema,
    parse_plant_date_year,
    validate_coordinates,
)
from shared.krzn_trees import is_stand, parse_species, point, town_features

TYPE_NAME = "gis:moer_baum"
ID_PREFIX = "moers"
REQUIRED_FIELDS = ("BOTANISCHER_NAME", "GRUPPIERUNG", "PFLANZJAHR")
GROUP = "Baumgruppe"


def transform(features: list[dict]) -> pa.Table:
    props0 = features[0].get("properties") or {}
    missing = set(REQUIRED_FIELDS) - set(props0)
    if missing:
        raise RuntimeError(f"Moers ingest: the layer is missing field(s) {sorted(missing)}")

    columns: dict[str, list] = {
        k: [] for k in ("tree_id", "species", "cultivar", "plant_date", "latitude", "longitude")
    }
    dropped = {"group": 0, "stand": 0, "no_point": 0}
    for feature in features:
        props = feature.get("properties") or {}
        if props.get("GRUPPIERUNG") == GROUP:
            dropped["group"] += 1
            continue
        name = props.get("BOTANISCHER_NAME")
        if is_stand(name):
            dropped["stand"] += 1
            continue
        position = point(feature)
        if position is None:
            dropped["no_point"] += 1
            continue
        lon, lat = position
        species, cultivar = parse_species(name)
        columns["tree_id"].append(coordinate_tree_id(ID_PREFIX, lon, lat))
        columns["species"].append(species)
        columns["cultivar"].append(cultivar)
        columns["plant_date"].append(parse_plant_date_year(props.get("PFLANZJAHR")))
        columns["latitude"].append(lat)
        columns["longitude"].append(lon)
    print(
        f"Moers OpenData: dropped {dropped['group']} tree group(s), {dropped['stand']} "
        f"stand row(s) and {dropped['no_point']} with no point",
        file=sys.stderr,
    )
    n = len(columns["tree_id"])
    return pa.table(
        {
            "tree_id": pa.array(columns["tree_id"], type=pa.string()),
            "city": pa.array(["DEMOE"] * n, type=pa.string()),
            "species": pa.array(columns["species"], type=pa.string()),
            "cultivar": pa.array(columns["cultivar"], type=pa.string()),
            "plant_date": pa.array(columns["plant_date"], type=pa.date32()),
            "latitude": pa.array(columns["latitude"], type=pa.float64()),
            "longitude": pa.array(columns["longitude"], type=pa.float64()),
            "diameter_at_breast_height": pa.nulls(n, type=pa.float64()),
        }
    )


def tree_info() -> pa.Table:
    table = transform(town_features(TYPE_NAME))
    table = drop_stacked_coordinates(table, label="Moers OpenData", identical=("species",))
    table = validate_coordinates(table, city="Moers", city_code="DEMOE")
    table = enforce_tree_schema(table, city="Moers", data_source="MOERS_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
