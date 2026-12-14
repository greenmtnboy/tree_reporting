#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Reimerswaal's municipal trees.

Source: `BOOM_IMBOR25`, a hosted layer on the ArcGIS Online account of the
gemeente Reimerswaal (item 32baf857c08b47b1bf00e7083db48985): 10,134 rows on
2026-12-13, last edited 2025-05-27.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

`BOR_OBJECTNUMMER` is the key (`00203/02.bm68`), distinct on every row.

**`BOR_AANLEGJAAR` is a year stored as a date**: the year was read as a count
of days from 30 December 1899, so 1980 is published as 2 June 1905. `year_of`
counts the days back; 0 is none. The layer has no trunk diameter.
"""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services6.arcgis.com/bWVC1birh5J243aM/arcgis/rest/services/"
    "BOOM_IMBOR25/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,BOR_OBJECTNUMMER,BOR_SOORTNAAM,BOR_AANLEGJAAR"
MS_PER_DAY = 86_400_000
SPREADSHEET_EPOCH_MS = -25_569 * MS_PER_DAY  # 1899-12-30


def year_of(stamp: int | None) -> date | None:
    """The planting year behind a year that was read as a day number."""
    return None if stamp is None else planting_date((stamp - SPREADSHEET_EPOCH_MS) / MS_PER_DAY)


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["BOR_SOORTNAAM"])
    return Tree(
        number=row["BOR_OBJECTNUMMER"],
        species=species,
        cultivar=cultivar,
        planted=year_of(row["BOR_AANLEGJAAR"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Reimerswaal", city_code="NLREW", data_source="REIMERSWAAL_OPENDATA", prefix="reimerswaal",
        layer=LAYER, fields=FIELDS,
    )
