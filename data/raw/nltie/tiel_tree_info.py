#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Tiel's municipal trees.

Source: `Alle bomen`, a hosted layer on the ArcGIS Online account of Avri
(item 96c1d52466de42428871b6b742ba8e1b): 51,949 rows on 2026-12-13, last
edited 2023-10-07.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

Avri is the joint public body that runs green space for the councils of
Rivierenland. This layer of October 2023 holds three of them; Buren and
Neder-Betuwe have newer layers of their own, and this city's rows are those
whose place is one of Tiel's. Kerk-Avezaath is split with Buren, and the
boundary settles it.

The layer carries only a row number, so a tree is keyed on its position, and
no planting year. `Diamete` mixes two systems' classes, `0,3 tot 0,5 m.` and
`30 - 50 cm`; `TrunkReader` reads each in its own unit.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, TrunkReader, parse_name, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services3.arcgis.com/rtMkrEGPaJ2WD453/arcgis/rest/services/"
    "Alle_bomen/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,Boomsoort,Diamete,Woonplaat"
PLACES = (
    "Tiel", "Wadenoijen", "Zennewijnen",
    "Kapel Avezaath", "Kapel-Avezaath", "Kerk Avezaath", "Kerk-Avezaath",
)
DIAMETER = TrunkReader("Diamete")


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["Boomsoort"])
    return Tree(
        number=None,
        species=species,
        cultivar=cultivar,
        dbh_cm=DIAMETER(row["Diamete"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Tiel", city_code="NLTIE", data_source="TIEL_OPENDATA", prefix="tiel",
        layer=LAYER, fields=FIELDS, where=f"Woonplaat IN {PLACES}",
        classes=(DIAMETER,),
        placed_ids=True,
    )
