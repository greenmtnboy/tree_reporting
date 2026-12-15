#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Papendrecht's municipal trees.

Source: `Beschermde bomen`, a hosted layer on the ArcGIS Online account of the
gemeente Papendrecht (item ea11fec8994d44d5b6b2a2fdd1d73462): 15,349 rows on
2026-12-13, last edited 2025-12-12.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

The layer behind the council's protected-tree map, which holds every tree it
keeps and not only the protected ones. `ID` is the key, distinct on every row.

**`Nederlandse_naam` ("Dutch name") holds the scientific name**, and
`Boomsoort` the Dutch ones. The trunk class is in metres, published as its
midpoint. Nineteen stumps are dropped.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services8.arcgis.com/N2ZPbegWW3xBVs83/arcgis/rest/services/"
    "BomenGroeneKaart20171221/FeatureServer/0",
    timeout=180,
)
FIELDS = (
    "OBJECTID,ID,Nederlandse_naam,Plantjaar,F1Stamdiameter_borsthoogte__kla,"
    "F5___Boomvorm"
)
DIAMETER = ClassReader("F1Stamdiameter_borsthoogte__kla", scale=100)


def read(row: dict, register: Register) -> Tree | None:
    if row["F5___Boomvorm"] == "Stobbe":
        return register.drop("stump")
    # The columns are swapped: `Nederlandse_naam` holds the scientific name.
    species, cultivar = parse_name(row["Nederlandse_naam"])
    return Tree(
        number=row["ID"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["Plantjaar"]),
        dbh_cm=DIAMETER(row["F1Stamdiameter_borsthoogte__kla"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Papendrecht", city_code="NLPAP", data_source="PAPENDRECHT_OPENDATA", prefix="papendrecht",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER,),
    )
