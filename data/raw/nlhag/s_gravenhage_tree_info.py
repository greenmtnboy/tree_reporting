#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""The Hague's municipal trees.

Source: `Bomen_nov25`, a hosted layer on the ArcGIS Online account of the
gemeente Den Haag (item 6119015c3a954389b4cdbee66e3fc63f): 164,961 rows on
2026-12-13, last edited 2025-11-18.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

`ID` is the key: the register's own number, distinct on every row.
`Bomen_nov25` is the newer of two exports on the council's account; the other
is `PandenZichtOpBomen`, July 2025.

`LEEFTIJD` is the tree's age, and its peaks (25, 35, 45) fall on the round
planting years a register uses (2000, 1990, 1980), so the year is 2025 less
the age. `STAMDIAMETERKLASSE` is a trunk class, published as its midpoint.

10,767 rows name no species, and 1,484 say `Diversen` ("various"): Unknown.
Some 3.6% of the trees stand outside the municipality, most in Wassenaar, and
the boundary drops them.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planted_at_age, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services7.arcgis.com/b8OtZx5E96LVMxxJ/arcgis/rest/services/"
    "Bomen_nov25/FeatureServer/2",
    timeout=180,
)
FIELDS = "OBJECTID,ID,BOOMSOORT_WETENSCHAPPELIJK,LEEFTIJD,STAMDIAMETERKLASSE"
# The export is from November 2025, and `LEEFTIJD` is the age in that year.
SURVEYED = 2025
DIAMETER = ClassReader("STAMDIAMETERKLASSE")


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["BOOMSOORT_WETENSCHAPPELIJK"])
    return Tree(
        number=row["ID"],
        species=species,
        cultivar=cultivar,
        planted=planted_at_age(row["LEEFTIJD"], SURVEYED),
        dbh_cm=DIAMETER(row["STAMDIAMETERKLASSE"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="The Hague", city_code="NLHAG", data_source="DEN_HAAG_OPENDATA", prefix="den-haag",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER,),
    )
