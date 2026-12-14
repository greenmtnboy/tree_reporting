#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Noardeast-Fryslân's municipal trees.

Source: `Bomen`, a hosted layer on the ArcGIS Online account of the gemeente
Noardeast-Fryslân (item 575bad844d554c34b93b76127a404d71): 33,685 rows on
2026-12-13, last edited 2026-12-11.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

The item calls itself public data, refreshed daily. `id` is the key, distinct
on every row.

`diameter_gemiddeld` is a trunk class on half the trees, published as its
midpoint; its lowest class is 0-25 cm, so a young tree reads as 12.5 cm.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/avKzxqkWfkkY2bUW/arcgis/rest/services/"
    "Bomen/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,id,soort,jaar_geplant,diameter_gemiddeld"
DIAMETER = ClassReader("diameter_gemiddeld")


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["soort"])
    return Tree(
        number=row["id"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["jaar_geplant"]),
        dbh_cm=DIAMETER(row["diameter_gemiddeld"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Noardeast-Fryslân", city_code="NLNOA", data_source="NOARDEAST_FRYSLAN_OPENDATA", prefix="noardeast-fryslan",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER,),
    )
