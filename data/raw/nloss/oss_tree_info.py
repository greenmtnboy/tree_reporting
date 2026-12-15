#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Oss's municipal trees: the "Bomenkaart".

Source: `Dataportaal/Bomen` layer 1 on the gemeente's own ArcGIS server,
catalogued on data.overheid.nl as "Bomenkaart" (`oss-bomenkaart`) under CC BY
4.0.  79,107 rows on 2026-12-13.

**`BEHEEROBJECTOMSCHRIJVING` is the key** (`oss-2009-24940.bm19`: the street
section and the tree's number in it), non-null and distinct on every row.
`OBJECTID` is 1..N.

**Species is `WETENSCHAPPELIJKE_NAAM`** (566 values).  Cultivars are often
written without quotes (`Betula pendula Obelisk`, `Ulmus Nanguen`);
`parse_name` reads a capitalised word after the genus as one.  `Nader te
bepalen` ("to be determined", 295) publishes as Unknown.

`AANLEGJAAR` is the planting year.  The layer records no diameter, height or
crown.  `EIGENAAR` is the municipality on 97% of rows and the water board, the
state or the province on the rest: trees in Oss all the same.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://geoportaaloss.oss.nl/arcgis/rest/services/"
    "Dataportaal/Bomen/MapServer/1",
    timeout=180,
)
NAME_FIXES = {
    "Betula nigra heritage": "Betula nigra 'Heritage'",
    "Betula utilus subsp. jacquemontii": "Betula utilis",
    "Malus 'Sylvestris'": "Malus sylvestris",
    "Cedrus libani 'Glauca' Group": "Cedrus libani 'Glauca'",
    "Magnolia 'Soulangeana'": "Magnolia x soulangeana",
    "Cydonia oblonga vranja": "Cydonia oblonga 'Vranja'",
    "Pyrus sla.Pendalu": "Pyrus salicifolia 'Pendula'",
}


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["WETENSCHAPPELIJKE_NAAM"], NAME_FIXES)
    return Tree(
        number=(row["BEHEEROBJECTOMSCHRIJVING"] or "").strip() or None,
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["AANLEGJAAR"]),
    )


if __name__ == "__main__":
    publish(
        read, city="Oss", city_code="NLOSS", data_source="OSS_OPENDATA", prefix="oss",
        layer=LAYER, fields="OBJECTID,BEHEEROBJECTOMSCHRIJVING,WETENSCHAPPELIJKE_NAAM,AANLEGJAAR",
    )
