#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Olst-Wijhe's municipal trees.

Source: `bomenbestand_ow_mor`, a hosted layer on the ArcGIS Online account of
the gemeente Olst-Wijhe (item e0fe08418e8f418c83ca8ad92985fa1d): 22,270 rows
on 2026-12-13, last edited 2026-12-11.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

The view residents pick a tree from when they report a problem: the existing
trees the council owns, and nothing about them but the species. It carries
only a row number, so a tree is keyed on its position.

Cultivars are written without quotes (`Quercus robur Fastigiata`);
`parse_name` reads a capitalised word after the species as one.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, parse_name, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/BrFaTyf9OZsDHRgf/arcgis/rest/services/"
    "bomenbestand_ow_mor_rd/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,Boomsoort"


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["Boomsoort"])
    return Tree(
        number=None,
        species=species,
        cultivar=cultivar,
    )


if __name__ == "__main__":
    publish(
        read,
        city="Olst-Wijhe", city_code="NLOBK", data_source="OLST_WIJHE_OPENDATA", prefix="olst-wijhe",
        layer=LAYER, fields=FIELDS,
        placed_ids=True,
    )
