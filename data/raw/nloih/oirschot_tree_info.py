#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Oirschot's municipal trees.

Source: `Boom Oirschot (weergavelaag)`, a hosted layer on the ArcGIS Online
account of SSC De Kempen (item 7192a02053c44e7d8573f6c2137bc78f): 35,423 rows
on 2026-12-13, last edited 2026-12-13.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

Published by SSC De Kempen, the service centre Oirschot shares with its
neighbours, as a view of the council's register. `objectnummer` is the key,
distinct on every row.

`jaarvanaanleg` is filled on 4% of the trees. The layer has a height class and
no trunk diameter.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/sH7tVgvSjZQuJOhU/arcgis/rest/services/"
    "Boom_Oirschot_(weergavelaag)/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,objectnummer,soortnaam,jaarvanaanleg"


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["soortnaam"])
    return Tree(
        number=row["objectnummer"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["jaarvanaanleg"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Oirschot", city_code="NLOIH", data_source="OIRSCHOT_OPENDATA", prefix="oirschot",
        layer=LAYER, fields=FIELDS,
    )
