#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Hollands Kroon's municipal trees.

Source: `WFS_Bomen_Obsurv`, a hosted layer on the ArcGIS Online account of the
gemeente Hollands Kroon (item f14777ea60ba4943883671e0e625a8a1): 48,313 rows
on 2026-12-13, last edited 2026-12-09.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

A copy of the council's Obsurv register, reloaded every few days.
`BEHEEROBJECTOMSCHRIJVING` is the key (`GB049.bm0349`), distinct on every row.

`AANLEGJAAR` is 1 where the year is unknown, on 28,357 rows. `DIAMETER` is the
trunk in centimetres, typed in round numbers. `Boom, inboet` (476) is a place
waiting for its replacement tree, with no size, and is dropped.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, measured_cm, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/qDfhFiGjvd1XSwW3/arcgis/rest/services/"
    "WFS_Bomen_Obsurv/FeatureServer/92",
    timeout=180,
)
FIELDS = "OBJECTID,BEHEEROBJECTOMSCHRIJVING,BEHEERGROEP,BOOMSORTIMENT,AANLEGJAAR,DIAMETER"


def read(row: dict, register: Register) -> Tree | None:
    if row["BEHEERGROEP"] == "Boom, inboet":
        return register.drop("a gap to be replanted")
    if row["BOOMSORTIMENT"] == "Stobbe":
        return register.drop("stump")
    species, cultivar = parse_name(row["BOOMSORTIMENT"])
    return Tree(
        number=row["BEHEEROBJECTOMSCHRIJVING"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["AANLEGJAAR"]),
        dbh_cm=measured_cm(row["DIAMETER"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Hollands Kroon", city_code="NLHKN", data_source="HOLLANDS_KROON_OPENDATA", prefix="hollands-kroon",
        layer=LAYER, fields=FIELDS,
    )
