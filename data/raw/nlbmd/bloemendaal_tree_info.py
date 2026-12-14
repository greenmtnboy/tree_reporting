#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Bloemendaal's municipal trees.

Source: `Bomen weergave`, a hosted layer on the ArcGIS Online account of the
gemeente Bloemendaal (item 9037572f5fa94457bae388d8a5fbb93a): 13,160 rows on
2026-12-13, last edited 2026-12-12.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

A view of the council's register, refreshed daily; Heemstede's is laid out the
same way. `OBJECTNUMMER` is the key, distinct on every row.

`STAMDIAMETERKLASSE` and `KROONDIAMETERKLASSEACTUEEL` are trunk and crown
classes in metres, published as their midpoints; the crown is filled on 9% of
the trees. Dropped: stumps and the trees an inspection did not find (458).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/u6z9XyrBeHGDJ59a/arcgis/rest/services/"
    "Bomen_weergave/FeatureServer/9",
    timeout=180,
)
FIELDS = (
    "OBJECTID,OBJECTNUMMER,SOORTNAAM,JAARVANAANLEG,STAMDIAMETERKLASSE,"
    "KROONDIAMETERKLASSEACTUEEL,TYPE,MUTATIEBOOMPUNT"
)
DIAMETER = ClassReader("STAMDIAMETERKLASSE", scale=100)
CROWN = ClassReader("KROONDIAMETERKLASSEACTUEEL")


def read(row: dict, register: Register) -> Tree | None:
    if row["TYPE"] == "Stobbe" or row["MUTATIEBOOMPUNT"] in ("Boom niet aanwezig", "Alleen stobbe aanwezig"):
        return register.drop("gone or a stump")
    species, cultivar = parse_name(row["SOORTNAAM"])
    return Tree(
        number=row["OBJECTNUMMER"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["JAARVANAANLEG"]),
        dbh_cm=DIAMETER(row["STAMDIAMETERKLASSE"]),
        crown_m=CROWN(row["KROONDIAMETERKLASSEACTUEEL"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Bloemendaal", city_code="NLBMD", data_source="BLOEMENDAAL_OPENDATA", prefix="bloemendaal",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER, CROWN,),
    )
