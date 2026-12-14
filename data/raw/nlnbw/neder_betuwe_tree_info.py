#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Neder-Betuwe's municipal trees.

Source: `Alle bomen Neder_Betuwe 2024`, a hosted layer on the ArcGIS Online
account of Avri (item 745fba11bc7a43ff8342a902fadd561d): 13,890 rows on
2026-12-13, last edited 2024-12-03.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

Avri is the joint public body that runs green space for the councils of
Rivierenland. `object_guid` is the key, distinct on every row.

`Stamdiameter` is a trunk class, published as its midpoint. Rows an inspection
found empty, or a stump, are dropped.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services3.arcgis.com/rtMkrEGPaJ2WD453/arcgis/rest/services/"
    "Alle_bomen_Neder_Betuwe_2024/FeatureServer/8",
    timeout=180,
)
FIELDS = "OBJECTID,object_guid,Boomsoort,Plantjaar,Stamdiameter,Controle_boompunt,Conditie"
DIAMETER = ClassReader("Stamdiameter")


def read(row: dict, register: Register) -> Tree | None:
    if row["Conditie"] == "Niet aanwezig" or row["Controle_boompunt"] == "Stobbe":
        return register.drop("gone or a stump")
    species, cultivar = parse_name(row["Boomsoort"])
    return Tree(
        number=row["object_guid"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["Plantjaar"]),
        dbh_cm=DIAMETER(row["Stamdiameter"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Neder-Betuwe", city_code="NLNBW", data_source="NEDER_BETUWE_OPENDATA", prefix="neder-betuwe",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER,),
    )
