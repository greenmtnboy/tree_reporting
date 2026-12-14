#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Maasdriel's municipal trees.

Source: `Bomen_niet_zijnde_leibomen`, a hosted layer on the ArcGIS Online
account of the gemeente Maasdriel (item 80e2023f9aff48e496c7bc3c16b7f48e):
6,767 rows on 2026-12-13, last edited 2026-01-15.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

Every tree but the espaliers (`niet zijnde leibomen`), which the layer leaves
out. `Boom_Id` is the key, distinct on every row.

`Diameterklasse` is a trunk class, published as its midpoint. 108 rows an
inspection found empty, or a stump, are dropped.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/90H9fu0LD1DfXS7z/arcgis/rest/services/"
    "Bomen_niet_zijnde_leibomen/FeatureServer/1",
    timeout=180,
)
FIELDS = "OBJECTID,Boom_Id,Boompunt_aanwezig,Boomsoort,Plantjaar,Diameterklasse"
DIAMETER = ClassReader("Diameterklasse")


def read(row: dict, register: Register) -> Tree | None:
    if row["Boompunt_aanwezig"] in ("Boom niet aanwezig", "Alleen stobbe aanwezig"):
        return register.drop("gone or a stump")
    species, cultivar = parse_name(row["Boomsoort"])
    return Tree(
        number=row["Boom_Id"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["Plantjaar"]),
        dbh_cm=DIAMETER(row["Diameterklasse"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Maasdriel", city_code="NLMDR", data_source="MAASDRIEL_OPENDATA", prefix="maasdriel",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER,),
    )
