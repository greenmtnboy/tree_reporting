#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Emmen's protected municipal trees: `bor_groen_bomen_beschermd`.

Source: the gemeente's hosted layer of that name (ArcGIS Online item
abf0448f2d924e708611d144a1f2a7f3), an overnight export from its asset system
(Geovisia).  Its terms allow free use with the source named: "Het is
toegestaan deze kaartlagen vrij te gebruiken ... Bij het overnemen van (delen
van) de kaart, moet de bron worden vermeld."  57,964 rows on 2026-12-13.

**It is the protected trees, not every tree**: those on the municipal tree
list, in the tree structure, or monumental (`beschermingsstatus`).  Emmen
publishes no layer of the rest.

**`boom_id` is the key** (`emmen-48574`), non-null and distinct, with gaps in
its run as an asset number has; `OBJECTID` is reassigned by the export.

**Species is `soortnaam`** (265 values), with some genus-only entries and a few
abbreviations mapped in `NAME_FIXES`.  `jaarvanaanleg` is the planting year.
**`stamdiameterklasse` is a trunk-diameter class in metres**, filled on 8% of
rows and published as its midpoint.  `boomhoogteklasseactueel` is a height
band and is not published.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services3.arcgis.com/YaBq8GMTp0Kh437n/arcgis/rest/services/"
    "bor_groen_bomen_beschermd/FeatureServer/0",
    timeout=180,
)
DIAMETER = ClassReader("stamdiameterklasse", scale=100)
NAME_FIXES = {
    "betulua": "Betula",
    "betula pen": "Betula pendula",
    "acer camp": "Acer campestre",
    "Ulmus Plantein": "Ulmus 'Plantijn'",
    "Tillia x Euchlora": "Tilia x euchlora",
}


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["soortnaam"], NAME_FIXES)
    return Tree(
        number=row["boom_id"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["jaarvanaanleg"]),
        dbh_cm=DIAMETER(row["stamdiameterklasse"]),
    )


if __name__ == "__main__":
    publish(
        read, city="Emmen", city_code="NLEMM", data_source="EMMEN_OPENDATA", prefix="emmen",
        layer=LAYER, classes=(DIAMETER,),
        fields="OBJECTID,boom_id,soortnaam,jaarvanaanleg,stamdiameterklasse",
    )
