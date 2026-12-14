#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Sliedrecht's municipal trees.

Source: `Bomen`, a hosted layer on the ArcGIS Online account of the gemeente
Sliedrecht (item 40189bb38ca34cca9b023886de98a9c9): 8,867 rows on 2026-12-13.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

The register as it stood in May 2013. `BHOBJDC000` is the key (`WW4-0101.50`);
two rows without one are dropped.

**`DIAM__BORS` is not published.** Its name says diameter at breast height,
and its numbers read as circumferences: the median tree planted from 1970 to
1984 would be 110 cm across, where Hollands Kroon's is 40.

Some names ran together where a quote was lost (`Fagus sylvaticaDawyck
Gold""`); `unglue` parts them.
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services.arcgis.com/JTnCi4SxNHMERX5P/arcgis/rest/services/"
    "Bomen/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,BHOBJDC000,SORTIMENT_,AANLEGJAAR"
_GLUED = re.compile(r"(?<=[a-z])(?=[A-Z])")


def unglue(name: str | None) -> str | None:
    """`Fagus sylvaticaDawyck Gold""` as `Fagus sylvatica Dawyck Gold`."""
    if name is None or not name.endswith('""'):
        return name
    return _GLUED.sub(" ", name.rstrip('"'), count=1)


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(unglue(row["SORTIMENT_"]))
    return Tree(
        number=str(row["BHOBJDC000"] or "").strip() or None,
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["AANLEGJAAR"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Sliedrecht", city_code="NLSLD", data_source="SLIEDRECHT_OPENDATA", prefix="sliedrecht",
        layer=LAYER, fields=FIELDS,
    )
