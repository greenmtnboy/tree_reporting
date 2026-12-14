#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Lochem's municipal trees.

Source: `Lochem Bomen 2026 referentie`, a hosted layer on the ArcGIS Online
account of Circulus (item 803b2ec430ac4550b26aa97128c513a9): 69,198 rows on
2026-12-13, last edited 2026-12-07.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

Kept by Circulus, the company the council owns with its neighbours to run its
green space, and published on Circulus's account.

`objectnr` is the key; the 269 rows without one and the few sharing one are
keyed on position. `Aa: Boom is weg` ("tree is gone") and `Aa: Boom
verwijderen uit BGT` are dropped.

**`stamdiam` of `≥ 150 cm` is not believed**: 12,140 trees carry it, one in
six, 689 of them under 6 m tall, while the classes between 75 and 150 cm are
all but empty. Those trees publish without a diameter.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/7Hne9Ajbj36KaHMj/arcgis/rest/services/"
    "Lochem_Bomen_2026_referentie/FeatureServer/5",
    timeout=180,
)
FIELDS = "OBJECTID,objectnr,latijn,stamdiam"
MISFILLED = "≥ 150 cm"
DIAMETER = ClassReader("stamdiam")
NAME_FIXES = {
    "Frax. excels. Diversifolia": "Fraxinus excelsior 'Diversifolia'",
    "Frax. ex. Westhofs Glorie": "Fraxinus excelsior 'Westhof's Glorie'",
    "Frax. angust. Raywood": "Fraxinus angustifolia 'Raywood'",
    "Gled. triacanthos Sunburst": "Gleditsia triacanthos 'Sunburst'",
    "Gled. triacanthos Skyline": "Gleditsia triacanthos 'Skyline'",
    "Gled. triac. Elegantissima": "Gleditsia triacanthos 'Elegantissima'",
    "Crat.laev. Pauls Scarlet": "Crataegus laevigata 'Paul's Scarlet'",
    "Sorb.aucup. Sheerwater See": "Sorbus aucuparia 'Sheerwater Seedling'",
    "Kers fruit": "Prunus avium",
}


def read(row: dict, register: Register) -> Tree | None:
    if (row["latijn"] or "").startswith("Aa:"):
        return register.drop("marked gone")
    species, cultivar = parse_name(row["latijn"], NAME_FIXES)
    return Tree(
        number=str(row["objectnr"] or "").strip() or None,
        species=species,
        cultivar=cultivar,
        dbh_cm=DIAMETER(None if row["stamdiam"] == MISFILLED else row["stamdiam"]),
    )


if __name__ == "__main__":
    publish(
        read,
        city="Lochem", city_code="NLLCH", data_source="LOCHEM_OPENDATA", prefix="lochem",
        layer=LAYER, fields=FIELDS,
        classes=(DIAMETER,),
        placed_ids=True,
    )
