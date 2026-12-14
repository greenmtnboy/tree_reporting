#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Roosendaal's municipal trees.

Source: `Iasset_boom_weergave_RD`, a hosted layer on the ArcGIS Online account
of the gemeente Roosendaal (item 3ed197b3051f4ec9b3331b131f50898b): 52,778
rows on 2026-12-13, last edited 2026-12-13.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

A view of the council's iAsset register, refreshed daily. `iAsset_id` is the
key, distinct on every row.

`jaar_van_aanleg` is filled on one tree in six. The layer has a height class
and no trunk diameter.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/JxE7X5eyCPYNhczD/arcgis/rest/services/"
    "Iasset_boom_weergave_test/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,iAsset_id,soortnaam,jaar_van_aanleg"


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["soortnaam"])
    return Tree(
        number=row["iAsset_id"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["jaar_van_aanleg"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Roosendaal", city_code="NLROO", data_source="ROOSENDAAL_OPENDATA", prefix="roosendaal",
        layer=LAYER, fields=FIELDS,
    )
