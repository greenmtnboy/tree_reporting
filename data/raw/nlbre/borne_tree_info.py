#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Borne's municipal trees.

Source: `Alle_bomen_Borne`, a hosted layer on the ArcGIS Online account of
Twente Milieu (item 857a0fef286a40b98fb19e0cd580b59d): 10,505 rows on
2026-12-13, last edited 2021-03-28.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

Twente Milieu is the company the councils of Twente own to run their green
space. `UID` is the key, distinct on every row.

The species is all the layer says of a tree: no size and no planting year.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, parse_name, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/VF1e0uEUlLqfrvS7/arcgis/rest/services/"
    "Alle_bomen_Borne/FeatureServer/0",
    timeout=180,
)
FIELDS = "FID,UID,Boomsoort"


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["Boomsoort"])
    return Tree(
        number=row["UID"],
        species=species,
        cultivar=cultivar,
    )


if __name__ == "__main__":
    publish(
        read,
        city="Borne", city_code="NLBRE", data_source="BORNE_OPENDATA", prefix="borne",
        layer=LAYER, fields=FIELDS, order_by="FID",
    )
