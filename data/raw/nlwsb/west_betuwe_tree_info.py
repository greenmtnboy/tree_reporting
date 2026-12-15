#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""West Betuwe's municipal trees.

Source: `Alle bomen West Betuwe 2023`, a hosted layer on the ArcGIS Online
account of Avri (item 42b038999809478a9ea92184906d2b2f): 39,524 rows on
2026-12-13, last edited 2023-03-10.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

Avri is the joint public body that runs green space for the councils of
Rivierenland. `id` only counts the rows, so a tree is keyed on its position.

`Stamdiameterklasse` is a trunk class, published as its midpoint. Dropped:
`Boom niet aanwezig` (889), `Stobbe` (177) and the trees noted as felled
(`gekapt 2022`).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services3.arcgis.com/rtMkrEGPaJ2WD453/arcgis/rest/services/"
    "Alle_bomen_West_Betuwe_2023/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,Boomsoort,Plantjaar,Stamdiameterklasse,Controle_boompunt,Opmerkingen"
DIAMETER = ClassReader("Stamdiameterklasse")


def read(row: dict, register: Register) -> Tree | None:
    if row["Controle_boompunt"] in ("Boom niet aanwezig", "Stobbe"):
        return register.drop("gone or a stump")
    if (row["Opmerkingen"] or "").lower().startswith("gekapt"):
        return register.drop("felled")
    species, cultivar = parse_name(row["Boomsoort"])
    return Tree(
        number=None,
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["Plantjaar"]),
        dbh_cm=DIAMETER(row["Stamdiameterklasse"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="West Betuwe", city_code="NLWSB", data_source="WEST_BETUWE_OPENDATA", prefix="west-betuwe",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER,),
        placed_ids=True,
    )
