#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Krefeld's tree register (Baumkataster), from the KRZN tree WFS.

Source: `gis:skre_baum` on the Kommunales Rechenzentrum Niederrhein's WFS
(`shared/krzn_trees.py`), catalogued on Open.NRW / GovData as "Bäume
Krefeld", published by the Stadt Krefeld under Datenlizenz Deutschland –
Zero – Version 2.0.  The public trees of the city: streets, parks and other
city ground; **81,019 rows** when this was written.

**Keyed on position** (`coordinate_tree_id`): the feature id is the server's
row number, and `BEZIRKNUMMER` with `BAUMNUMMER` (district, tree number) is
not unique (18,909 pairs over 81,019 rows).  12 points carry two rows; they
are dropped unless the two agree (`drop_stacked_coordinates`).

**Not trees.**  `geschlossener Bestand` (a closed stand, 123), `Verschiedene
Baumarten` (mixed species, 31) and `Forst` (woodland, 5) are stands recorded
as one point and are dropped.  `neuer Baum` (1,499: a newly planted tree not
yet identified) and the 11 rows with no name publish as `Unknown`.

**Species is `BOTANISCHER_NAME`**, with the cultivar mostly unquoted
(`Tilia vulgaris Pallida`) and `Tilia  species` for a tree known to its
genus; see `shared/krzn_trees.parse_species`.  `BAUMART` is the German name
and is not mapped.

**Trunk.**  `STAMMDURCHMESSER` is the trunk diameter in centimetres and
**`KRONENDURCHMESSER` the crown diameter in metres** (`crown_width_m`); a 0
is unrecorded (6,356 trunks, 6,711 crowns).  `STAMMHOEHE` is the height of
the clear trunk, up to the crown, not the tree's height, and is not mapped.
There is no planting date and no stem count.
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
    validate_coordinates,
)
from shared.krzn_trees import is_stand, parse_species, point, town_features

TYPE_NAME = "gis:skre_baum"
ID_PREFIX = "krefeld"
REQUIRED_FIELDS = ("BOTANISCHER_NAME", "STAMMDURCHMESSER", "KRONENDURCHMESSER")


def positive(value) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if number > 0 else None


def transform(features: list[dict]) -> pa.Table:
    props0 = features[0].get("properties") or {}
    missing = set(REQUIRED_FIELDS) - set(props0)
    if missing:
        raise RuntimeError(f"Krefeld ingest: the layer is missing field(s) {sorted(missing)}")

    columns: dict[str, list] = {
        k: [] for k in ("tree_id", "species", "cultivar", "latitude", "longitude",
                        "diameter_at_breast_height", "crown_width_m")
    }
    dropped = {"stand": 0, "no_point": 0}
    for feature in features:
        props = feature.get("properties") or {}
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
        columns["latitude"].append(lat)
        columns["longitude"].append(lon)
        columns["diameter_at_breast_height"].append(cm_to_inches(diameter) if diameter else None)
        columns["crown_width_m"].append(positive(props.get("KRONENDURCHMESSER")))
    print(
        f"Krefeld OpenData: dropped {dropped['stand']} stand row(s) and "
        f"{dropped['no_point']} with no point",
        file=sys.stderr,
    )
    n = len(columns["tree_id"])
    return pa.table(
        {
            "tree_id": pa.array(columns["tree_id"], type=pa.string()),
            "city": pa.array(["DEKRE"] * n, type=pa.string()),
            "species": pa.array(columns["species"], type=pa.string()),
            "cultivar": pa.array(columns["cultivar"], type=pa.string()),
            "plant_date": pa.nulls(n, type=pa.date32()),
            "latitude": pa.array(columns["latitude"], type=pa.float64()),
            "longitude": pa.array(columns["longitude"], type=pa.float64()),
            "diameter_at_breast_height": pa.array(columns["diameter_at_breast_height"], type=pa.float64()),
            "crown_width_m": pa.array(columns["crown_width_m"], type=pa.float64()),
        }
    )


def tree_info() -> pa.Table:
    table = transform(town_features(TYPE_NAME))
    table = drop_stacked_coordinates(
        table, label="Krefeld OpenData", identical=("species", "diameter_at_breast_height")
    )
    table = validate_coordinates(table, city="Krefeld", city_code="DEKRE")
    table = enforce_tree_schema(table, city="Krefeld", data_source="KREFELD_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
