#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Buren's municipal trees.

Source: `GV_BOOM_Update_iOS`, a hosted layer on the ArcGIS Online account of
Avri (item 22bcc17561a1454b8c4980140a3c57d9): 22,308 rows on 2026-12-13, last
edited 2026-04-08.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

Avri is the joint public body that runs green space for the councils of
Rivierenland. This is its copy of April 2026. `ID` is the key, distinct on
every row.

`STAMDIAMETERKLASSE` mixes two systems' classes, `0,3 tot 0,5 m.` and `31-50
cm`; `TrunkReader` reads each in its own unit. Trunk and crown publish as
class midpoints.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import (
    ClassReader,
    Register,
    Tree,
    TrunkReader,
    parse_name,
    planting_date,
    publish,
)
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/exjvL212wbSflvaa/arcgis/rest/services/"
    "GV_BOOM_Update_iOS/FeatureServer/88",
    timeout=180,
)
FIELDS = (
    "OBJECTID,ID,SOORTNAAM,JAARVANAANLEG,STAMDIAMETERKLASSE,"
    "KROONDIAMETERKLASSEACTUEEL,STATUS,MUTATIEBOOMPUNT"
)
DIAMETER = TrunkReader("STAMDIAMETERKLASSE")
CROWN = ClassReader("KROONDIAMETERKLASSEACTUEEL")


def read(row: dict, register: Register) -> Tree | None:
    if row["STATUS"] == "Vervallen" or row["MUTATIEBOOMPUNT"] in ("Boom niet aanwezig", "Stobbe"):
        return register.drop("gone or a stump")
    species, cultivar = parse_name(row["SOORTNAAM"])
    return Tree(
        number=row["ID"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["JAARVANAANLEG"]),
        dbh_cm=DIAMETER(row["STAMDIAMETERKLASSE"]),
        crown_m=CROWN(row["KROONDIAMETERKLASSEACTUEEL"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Buren", city_code="NLBUR", data_source="BUREN_OPENDATA", prefix="buren",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER, CROWN,),
    )
