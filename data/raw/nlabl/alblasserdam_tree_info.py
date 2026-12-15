#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Alblasserdam's municipal trees.

Source: `Bomen Alblasserdam`, a hosted layer on the ArcGIS Online account of
the gemeente Alblasserdam (item e6747c25620d4500bde6ff86a370a4b8): 8,019 rows
on 2026-12-13, last edited 2026-07-14.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

`ID` is the key, the register's number, distinct on every row.

`Leeftijd` is the tree's age (`56 jaar`) in the year of `geldig_vanaf` ("valid
from", 2026), whose peaks fall on round planting years. `Stamdiameter` and
`Kroondiameter` are trunk and crown classes, published as their midpoints.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planted_at_age, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services3.arcgis.com/CxchKT2ObWNekZfA/arcgis/rest/services/"
    "Bomen_Alblasserdam/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,ID,Boomsoort,Leeftijd,Stamdiameter,Kroondiameter,geldig_vanaf"
DIAMETER = ClassReader("Stamdiameter")
CROWN = ClassReader("Kroondiameter")


def calendar_year(stamp: str | int) -> int:
    """The year of an epoch-millisecond stamp."""
    return datetime.fromtimestamp(int(stamp) / 1000, tz=timezone.utc).year


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["Boomsoort"])
    return Tree(
        number=row["ID"],
        species=species,
        cultivar=cultivar,
        planted=planted_at_age(row["Leeftijd"], calendar_year(row["geldig_vanaf"])),
        dbh_cm=DIAMETER(row["Stamdiameter"]),
        crown_m=CROWN((row["Kroondiameter"] or "").replace("None m", "")),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Alblasserdam", city_code="NLABL", data_source="ALBLASSERDAM_OPENDATA", prefix="alblasserdam",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER, CROWN,),
    )
