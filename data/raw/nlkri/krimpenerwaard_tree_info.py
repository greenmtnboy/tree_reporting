#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Krimpenerwaard's municipal trees.

Source: `Bomen_GemKrimpenerwaard_AGOL`, a hosted layer on the ArcGIS Online
account of the gemeente Krimpenerwaard (item
c1b48f887765470f8ea5caa27588ec6b): 23,604 rows on 2026-12-13, last edited
2026-08-24.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

A copy of the council's register, reloaded by hand now and then.
`BEHEEROBJECTOMSCHRIJVING` is the key (`221140.bm048`), distinct on every row.

`DIAMETER` is the trunk in centimetres, on half the trees. The layer has no
planting year.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, measured_cm, parse_name, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services9.arcgis.com/DqV0G6JGFURMKpJT/arcgis/rest/services/"
    "Bomen_GemKrimpenerwaard_AGOL/FeatureServer/18",
    timeout=180,
)
FIELDS = "OBJECTID,BEHEEROBJECTOMSCHRIJVING,BOOMSORTIMENT,DIAMETER"
NAME_FIXES = {
    "Alnus glutinosaImperialis": "Alnus glutinosa 'Imperialis'",
    "Cericifera": "Prunus cerasifera",
}


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["BOOMSORTIMENT"], NAME_FIXES)
    return Tree(
        number=row["BEHEEROBJECTOMSCHRIJVING"],
        species=species,
        cultivar=cultivar,
        dbh_cm=measured_cm(row["DIAMETER"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Krimpenerwaard", city_code="NLKRI", data_source="KRIMPENERWAARD_OPENDATA", prefix="krimpenerwaard",
        layer=LAYER, fields=FIELDS,
    )
