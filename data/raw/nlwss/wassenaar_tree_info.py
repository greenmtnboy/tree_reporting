#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Wassenaar's municipal trees.

Source: `Bomen in Wassenaar`, a hosted layer on the ArcGIS Online account of
the gemeente Wassenaar (item 3c01e91d6214404b9a9e2e6506056748): 23,621 rows on
2026-12-13, last edited 2023-10-16.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

The inspection of 2017, loaded in 2023. `BOOMNUMMER` is the key; the one
number two trees share is keyed on position.

`DIAMETER` is a trunk class in centimetres, published as its midpoint.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/iE3y489yRjUqnNJO/arcgis/rest/services/"
    "Bomen_in_Wassenaar/FeatureServer/0",
    timeout=180,
)
FIELDS = "FID,BOOMNUMMER,BOOMSOORT,PLANTJAAR,DIAMETER,NIET_AANWE"
DIAMETER = ClassReader("DIAMETER")


def read(row: dict, register: Register) -> Tree | None:
    if row["NIET_AANWE"] == "Y":
        return register.drop("not present")
    species, cultivar = parse_name(row["BOOMSOORT"])
    return Tree(
        number=str(row["BOOMNUMMER"] or "").strip() or None,
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["PLANTJAAR"]),
        dbh_cm=DIAMETER(row["DIAMETER"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Wassenaar", city_code="NLWSS", data_source="WASSENAAR_OPENDATA", prefix="wassenaar",
        layer=LAYER, fields=FIELDS, order_by="FID",
        classes=(DIAMETER,),
        placed_ids=True,
    )
