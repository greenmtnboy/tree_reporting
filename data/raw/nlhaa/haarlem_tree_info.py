#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Haarlem's municipal trees: the Gemeente Haarlem "Bomenkaart".

Source: the GeoServer WFS feature type `gemeentehaarlem:bor_bomen` on
data.haarlem.nl, the "Bomenkaart Haarlem" resource of the city's
data.overheid.nl record (https://data.overheid.nl/dataset/bomenkaart-haarlem)
under CC BY-SA 4.0.  74,991 rows on 2026-12-09, served as GeoJSON in
EPSG:4326 (one request would do; it is paged anyway, see `PAGE`).  The layer
is rebuilt nightly from the city's asset system (`etl_bron`
`GBIBASIS.GB_BOOM`, `etl_run` the run date).

**The register covers Zandvoort too** (`gemeente` `Zandvoort`, 8,643 rows):
the two municipalities share a public-space management service.  Those rows
are not Haarlem's trees and are dropped with a count; they would seed a
Zandvoort city of their own.  Stumps (`status` `Bestaand stobbe`, "existing
stump", 331 rows) are dropped; every other row is `Bestaand`, "existing".

**`object_guid` is the key** (`haarlem-{guid}`, lower-cased, braces
stripped): a GUID from the asset system, non-null and distinct over every row.
`boomnummer`, the tree number, is also distinct but `id` is 1..N, the ETL's
row number, and is not read.  A row without a GUID is dropped with a count;
`enforce_tree_schema` refuses a repeat.

**Species is `naam_lt`**, the scientific name with every word title-cased
(`Quercus Robur`, `Acer Platanoides Faassen's Black`; 620 values).
`parse_name` lower-cases the epithet, keeps a hybrid sign and a `subsp.`/
`var.` pair, and reads what follows as the cultivar: quoted (`Ulmus
'Rebella'`, with a trailing trade name dropped: `Ulmus 'Wanoux' Vada`) or, in
most rows, unquoted (`Acer Platanoides Faassen's Black`).  A cultivar written
straight after the genus (`Malus Evereste`, `Ulmus Columella`, `Prunus
Accolade`) would read as an epithet, so those values and the misspellings are
mapped by hand in `NAME_FIXES`.  `Onbekend` ("unknown", 4,072 rows) publishes
as `Unknown`; `geslachtsnaam`, the genus alone, and the Dutch name are not
read.

**`diameter` is the trunk diameter in centimetres**, as text (11,205 null),
converted to inches; the schema nulls zero.  `stamomtrek` is the trunk
circumference in centimetres with a decimal comma, and where both are present
it is pi times the diameter on 63,224 of 63,285 rows: it is derived from the
diameter, so it is read only where the diameter is missing (32 rows), as
circumference / pi.  An unreadable number counts, and over 1% refuses the
build.  **`kroondiameter` is a crown-spread band in metres** (`<3`, `3 - 6`,
... `18 - 24`, `>24`), published as its midpoint in `crown_width_m`; the open
`>24` band publishes as 27 (its bound plus half the 6 m band below it).  An
unknown band label counts against the same 1% guard.

`leeftijd` is an age in years, not a planting date, so `plant_date` is null:
an age read against the ETL date would publish a planting year the register
never recorded.  The protection flags (`beschermwaardig`, `gedenkboom`) are
not mapped.
"""

import math
import re
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.wfs import WfsLayer, iter_wfs_features
from shared.ingest import (
    UNKNOWN_SPECIES,
    cm_to_inches,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)

LAYER = WfsLayer("https://data.haarlem.nl/geoserver/wfs", "gemeentehaarlem:bor_bomen", timeout=300)
PROPERTIES = [
    "id", "object_guid", "naam_lt", "diameter", "stamomtrek", "kroondiameter",
    "status", "gemeente", "geom",
]
PAGE = 25_000
ID_PREFIX = "haarlem-"
MUNICIPALITY = "Haarlem"
STUMP_STATUS = "bestaand stobbe"
MAX_PARSE_FAILURES = 0.01

UNIDENTIFIED = frozenset({"onbekend"})
RANKS = {"subsp.": "subsp.", "subsp": "subsp.", "ssp.": "subsp.", "var.": "var.", "var": "var."}
HYBRID = {"x", "×"}
# Words in the cultivar position that are notes, not cultivars.
NOT_A_CULTIVAR = frozenset({"onbekend", "heterofyllie"})
QUOTES = "'‘’"

# Whole `naam_lt` values (whitespace collapsed) that the generic reading gets
# wrong: a cultivar straight after the genus, a misspelt name, a cultivar
# whose apostrophe was lost.
NAME_FIXES = {
    "Alnus Sipkes": "Alnus 'Sipkes'",
    "Malus Evereste": "Malus 'Evereste'",
    "Malus Golden Hornet": "Malus 'Golden Hornet'",
    "Malus Hybride": "Malus",
    "Malus John Downie": "Malus 'John Downie'",
    "Malus Liset": "Malus 'Liset'",
    "Malus Makamik": "Malus 'Makamik'",
    "Malus Mokum": "Malus 'Mokum'",
    "Malus Profusion": "Malus 'Profusion'",
    "Malus Red Jade": "Malus 'Red Jade'",
    "Malus Red Sentinel": "Malus 'Red Sentinel'",
    "Malus Rudolph": "Malus 'Rudolph'",
    "Malus Van Eseltine": "Malus 'Van Eseltine'",
    "Malus Wintergold": "Malus 'Wintergold'",
    "Malus Domestica Bramely's Seeding": "Malus domestica 'Bramley's Seedling'",
    "Populus Americana Clava": "Populus 'Clava'",
    "Populus Donk": "Populus 'Donk'",
    "Populus Geneva": "Populus 'Geneva'",
    "Populus Oxford": "Populus 'Oxford'",
    "Populus Rochester": "Populus 'Rochester'",
    "Prunus Accolade": "Prunus 'Accolade'",
    "Prunus Pandora": "Prunus 'Pandora'",
    "Prunus Umineko": "Prunus 'Umineko'",
    "Prunus Avium Plenum Landscape Bloom": "Prunus avium 'Landscape Bloom'",
    "Prunus Fructicosa Globosa": "Prunus fruticosa 'Globosa'",
    "Pyrus Kieser Wildeman": "Pyrus 'Kieser Wildeman'",
    "Quercus Cs": "Quercus",
    "Quercus Fastigiata Koster": "Quercus robur 'Fastigiata Koster'",
    "Sorbus Dodong": "Sorbus 'Dodong'",
    "Ulmus Accolade": "Ulmus 'Accolade'",
    "Ulmus Camperdowni": "Ulmus glabra 'Camperdownii'",
    "Ulmus Clusius": "Ulmus 'Clusius'",
    "Ulmus Columella": "Ulmus 'Columella'",
    "Ulmus Dodoens": "Ulmus 'Dodoens'",
    "Ulmus Fiorente": "Ulmus 'Fiorente'",
    "Ulmus Frontier": "Ulmus 'Frontier'",
    "Ulmus Homestaed": "Ulmus 'Homestead'",
    "Ulmus Lobel": "Ulmus 'Lobel'",
    "Ulmus New Horizon": "Ulmus 'New Horizon'",
    "Ulmus Plantijn": "Ulmus 'Plantijn'",
    "Ulmus Resista": "Ulmus 'Resista'",
    "Ulmus Resista New Horzizon": "Ulmus 'New Horizon'",
    "Ulmus Reverti": "Ulmus 'Reverti'",
    "Ulmus San Zanobi": "Ulmus 'San Zanobi'",
    "Ulmus Sapporo Autumn Gold": "Ulmus 'Sapporo Autumn Gold'",
    # "Lei-iep", a pleached elm: a training form, not a cultivar.
    "Ulmus Lei-Iep": "Ulmus",
    "Crataegus Laevigata Paul S Scarlet": "Crataegus laevigata 'Paul's Scarlet'",
    "Fraxinus Excelsior Westhof S Glorie": "Fraxinus excelsior 'Westhof's Glorie'",
    "Fraxinus Ornus Paus Johannes-Paulus Ii": "Fraxinus ornus 'Paus Johannes Paulus II'",
    "Ginkgo Biloba Autum Gold": "Ginkgo biloba 'Autumn Gold'",
    "Gledistia Triacanthos Skyline": "Gleditsia triacanthos 'Skyline'",
    "Salix Sepulcralis Chrysocona": "Salix x sepulcralis 'Chrysocoma'",
    "Sophora Japonica Flericht Princeton Upricht": "Sophora japonica 'Princeton Upright'",
    "Tilia Mongolyca Bunda": "Tilia mongolica 'Bunda'",
    "Tilia X Europeae": "Tilia x europaea",
    "Acer Freemannii Jeffersred": "Acer x freemanii 'Jeffersred'",
    "Acer Freemannii Pyramidale": "Acer x freemanii 'Pyramidale'",
}

# Crown-spread bands, metres -> midpoint.
CROWN_BAND_M = {
    "<3": 1.5,
    "3 - 6": 4.5,
    "6 - 9": 7.5,
    "9 - 12": 10.5,
    "12 - 15": 13.5,
    "15 - 18": 16.5,
    "18 - 24": 21.0,
    ">24": 27.0,
}

dropped: Counter[str] = Counter()
unreadable: Counter[str] = Counter()
read_values: Counter[str] = Counter()


def parse_name(raw: str | None) -> tuple[str | None, str | None]:
    """`(species text, cultivar)` from one `naam_lt` value."""
    text = " ".join((raw or "").split())
    if not text:
        return None, None
    if text.lower() in UNIDENTIFIED:
        return UNKNOWN_SPECIES, None
    text = NAME_FIXES.get(text, text)
    cultivar = None
    head = text
    # A quote opens a cultivar only at the start of a word; inside one it is
    # an apostrophe (`Acer Platanoides Faassen's Black`).
    starts = [i for i, ch in enumerate(text) if ch in QUOTES]
    if starts and starts[0] > 0 and text[starts[0] - 1] != " ":
        starts = []
    if starts:
        head = text[: starts[0]]
        # The cultivar runs to the LAST quote, so an apostrophe inside it
        # (`'Bramley's Seedling'`) survives; anything after it is a trade name.
        end = starts[-1] if len(starts) > 1 else len(text)
        inner = " ".join(text[starts[0] + 1 : end].split())
        if inner and any(c.isalpha() for c in inner):
            cultivar = inner
    words = head.split()
    name: list[str] = []
    if words:
        name.append(words[0].capitalize())
        rest = words[1:]
        if rest and rest[0].lower() in HYBRID:
            name.append("x")
            rest = rest[1:]
        if rest:
            name.append(rest[0].lower())
            rest = rest[1:]
            if len(rest) >= 2 and rest[0].lower() in RANKS:
                name += [RANKS[rest[0].lower()], rest[1].lower()]
                rest = rest[2:]
        rest = [w for w in rest if w.lower() not in NOT_A_CULTIVAR]
        if rest and cultivar is None:
            cultivar = " ".join(rest)
    return " ".join(name) or None, cultivar


def number(value, column: str) -> float | None:
    """A decimal-comma number, or None; a value that is not one is counted."""
    if value is None:
        return None
    text = str(value).strip().removesuffix("cm").strip().replace(",", ".")
    if not text:
        return None
    read_values[column] += 1
    try:
        return float(text)
    except ValueError:
        unreadable[column] += 1
        return None


def dbh_inches(rec: dict) -> float | None:
    diameter = number(rec.get("diameter"), "diameter")
    if diameter is not None:
        return cm_to_inches(diameter)
    circumference = number(rec.get("stamomtrek"), "stamomtrek")
    if circumference is not None:
        return cm_to_inches(circumference / math.pi)
    return None


def crown(value: str | None) -> float | None:
    text = " ".join((value or "").split())
    if not text:
        return None
    read_values["kroondiameter"] += 1
    mid = CROWN_BAND_M.get(text)
    if mid is None:
        unreadable["kroondiameter"] += 1
    return mid


def check_parse_failures() -> None:
    for column, bad in unreadable.items():
        share = bad / max(read_values[column], 1)
        print(f"Haarlem: {bad} unreadable `{column}` values ({share:.2%}), published null",
              file=sys.stderr)
        if share > MAX_PARSE_FAILURES:
            raise RuntimeError(
                f"Haarlem `{column}`: {share:.2%} of values unreadable; the portal "
                "has changed the column's format"
            )


def tree_id_of(guid: str) -> str:
    return ID_PREFIX + guid.strip().strip("{}").lower()


def keep(feature: dict) -> bool:
    rec = feature.get("properties") or {}
    if (rec.get("gemeente") or "").strip() != MUNICIPALITY:
        dropped[f"gemeente {rec.get('gemeente')!r}, not Haarlem"] += 1
        return False
    if (rec.get("status") or "").strip().lower() == STUMP_STATUS:
        dropped["stump (status Bestaand stobbe)"] += 1
        return False
    if not (rec.get("object_guid") or "").strip().strip("{}"):
        dropped["no object_guid"] += 1
        return False
    return True


def transform(features: list[dict]) -> pa.Table:
    tree_id, species, cultivar = [], [], []
    latitude, longitude, dbh, crown_width = [], [], [], []
    for feature in features:
        rec = feature.get("properties") or {}
        geometry = feature.get("geometry") or {}
        coords = geometry.get("coordinates") if geometry.get("type") == "Point" else None
        name, selection = parse_name(rec.get("naam_lt"))
        tree_id.append(tree_id_of(rec["object_guid"]))
        species.append(name)
        cultivar.append(selection)
        longitude.append(float(coords[0]) if coords else None)
        latitude.append(float(coords[1]) if coords else None)
        dbh.append(dbh_inches(rec))
        crown_width.append(crown(rec.get("kroondiameter")))
    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["NLHAA"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "cultivar": pa.array(cultivar, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
        "crown_width_m": pa.array(crown_width, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(
        iter_wfs_features(LAYER, sort_by="id", properties=PROPERTIES, page_size=PAGE),
        transform, keep=keep, label="Haarlem Bomenkaart",
    )
    if dropped:
        print(
            "Haarlem: dropped " + ", ".join(f"{n} ({why})" for why, n in dropped.items()),
            file=sys.stderr,
        )
    check_parse_failures()
    table = validate_coordinates(table, city="Haarlem", city_code="NLHAA")
    table = enforce_tree_schema(table, city="Haarlem", data_source="HAARLEM_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
