#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Alphen aan den Rijn's municipal trees.

Source: `Bomen Alphen aan den Rijn`, a hosted layer on the ArcGIS Online
account of the gemeente Alphen aan den Rijn (item
ecb2182dce06439db1fb176ce60f4977): 51,147 rows on 2026-12-13, last edited
2026-08-18.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

An export of August 2026; an older one (`Bomen`, 45,102 rows) has no planting
year on most trees. `ID` is the key, distinct on every row.

`STAMDIAMET` and `KROONDIAME` are trunk and crown classes, published as their
midpoints. Fourteen crown cells hold a trunk class in centimetres and are
skipped. Dropped: `Boom niet aanwezig` ("no tree there", 1,898) and `Stobbe`
(stump, 365).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services6.arcgis.com/J40kr5qRnsaTvT7v/arcgis/rest/services/"
    "Bomen_Alphen_aan_den_Rijn/FeatureServer/0",
    timeout=180,
)
FIELDS = "FID,ID,BOOMSOORT_,PLANTJAAR_,STAMDIAMET,KROONDIAME,CONTROLE_P"
DIAMETER = ClassReader("STAMDIAMET")
CROWN = ClassReader("KROONDIAME")


def read(row: dict, register: Register) -> Tree | None:
    if row["CONTROLE_P"] in ("Boom niet aanwezig", "Stobbe"):
        return register.drop("gone or a stump")
    species, cultivar = parse_name(row["BOOMSOORT_"])
    return Tree(
        number=row["ID"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["PLANTJAAR_"]),
        dbh_cm=DIAMETER(row["STAMDIAMET"]),
        crown_m=CROWN(None if "cm" in (row["KROONDIAME"] or "") else row["KROONDIAME"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Alphen aan den Rijn", city_code="NLAPN", data_source="ALPHEN_AAN_DEN_RIJN_OPENDATA", prefix="alphen-aan-den-rijn",
        layer=LAYER, fields=FIELDS, order_by="FID",
        classes=(DIAMETER, CROWN,),
    )
