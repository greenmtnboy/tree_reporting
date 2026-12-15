#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Haaksbergen's municipal trees.

Source: `Alle_bomen_Haaksbergen`, a hosted layer on the ArcGIS Online account
of Twente Milieu (item 51a27a21eb5b49fd98b532743efa3d08): 19,531 rows on
2026-12-13, last edited 2021-03-28.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

Twente Milieu is the company the councils of Twente own to run their green
space. `OBJECT_GUID` is the key, distinct on every row.

The trunk class is in centimetres, published as its midpoint. The layer has no
planting year.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/VF1e0uEUlLqfrvS7/arcgis/rest/services/"
    "Alle_bomen_Haaksbergen/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,OBJECT_GUID,Boomsoort_Latijns,Stamdiameterklasse__cm_,Standplaats"
DIAMETER = ClassReader("Stamdiameterklasse__cm_")


def read(row: dict, register: Register) -> Tree | None:
    if "Niet aanwezig" in (row["Standplaats"], row["Boomsoort_Latijns"]):
        return register.drop("not present")
    species, cultivar = parse_name(row["Boomsoort_Latijns"])
    return Tree(
        number=row["OBJECT_GUID"],
        species=species,
        cultivar=cultivar,
        dbh_cm=DIAMETER(row["Stamdiameterklasse__cm_"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Haaksbergen", city_code="NLHKH", data_source="HAAKSBERGEN_OPENDATA", prefix="haaksbergen",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER,),
    )
