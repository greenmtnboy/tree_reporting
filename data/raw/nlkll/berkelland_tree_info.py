#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Berkelland's municipal trees.

Source: `5_1 Weergavelaag_geinventariseerde_bomen Provincie`, a hosted layer
on the ArcGIS Online account of the gemeente Berkelland (item
6c95c7e1931947918dea977c50f8eb81): 95,182 rows on 2026-12-13, last edited
2022-08-22.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

The council's tree inventory as it stood in June 2021, most of it along
country roads.

`ID` is the key. The few rows without one, or sharing one, are keyed on
position.

**The names are Dutch only** (`Inlandse Eik`), read through
`shared/species/dutch.py`. `Diverse opslag` ("assorted saplings"), `Bos`
(wood) and `Singel` (belt) are stands rather than trees, some 1,950 rows, and
are dropped. `DIAMETER` is a trunk class, published as its midpoint.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, publish
from shared.platforms.arcgis import FeatureLayer
from shared.species.dutch import species_from_dutch_name

LAYER = FeatureLayer(
    "https://services3.arcgis.com/YWfvfqXLi3cI4xqg/arcgis/rest/services/"
    "5_1_Weergavelaag_geinventariseerde_bomen_Provincie/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,ID,BOOMSOORT,DIAMETER"
NOT_A_TREE = frozenset({"Diverse opslag", "Overige opslag", "Bos", "Singel"})
DIAMETER = ClassReader("DIAMETER")


def read(row: dict, register: Register) -> Tree | None:
    if row["BOOMSOORT"] in NOT_A_TREE:
        return register.drop("a stand, not a tree")
    species, cultivar = species_from_dutch_name(row["BOOMSOORT"])
    return Tree(
        number=str(row["ID"] or "").strip() or None,
        species=species,
        cultivar=cultivar,
        dbh_cm=DIAMETER((row["DIAMETER"] or "").replace("/", "-")),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Berkelland", city_code="NLKLL", data_source="BERKELLAND_OPENDATA", prefix="berkelland",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER,),
        placed_ids=True,
    )
