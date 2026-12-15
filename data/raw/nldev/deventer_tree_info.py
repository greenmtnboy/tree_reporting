#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Deventer's municipal trees: "Bomen bestand Deventer openbaar".

Source: the gemeente's hosted layer of that name (ArcGIS Online item
583e82076279445cbfa92b3c2eb85f12), whose licence reads "Dit is open data en
mag worden gedeeld met het publiek" (this is open data and may be shared with
the public).  71,425 rows on 2026-12-13, synced from the register overnight.

**`adm_boomnummer_klant` is the key** (`deventer-4740-40.b0023`) on the 53,681
rows whose number is their own.  17,729 rows say `Onbekend` ("unknown") and
two numbers are shared by 15 more; those are keyed on position.  `GlobalID` is
the hosted layer's, and nearly every row's `OBJECTID` falls in one block that
does not start at 1: the layer has been emptied and reloaded before.

**Species is `i_boomsoort_latijn`** (701 values).  Some 90 orchard trees
are entered by variety alone (`Schone van Boskoop`), which reads as a genus
that does not exist: `name_of` takes the fruit from the Dutch column or from
`VARIETIES`, and a variety neither knows publishes as Unknown.

**`i_stamdiameterklasse` is a trunk-diameter class in centimetres** (`< 20`
... `> 100`), published as its midpoint; `adm_plantjaar` is the planting year.
`i_boomhoogteklasse` is a height band and is not published.

**Dropped**: rows whose height class is `Niet aanwezig` ("not present", 128)
and one whose species says so.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.ingest import UNKNOWN_SPECIES
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services3.arcgis.com/vIFGkPPowfxZWvaV/arcgis/rest/services/"
    "Bomen_bestand_Deventer_openbaar/FeatureServer/0",
    timeout=180,
)
DIAMETER = ClassReader("i_stamdiameterklasse")

# Genera a register files under "Appel", "Peer" and "Pruim" by their own name.
FRUIT_GENERA = frozenset({"Malus", "Pyrus", "Prunus"})
# Orchard trees are entered by variety alone.  The Dutch column says the fruit
# on some of them...
FRUIT = {"Appel": "Malus domestica", "Peer": "Pyrus communis", "Pruim": "Prunus domestica"}
# ...and repeats the variety on the rest, where the well-known ones are mapped.
VARIETIES = {
    "Malus domestica": (
        "Early Victoria",
        "Oranje de Sonnaville",
        "Witte Kruidappel",
        "Roem van Dekker",
        "English Winter Gold Pearmain",
        "Framboos-appel",
        "Eethense Wijnappel",
        "Peasgood Nonsuch",
        "Court Pendu Douce",
        "Present van Engeland",
        "Reinette van Zuccalmaglio",
        "Oranje Reinette van Pomona",
        "Princesse Noble",
        "Jasappel",
        "Gamerse Zure",
        "Calville van Boskoop",
        "Rode Herfst Calville",
        "Neuer Berner Rosenapfel",
        "Zoete Oranje",
        "Zoete Campagner",
        "Zoete Brederode",
        "Reinette Batarde",
        "Roos-appel",
        "Zure Kan-appel",
    ),
    "Pyrus communis": (
        "Beurré Lebrun",
        "Dubbele Bergamotte",
        "Zwijndrechtse wijnpeer",
        "Beurré de Merode peer",
        "Rousselet d’Hyver",
        "Josephine de Malines",
        "Beurré Superfine",
        "Beurré de Naghin",
        "Roosjespeer",
        "Spekpeer",
    ),
    "Prunus domestica": (
        "Reine Claude d’Althan",
        "Reine Claude d’Ouliens",
        "Betuwse Kwets",
    ),
}
FRUIT_OF = {variety: fruit for fruit, varieties in VARIETIES.items() for variety in varieties}
NAME_FIXES = {
    "Juttepeer": "Pyrus communis 'Juttepeer'",
    "Kweepeer": "Cydonia oblonga",
    "Kweepeer: Champion": "Cydonia oblonga 'Champion'",
    "Mispel: Westerveld": "Mespilus germanica 'Westerveld'",
    "Tilia 'henryana'": "Tilia henryana",
}


def name_of(row: dict) -> tuple[str, str | None]:
    """`(species text, cultivar)`, reading an orchard variety as its fruit."""
    latin = " ".join((row["i_boomsoort_latijn"] or "").split())
    dutch = " ".join((row["i_boomsoort_nederlands"] or "").split())
    if latin in NAME_FIXES:
        return parse_name(latin, NAME_FIXES)
    if latin in FRUIT_OF:
        return FRUIT_OF[latin], latin
    fruit = FRUIT.get(dutch)
    if fruit and latin.split(" ")[0] not in FRUIT_GENERA:
        return fruit, latin
    if latin == dutch:  # a variety this ingest does not know, not a genus
        return UNKNOWN_SPECIES, None
    return parse_name(latin)


def read(row: dict, register: Register) -> Tree | None:
    if row["i_boomhoogteklasse"] == "Niet aanwezig" or "niet aanwezig" in (row["i_boomsoort_latijn"] or ""):
        return register.drop("not present")
    species, cultivar = name_of(row)
    number = (row["adm_boomnummer_klant"] or "").strip()
    return Tree(
        number=None if number in ("", "Onbekend") else number,
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["adm_plantjaar"]),
        dbh_cm=DIAMETER(row["i_stamdiameterklasse"]),
    )


if __name__ == "__main__":
    publish(
        read, city="Deventer", city_code="NLDEV", data_source="DEVENTER_OPENDATA", prefix="deventer",
        layer=LAYER, classes=(DIAMETER,), placed_ids=True,
        fields=(
            "OBJECTID,adm_boomnummer_klant,i_boomsoort_latijn,i_boomsoort_nederlands,i_boomhoogteklasse,"
            "i_stamdiameterklasse,adm_plantjaar"
        ),
    )
