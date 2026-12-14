#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Hilversum's municipal trees: "Bomen" on Open Hilversum.

Source: the gemeente's hosted layer (ArcGIS Online item
03a4a3c710bb4abfae8c6d98c15f02ec, "Bomen in beheer bij Gemeente Hilversum"),
catalogued on data.overheid.nl as `hilversum-agol-bomen` under CC BY 4.0.
34,856 rows on 2026-12-13; the 0.5% outside the municipal line are clipped.

**`OBJECTNUMMER` is the key** (`hilversum-376566`).  One number is shared by
three lindens planted together, metres apart; those are keyed on position.
`OBJECTID` is 1..N.

**Species is `SOORTNAAM`** (921 values: Hilversum collects elms and maples).
`(groep van 5)` marks one record for a group, and stays one tree.
**`JAARVANAANLEG` is a planting season** (`2013-2014`), published as its second
year; it is filled on 22% of rows, and the two rows reading `1900` are a
default.  **`STAMDIAMETERKLASSE` is a trunk-diameter class in metres** (`tot
0,2 m.` ... `1,5 m. en groter`), published as its midpoint.  The height class
is not published.

**Dropped**: `TYPE` `Stobbe` (a stump, 126) and `SOORTNAAM` `Niet aanwezig`
("not present", 75).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/YcscSJ1XstO6iVhP/arcgis/rest/services/"
    "Bomen_8b628/FeatureServer/0",
    timeout=180,
)
DIAMETER = ClassReader("STAMDIAMETERKLASSE", scale=100)
NAME_FIXES = {
    "Malus jvt 77303": "Malus",
    "Fagus sylvatica atropunicea": "Fagus sylvatica 'Atropunicea'",
    "Ilex aquifolium aureomarginate": "Ilex aquifolium 'Aureomarginata'",
    "betula pubenscens": "Betula pubescens",
    "xCrataemespilus 'Grandiflora'": "Crataemespilus grandiflora",
}


def read(row: dict, register: Register) -> Tree | None:
    if row["TYPE"] == "Stobbe":
        return register.drop("stump")
    if (row["SOORTNAAM"] or "").strip() == "Niet aanwezig":
        return register.drop("not present")
    species, cultivar = parse_name(row["SOORTNAAM"], NAME_FIXES)
    season = (row["JAARVANAANLEG"] or "").strip()
    return Tree(
        number=(row["OBJECTNUMMER"] or "").strip() or None,
        species=species,
        cultivar=cultivar,
        planted=None if season == "1900" else planting_date(season),
        dbh_cm=DIAMETER(row["STAMDIAMETERKLASSE"]),
    )


if __name__ == "__main__":
    publish(
        read, city="Hilversum", city_code="NLHVS", data_source="HILVERSUM_OPENDATA", prefix="hilversum",
        layer=LAYER, classes=(DIAMETER,), placed_ids=True,
        fields="OBJECTID,OBJECTNUMMER,SOORTNAAM,TYPE,JAARVANAANLEG,STAMDIAMETERKLASSE",
    )
