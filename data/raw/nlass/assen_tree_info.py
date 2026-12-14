#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Assen's municipal trees: "Dataset VTA Bomen 2025-26".

Source: the gemeente's hosted layer of that name (ArcGIS Online item
77d8edf07e764fbcac6243b98e1371e8, KCB Bomen for the municipality), its visual
tree inspection of 2025-26: 47,450 rows on 2026-12-13.  The item carries a
liability disclaimer and no licence; the edition it replaces, "Dataset Bomen
Assen", is catalogued on data.overheid.nl under CC BY 4.0.

**That older edition is not read.**  Its 93,891 rows are two surveys appended
to each other: 42,640 of its 51,251 tree numbers appear twice, centimetres
apart.  Its numbers and these are the same numbering (40,585 in common).

**`Boomnummer` is the key** (`assen-A000003`), non-null and distinct on every
row.  `OBJECTID` is the hosted layer's own.

**Species is `Boomsoort`** (342 values); `Weet wel, zie opmerking` ("known,
see the remark", 335 rows) and `niet opgenomen` publish as Unknown.
**`Plantjaar`** is the planting year, a round decade on most old trees (21
rows are 0).  **`DBH`** is in centimetres and is filled only where a tree had
a closer inspection: about 5,800 rows once the zeros are out, and the two
above 3 m are dropped as typing errors.  `HoogteBoom` is a height band and is
not published.

**Dropped**: `statusoms` `Stobbe` (a stump, 109) and `Stam` (a bare trunk,
57).  `Dood` and `Boomlijk` are standing dead trees and stay.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, measured_cm, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services1.arcgis.com/p5QhXC0i0sZjprM1/arcgis/rest/services/"
    "Dataset_VTA_Bomen_2025/FeatureServer/0",
    timeout=180,
)
NOT_A_TREE = {"Stobbe": "stump", "Stam": "bare trunk"}


def read(row: dict, register: Register) -> Tree | None:
    if why := NOT_A_TREE.get((row["statusoms"] or "").strip()):
        return register.drop(why)
    species, cultivar = parse_name(row["Boomsoort"], {"Ulmus minor var. comubiensis": "Ulmus minor"})
    return Tree(
        number=(row["Boomnummer"] or "").strip() or None,
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["Plantjaar"]),
        dbh_cm=measured_cm(row["DBH"]),
    )


if __name__ == "__main__":
    publish(
        read, city="Assen", city_code="NLASS", data_source="ASSEN_OPENDATA", prefix="assen",
        layer=LAYER, fields="OBJECTID,Boomnummer,statusoms,Boomsoort,Plantjaar,DBH",
    )
