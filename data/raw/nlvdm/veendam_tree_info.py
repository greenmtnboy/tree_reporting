#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Veendam's municipal trees.

Source: `Bomen_WFL1`, a hosted layer on the ArcGIS Online account of the
gemeente Veendam (item c966e8332ef74605a2aa6b809fcd07c4): 20,846 rows on
2026-12-13, last edited 2023-05-17.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

A copy of May 2023. `boomid` is the key; four numbers used twice are keyed on
position.

**The names are Dutch only** (`Zomereik`), read through
`shared/species/dutch.py`. The layer has a height class and no trunk diameter.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, planting_date, publish
from shared.platforms.arcgis import FeatureLayer
from shared.species.dutch import species_from_dutch_name

LAYER = FeatureLayer(
    "https://services8.arcgis.com/bCIIH0JbQWm7OfiC/arcgis/rest/services/"
    "Bomen_WFL1/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,boomid,boomsoort,plantjaar"


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = species_from_dutch_name(row["boomsoort"])
    return Tree(
        number=str(row["boomid"] or "").strip() or None,
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["plantjaar"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Veendam", city_code="NLVDM", data_source="VEENDAM_OPENDATA", prefix="veendam",
        layer=LAYER, fields=FIELDS,
        placed_ids=True,
    )
