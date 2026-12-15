#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Meierijstad's municipal trees.

Source: `Beheer Openbare Ruimte (BOR) bomen`, a hosted layer on the ArcGIS
Online account of the gemeente Meierijstad (item
f5398dbfac474239aad585716a7f480e): 134,074 rows on 2026-12-13, last edited
2026-12-09.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

A view of the council's Obsurv register, one to three days behind it.
`OBJECTCODE` is the key (`1/517.bm32124`: the green area and the tree's number
in it), distinct on every row.

`BOOMSORTIMENT` is the species; `Onbekend` (18,321) publishes as Unknown.
`KROONPROJECTIE` is not published: it is a number per species (1 for every
unknown), not a measurement. The layer has no trunk diameter. 270 `Solitaire
struik` rows are shrubs and are dropped.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services8.arcgis.com/DNqZoLL68KDcFUkA/arcgis/rest/services/"
    "vw_bordata_bomen_view/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,OBJECTCODE,BEHEERGROEP,BOOMSORTIMENT,AANLEGJAAR"


def read(row: dict, register: Register) -> Tree | None:
    if row["BEHEERGROEP"] == "Solitaire struik":
        return register.drop("shrub")
    species, cultivar = parse_name(row["BOOMSORTIMENT"])
    return Tree(
        number=row["OBJECTCODE"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["AANLEGJAAR"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Meierijstad", city_code="NLMEI", data_source="MEIERIJSTAD_OPENDATA", prefix="meierijstad",
        layer=LAYER, fields=FIELDS,
    )
