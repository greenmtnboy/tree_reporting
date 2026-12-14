#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Wageningen's municipal trees.

Source: `Bomen`, a layer on the gemeente Wageningen's own ArcGIS server:
24,696 rows on 2026-12-13.

**No licence is stated** with the layer. The trees are displayed with
attribution only and are not licensed for reuse; the catalogue label says so.

`link` is the key, the register's number, distinct on every row.

`Stamdiameter` is a trunk class, published as its midpoint. `BOOMHOOGTE` marks
two kinds of row that are no tree: `Geveld` (felled, 43) and `Inboet` (a place
waiting for its replacement, 385).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://geoportaal.wageningen.nl/arcgis/rest/services/"
    "Thema/Bomen/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,link,SOORT_WET,Jaar,Stamdiameter,BOOMHOOGTE"
DIAMETER = ClassReader("Stamdiameter")


def read(row: dict, register: Register) -> Tree | None:
    if row["BOOMHOOGTE"] in ("Geveld", "Inboet"):
        return register.drop("felled, or a gap to be replanted")
    species, cultivar = parse_name(row["SOORT_WET"])
    return Tree(
        number=row["link"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["Jaar"]),
        dbh_cm=DIAMETER(row["Stamdiameter"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Wageningen", city_code="NLWGW", data_source="WAGENINGEN_OPENDATA", prefix="wageningen",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER,),
    )
