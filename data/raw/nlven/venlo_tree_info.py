#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Venlo's municipal trees.

Source: `Bomen`, a hosted layer on the ArcGIS Online account of the gemeente
Venlo (item 6090828cf7fe4d23ad85bdec7cc70083): 61,608 rows on 2026-12-13, last
edited 2023-08-07.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

A copy of August 2023. It carries no register number, only a row number, so a
tree is keyed on its position.

`BOOMSOORT` is the species; the 1,370 rows without one take the genus from
`Sortiment`. `STAMDIAMETER` is a trunk class, published as its midpoint.
Dropped: `Vervallen` ("lapsed", 1,718) and `Solitaire heesters` (shrubs,
1,241).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/4rPuCEjxeWc1boGG/arcgis/rest/services/"
    "Bomen/FeatureServer/0",
    timeout=180,
)
FIELDS = (
    "OBJECTID,BOOMSOORT,Sortiment,JAAR_VAN_AANLEG,STAMDIAMETER,BOOM_STATUS,"
    "BEHEERGROEP_VEGETATIEOBJECT"
)
NAME_FIXES = {"Benigra": "Onbekend"}  # no genus; what it abbreviates is not recorded
DIAMETER = ClassReader("STAMDIAMETER")


def read(row: dict, register: Register) -> Tree | None:
    if row["BOOM_STATUS"] == "Vervallen":
        return register.drop("lapsed")
    if row["BEHEERGROEP_VEGETATIEOBJECT"] == "Solitaire heesters":
        return register.drop("shrub")
    species, cultivar = parse_name(row["BOOMSOORT"] or row["Sortiment"], NAME_FIXES)
    return Tree(
        number=None,
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["JAAR_VAN_AANLEG"]),
        dbh_cm=DIAMETER(row["STAMDIAMETER"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Venlo", city_code="NLVEN", data_source="VENLO_OPENDATA", prefix="venlo",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER,),
        placed_ids=True,
    )
