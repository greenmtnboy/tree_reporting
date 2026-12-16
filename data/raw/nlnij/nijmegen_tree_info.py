#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Nijmegen's municipal trees: Gemeente Nijmegen's "Bomen" register.

Source: the GeoServer WFS feature type `extern_BOR_Groen:GRN_BOMEN` on
services.nijmegen.nl, the export of the city's public-space management system
(BOR), catalogued on data.overheid.nl as "Bomen"
(https://data.overheid.nl/dataset/odn-bomen, from opendata.nijmegen.nl) under
CC BY 4.0; the service's capabilities state no access constraints.  70,734
rows on 2026-12-09, read as GeoJSON in WGS84 in pages sorted on `ID`.

**`ID` is the key** (`nijmegen-{ID}`): non-null and distinct over every row,
sparse over 1..105,661 (deleted trees leave their numbers unused, so the
register is edited in place rather than reloaded), and the feature's own
GeoServer id (`GRN_BOMEN.{ID}`).  A row without one is dropped with a count;
`enforce_tree_schema` refuses a repeat.

**Species is `BOOMSOORT`**, the scientific name with the cultivar unquoted
(`Carpinus betulus Frans Fontaine`, `Malus Evereste`) and, on most rows, a
trailing management code the register appends (` 0`, ` X`, ` x`, ` -`,
` 0X`, ` 0-`: 642 values in all).  `parse_name` drops the codes and a
bracketed note (`(risico biodiversiteit)` "biodiversity risk" on 1,233
Robinia and Rhus, `(verboden invasief)` "banned invasive" on Ailanthus,
`(pruim)` "plum", `(MEIKERS®)`), keeps the genus, a hybrid sign, a lower-case
epithet and a `var.`/`subsp.`/`f.` pair, and publishes what follows as the
cultivar (an all-caps one title-cased: `Acer NORWEGIAN SUNSET`).  Non-breaking
spaces in some values are folded.  `Onbekend` ("unknown", 2,495) publishes as
Unknown; 690 rows have no species and publish as Unknown through the schema.
Spellings the shared sanitiser does not know are corrected in `NAME_FIXES` /
`EPITHET_FIXES` (`Tillia`, `Crataegus mongyna`, `Prunus subhirthella`, ...).
`Robinia triacanthos` (3 rows) welds one genus to another's epithet and
publishes as Unknown.  `NAAM_NEDERLANDS`, a Dutch name on the edible trees
only, is not read.

**`STAMDIAMETER` is a trunk-diameter class in cm** (`tot 20 cm` .. `125 tot
150 cm`), published as the class midpoint in inches (`tot 20` as 10 cm).  The
434 rows still on the retired metre classes, labelled `OUD niet gebruiken`
("old, do not use"), and 1,407 empty ones are null.  A label this ingest does
not know is counted, and more than 1% of them refuses the build.
**`KROONDIAMETER` is the crown diameter in whole metres**, published as
`crown_width_m`; 0 (4,924 rows) is "not measured" and is nulled.
**`PLANTJAAR` is the planting year**, published as 1 January of it.  The
spikes at round years (1970, 1980, ...) are estimated plantings and are kept.
**`HOOGTE_EXACT` is total height in metres**, to the centimetre (65,828
trees on 2026-12-16, median 12.9, 95th percentile 24.4), published as
`recorded_height_m`; 0 (4,932 rows) is "not measured" and is nulled, and the
one 68.7 m tree is past the schema's 60 m height guard.

Dead trees (`TOEKOMSTVERWACHTING` Dood, 591) are trees and stay; the
register holds no stumps or empty sites (no such species or status value).
`DD_BIJGEWERKT` is the export date, the same on every row; see the probe.
"""

import re
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    UNKNOWN_SPECIES,
    cm_to_inches,
    enforce_tree_schema,
    parse_plant_date_year,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.wfs import WfsLayer, iter_wfs_features

# Kept in step with `nijmegen_update_time.py`.
LAYER = WfsLayer(
    "https://services.nijmegen.nl/geoservices/extern_BOR_Groen/ows",
    "extern_BOR_Groen:GRN_BOMEN",
    timeout=300,
)
PROPERTIES = ["ID", "BOOMSOORT", "PLANTJAAR", "STAMDIAMETER", "KROONDIAMETER", "HOOGTE_EXACT", "GEOMETRIE"]
ID_PREFIX = "nijmegen-"

# `STAMDIAMETER` classes, cm -> midpoint.
DBH_CLASS_CM = {
    "tot 20 cm": 10.0,
    "20 tot 30 cm": 25.0,
    "30 tot 50 cm": 40.0,
    "50 tot 75 cm": 62.5,
    "75 tot 100 cm": 87.5,
    "100 tot 125 cm": 112.5,
    "125 tot 150 cm": 137.5,
}
# The retired metre classes: `--0.5 tot 1.0 m OUD niet gebruiken`.
RETIRED_CLASS = "oud niet gebruiken"
MAX_CLASS_PARSE_FAILURES = 0.01

# Codes the register appends to a name.
TRAILING_CODES = frozenset({"0", "x", "-", "0x", "0-"})
NOTE = re.compile(r"\s*\([^()]*\)")
UNIDENTIFIED = frozenset({"onbekend"})
RANKS = {"var": "var.", "var.": "var.", "subsp": "subsp.", "subsp.": "subsp.",
         "ssp.": "subsp.", "f": "f.", "f.": "f."}
HYBRID = {"x", "×"}
# Whole values (codes and notes already stripped) the parser cannot read right.
NAME_FIXES = {
    "Pinus sup.s nigra": "Pinus nigra",
    "Prunus xschmittii": "Prunus x schmittii",
    "Betula utilis jacquemontii": "Betula utilis var. jacquemontii",
    "Malus domestica Tschonskii": "Malus tschonoskii",
    "Prunus victoria": "Prunus domestica Victoria",
    "Prunus Blonde Kers": "Prunus avium",  # "blonde cherry", a sweet cherry
    "Pyrus Beurre Clare Geau": "Pyrus communis Beurré Clairgeau",
    "Tillia Argentea": "Tilia argentea",
    "Robinia triacanthos": UNKNOWN_SPECIES,  # Robinia welded to Gleditsia's epithet
}
# Misspelt genera and binomials the shared sanitiser does not fold.
GENUS_FIXES = {"Tillia": "Tilia"}
EPITHET_FIXES = {
    "Carya lacininiosa": "Carya laciniosa",
    "Celtis julianea": "Celtis julianae",
    "Corylus colurnoides": "Corylus x colurnoides",
    "Crataegus media": "Crataegus x media",
    "Crataegus mongyna": "Crataegus monogyna",
    "Fagus sylvaticia": "Fagus sylvatica",
    "Fraxinus xanthoxyloi": "Fraxinus xanthoxyloides",
    "Prunus amygdalopersica": "Prunus x amygdalopersica",
    "Prunus subhirthella": "Prunus subhirtella",
    "Salix sepulcralis": "Salix x sepulcralis",
}

dropped: Counter[str] = Counter()
dbh_failures: Counter[str] = Counter()
dbh_read = 0


def parse_name(raw: str | None) -> tuple[str | None, str | None]:
    """`(species text, cultivar)` from one `BOOMSOORT` value."""
    text = " ".join(NOTE.sub(" ", (raw or "").replace("\xa0", " ")).split())
    words = text.split()
    while len(words) > 1 and words[-1].lower() in TRAILING_CODES:
        words.pop()
    if not words:
        return None, None
    text = " ".join(words)
    if text.lower() in UNIDENTIFIED:
        return UNKNOWN_SPECIES, None
    text = NAME_FIXES.get(text, text)
    if text == UNKNOWN_SPECIES:
        return UNKNOWN_SPECIES, None
    words = text.split()
    genus = GENUS_FIXES.get(words[0].capitalize(), words[0].capitalize())
    name = [genus]
    rest = words[1:]
    if rest and rest[0].lower() in HYBRID:
        name.append("x")
        rest = rest[1:]
    if rest and rest[0][:1].islower():
        name.append(rest[0])
        rest = rest[1:]
        if len(rest) >= 2 and rest[0].lower() in RANKS:
            name += [RANKS[rest[0].lower()], rest[1].lower()]
            rest = rest[2:]
    binomial = " ".join(name)
    binomial = EPITHET_FIXES.get(binomial, binomial)
    cultivar = " ".join(
        w.capitalize() if w.isupper() and len(w) > 3 else w for w in rest
    ) or None
    return binomial, cultivar


def dbh_inches(value: str | None) -> float | None:
    global dbh_read
    dbh_read += 1
    text = " ".join((value or "").split())
    if not text or RETIRED_CLASS in text.lower():
        return None
    cm = DBH_CLASS_CM.get(text)
    if cm is None:
        dbh_failures[text] += 1
        return None
    return cm_to_inches(cm)


def check_dbh_classes() -> None:
    bad = sum(dbh_failures.values())
    if not bad:
        return
    share = bad / max(dbh_read, 1)
    print(
        f"Nijmegen: {bad} unreadable STAMDIAMETER values ({share:.2%}): "
        f"{dbh_failures.most_common(10)}",
        file=sys.stderr,
    )
    if share > MAX_CLASS_PARSE_FAILURES:
        raise RuntimeError(
            f"Nijmegen STAMDIAMETER: {share:.2%} of rows carry a class this ingest "
            "does not know; the register has changed its classes"
        )


def positive_metres(value) -> float | None:
    if value is None:
        return None
    metres = float(value)
    return metres if metres > 0 else None


def keep(feature: dict) -> bool:
    if (feature.get("properties") or {}).get("ID") is None:
        dropped["no ID"] += 1
        return False
    return True


def transform(features: list[dict]) -> pa.Table:
    tree_id, species, cultivar, plant_date = [], [], [], []
    latitude, longitude, dbh, crown_width, height = [], [], [], [], []
    for feature in features:
        rec = feature.get("properties") or {}
        coords = (feature.get("geometry") or {}).get("coordinates") or [None, None]
        name, selection = parse_name(rec.get("BOOMSOORT"))
        tree_id.append(f"{ID_PREFIX}{int(rec['ID'])}")
        species.append(name)
        cultivar.append(selection)
        plant_date.append(parse_plant_date_year(rec.get("PLANTJAAR")))
        longitude.append(coords[0])
        latitude.append(coords[1])
        dbh.append(dbh_inches(rec.get("STAMDIAMETER")))
        crown_width.append(positive_metres(rec.get("KROONDIAMETER")))
        height.append(positive_metres(rec.get("HOOGTE_EXACT")))
    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["NLNIJ"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "cultivar": pa.array(cultivar, type=pa.string()),
        "plant_date": pa.array(plant_date, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
        "crown_width_m": pa.array(crown_width, type=pa.float64()),
        "recorded_height_m": pa.array(height, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    pages = iter_wfs_features(LAYER, sort_by="ID", properties=PROPERTIES, page_size=25_000)
    table = stream_to_table(pages, transform, keep=keep, label="Nijmegen Bomen")
    if dropped:
        print(
            "Nijmegen: dropped " + ", ".join(f"{n} ({why})" for why, n in dropped.items()),
            file=sys.stderr,
        )
    check_dbh_classes()
    table = validate_coordinates(table, city="Nijmegen", city_code="NLNIJ")
    table = enforce_tree_schema(table, city="Nijmegen", data_source="NIJMEGEN_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
