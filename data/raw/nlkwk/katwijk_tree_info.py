#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Katwijk's municipal trees.

Source: `Bomen Katwijk 2018`, a hosted layer on the ArcGIS Online account of
the gemeente Katwijk (item a4acd9c2e20c40929a06d93da98a7661): 23,283 rows on
2026-12-13, last edited 2018-12-20.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

The register as it stood in December 2018. `Boomnummer` is the key
(`1.2060.191`), distinct on every row.

`BoomDiamet` is a trunk class in centimetres, published as its midpoint.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services6.arcgis.com/lz7me1NF8ppfx0rl/arcgis/rest/services/"
    "Bomen_Katwijk_2018/FeatureServer/0",
    timeout=180,
)
FIELDS = "FID,Boomnummer,Boomsoort,Plantjaar,BoomDiamet"
DIAMETER = ClassReader("BoomDiamet")


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["Boomsoort"])
    return Tree(
        number=row["Boomnummer"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["Plantjaar"]),
        dbh_cm=DIAMETER(row["BoomDiamet"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Katwijk", city_code="NLKWK", data_source="KATWIJK_OPENDATA", prefix="katwijk",
        layer=LAYER, fields=FIELDS, order_by="FID",
        classes=(DIAMETER,),
    )
