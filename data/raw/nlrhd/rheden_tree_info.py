#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Rheden's municipal trees.

Source: `Bomen Rheden`, a hosted layer on the ArcGIS Online account of the
gemeente Rheden (item 20e8d92abf0848f0990fbe8dd6a84e7e): 17,236 rows on
2026-12-13, last edited 2026-04-23.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

An export of April 2026 from the council's register. `IMGEO_ID` is the key,
the tree's identifier in the national topographic register, distinct on every
row; `GML_ID` repeats.

`STAMDIAMETERKLASSE` is not read: it is filled on 4% of the trees and cut off
at ten characters (`0,3 tot 0,`). The 330 trees in neighbouring Rozendaal fall
outside the boundary.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services3.arcgis.com/zi6uvGhzrY8amIBi/arcgis/rest/services/"
    "Bomen_Rheden_WSL1/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,IMGEO_ID,SOORTNAAM,JAARVANAANLEG"


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["SOORTNAAM"])
    return Tree(
        number=row["IMGEO_ID"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["JAARVANAANLEG"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Rheden", city_code="NLRHD", data_source="RHEDEN_OPENDATA", prefix="rheden",
        layer=LAYER, fields=FIELDS,
    )
