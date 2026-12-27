#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Xanten's tree register (Baumkataster), from the KRZN tree WFS.

Source: `gis:xant_baum` on the Kommunales Rechenzentrum Niederrhein's WFS
(`shared/krzn_trees.py`), catalogued on Open.NRW / GovData as "Xanten Baum"
and "Xanten Baumbestand", published by the Stadt Xanten under Datenlizenz
Deutschland – Zero – Version 2.0.  The town's trees on streets and public
ground: **7,668 rows** when this was written.

**Keyed on position** (`coordinate_tree_id`): the feature id is the server's
row number, and `BAUMNUMMER` is a number within a street (`STRASSE`).  One
row has no geometry; rows stacked on one point are dropped unless they agree
(`drop_stacked_coordinates`).  `GEFAELLT` = 1 (5) is a felled tree and is
dropped.

**Species is `BOTANISCHER_NAME`**, the Latin name with the cultivar in
double quotes (`Acer platanoides "Globosum"`), `spec.`/`sp.` for a tree
known to its genus and an older name in parentheses (`Tilia europaea
(=T.vulgaris)`); see `krzn_trees.parse_species`.  `AA Laubbaum unbekannt`
and `AB Nadelbaum unbekannt` (an unidentified broadleaf or conifer, 15)
publish as `Unknown`.  `BAUMART` is the German name and is not mapped.

**The layer is the richest of the KRZN towns'.**  `STAMMDURCHMESSER` is the
trunk diameter in centimetres (`UMFANG`, the girth, is π times it and is not
mapped), `BAUMHOEHE` the height in metres (`height_m`), `KRONENDURCHMESSER`
the crown diameter in metres (`crown_width_m`) and `PFLANZJAHR` the planting
year, published as January 1 of the year; a 0 or blank is unrecorded.
`ALTERSPHASE` (Jugend-, Reife-, Alterungsphase) is not mapped.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    cm_to_inches,
    coordinate_tree_id,
    drop_stacked_coordinates,
    enforce_tree_schema,
    parse_plant_date_year,
    validate_coordinates,
)
from shared.krzn_trees import is_stand, parse_species, point, positive, town_features

TYPE_NAME = "gis:xant_baum"
ID_PREFIX = "xanten"
REQUIRED_FIELDS = (
    "BOTANISCHER_NAME", "STAMMDURCHMESSER", "BAUMHOEHE", "KRONENDURCHMESSER", "PFLANZJAHR", "GEFAELLT",
)


def transform(features: list[dict]) -> pa.Table:
    props0 = features[0].get("properties") or {}
    missing = set(REQUIRED_FIELDS) - set(props0)
    if missing:
        raise RuntimeError(f"Xanten ingest: the layer is missing field(s) {sorted(missing)}")

    columns: dict[str, list] = {
        k: [] for k in ("tree_id", "species", "cultivar", "plant_date", "latitude", "longitude",
                        "diameter_at_breast_height", "height_m", "crown_width_m")
    }
    dropped = {"felled": 0, "stand": 0, "no_point": 0}
    for feature in features:
        props = feature.get("properties") or {}
        if props.get("GEFAELLT") == 1:
            dropped["felled"] += 1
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
        diameter = positive(props.get("STAMMDURCHMESSER"))
        columns["tree_id"].append(coordinate_tree_id(ID_PREFIX, lon, lat))
        columns["species"].append(species)
        columns["cultivar"].append(cultivar)
        columns["plant_date"].append(parse_plant_date_year(props.get("PFLANZJAHR")))
        columns["latitude"].append(lat)
        columns["longitude"].append(lon)
        columns["diameter_at_breast_height"].append(cm_to_inches(diameter) if diameter else None)
        columns["height_m"].append(positive(props.get("BAUMHOEHE")))
        columns["crown_width_m"].append(positive(props.get("KRONENDURCHMESSER")))
    print(
        f"Xanten OpenData: dropped {dropped['felled']} felled tree(s), {dropped['stand']} "
        f"stand row(s) and {dropped['no_point']} with no point",
        file=sys.stderr,
    )
    n = len(columns["tree_id"])
    return pa.table(
        {
            "tree_id": pa.array(columns["tree_id"], type=pa.string()),
            "city": pa.array(["DEXAN"] * n, type=pa.string()),
            "species": pa.array(columns["species"], type=pa.string()),
            "cultivar": pa.array(columns["cultivar"], type=pa.string()),
            "plant_date": pa.array(columns["plant_date"], type=pa.date32()),
            "latitude": pa.array(columns["latitude"], type=pa.float64()),
            "longitude": pa.array(columns["longitude"], type=pa.float64()),
            "diameter_at_breast_height": pa.array(columns["diameter_at_breast_height"], type=pa.float64()),
            "height_m": pa.array(columns["height_m"], type=pa.float64()),
            "crown_width_m": pa.array(columns["crown_width_m"], type=pa.float64()),
        }
    )


def tree_info() -> pa.Table:
    table = transform(town_features(TYPE_NAME))
    table = drop_stacked_coordinates(
        table, label="Xanten OpenData", identical=("species", "diameter_at_breast_height")
    )
    table = validate_coordinates(table, city="Xanten", city_code="DEXAN")
    table = enforce_tree_schema(table, city="Xanten", data_source="XANTEN_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
