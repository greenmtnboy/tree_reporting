#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Heemstede's municipal trees.

Source: `Bomen weergave`, a hosted layer on the ArcGIS Online account of the
gemeente Heemstede (item d1b973e3873245c9bf9c233e72df4789): 13,499 rows on
2026-12-13, last edited 2026-12-05.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

A view of the council's register, refreshed daily; Bloemendaal's is laid out
the same way. `OBJECTNUMMER` is the key, distinct on every row.

`STAMDIAMETERKLASSE` and `KROONDIAMETERKLASSEACTUEEL` are trunk and crown
classes in metres, published as their midpoints; the crown is filled on 9% of
the trees. Dropped: stumps and the trees an inspection did not find, and those
with the status `Gesloopt` (removed). The columns with the address of a
resident who adopted a tree are never requested.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/h86hdOT6YJ5idCjT/arcgis/rest/services/"
    "Bomen_weergave/FeatureServer/3",
    timeout=180,
)
FIELDS = (
    "OBJECTID,OBJECTNUMMER,SOORTNAAM,JAARVANAANLEG,STAMDIAMETERKLASSE,"
    "KROONDIAMETERKLASSEACTUEEL,TYPE,MUTATIEBOOMPUNT,STATUS"
)
DIAMETER = ClassReader("STAMDIAMETERKLASSE", scale=100)
CROWN = ClassReader("KROONDIAMETERKLASSEACTUEEL")


def read(row: dict, register: Register) -> Tree | None:
    if row["TYPE"] == "Stobbe" or row["MUTATIEBOOMPUNT"] in ("Boom niet aanwezig", "Alleen stobbe aanwezig"):
        return register.drop("gone or a stump")
    if row["STATUS"] == "Gesloopt":
        return register.drop("removed")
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
        city="Heemstede", city_code="NLHMS", data_source="HEEMSTEDE_OPENDATA", prefix="heemstede",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER, CROWN,),
    )
