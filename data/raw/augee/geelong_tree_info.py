#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""The City of Greater Geelong's (VIC) municipal tree inventory.

Source: the "Trees" dataset (`plaprodplacestreepoints_prod`) on the Geelong
Data Exchange, the council's OpenDataSoft portal (geelongdataexchange.com.au),
published by the City of Greater Geelong under CC BY 3.0 AU; data.gov.au's
`trees1` is a harvested copy of it.  193,837 rows on 2026-12-09, every one
inside the LGA (`lga` = City of Greater Geelong on all of them).  Read as the
portal's whole-dataset parquet export, the Ballarat and Melbourne pattern;
the records API stops at offset 10,000.

**`tree_id` is the key** (`gee-{id}`): an integer, non-null on every row and
sparse over 1..246,879 (a council asset number, not a row number).  It
repeats once: `246813` is three identical rows, so a repeated id is kept once
when its rows agree and refuses the build when they do not.

**The name is `genus` + `species`, in capitals, with any cultivar written
unquoted into `species`** (`CORYMBIA` / `CITRIODORA SCENTUOUS`, `ULMUS` /
`PARVIFOLIA TODD`).  The first word of `species` is the epithet; a rank word
(`SPP`, `SUBSP`, `VAR`, `X`) keeps the word after it; anything left is the
cultivar and is quoted, so the shared rules split it into `cultivar`.  Where
the council wrote a cultivar *in place of* the epithet (`PYRUS` /
`CHANTICLEER`, `CALLISTEMON` / `KINGS PARK SPECIAL`) or misspelt one,
`SOURCE_SPELLINGS` restores the name, keyed on the exact source pair; left
alone, `Pyrus chanticleer` would reach the enrichment queue as a species.
Misspelt epithets (`VIMINALLIS`, `FREMANII`) are corrected in
`EPITHET_SPELLINGS`, and a genus written as its own epithet (`CORDYLINE` /
`CORDYLINE`) publishes as the genus.  Values that are a record status rather
than a taxon (`NATIVES - MIXED`, `UNKNOWN`, `ORNAMENTALS`, `FRUIT TREE`,
`CONIFER`) publish as Unknown; `FAN PALM` as the Palm sentinel.
`common` is the common name and is never mapped.

**`dbh` is a published band in metres** (`0.0 - 0.2` ... `2.0 - 2.5`,
`> 2.5`, written with or without spaces), read as its midpoint and the
open-topped `> 2.5` as its bound plus half the top bands' 0.5 m width.  An
unknown label counts as unreadable, and more than 1% unreadable refuses the
build.  **`crown_width` is the crown spread in metres** (median 2); the shared
schema nulls zero and anything past 40 m.  **`height` is total height in whole
metres** (191,512 positive rows on 2026-12-16, median 3; `height_range` is a
band derived from it and is not read), published as `recorded_height_m`, the
inventory's own figure beside the LIDAR `height_m` (docs/TREE_HEIGHT.md).
Zero (40 rows) is null; 25 is overrepresented (1,316 rows, across every
diameter band) and reads as an estimate for a large tree, kept as written;
the one 86 falls to the shared 60 m guard.

**`plant_year`** is a date the portal always sets to 1 January, filled on
75k rows (2010-2026): the planting year, published as 1 January of it, the
convention for a year-only planting.

**`unittype` NOTREE is an empty site** (284 rows, every one without a
species) and is dropped; so is `age` = Stump (2 rows).  The other unit types
(STREET, PARK, RURALRS, COUNCIL, PLANTN, ...) are where the tree stands.
`point_x` / `point_y` are WGS84; the 222 rows without them are dropped by
`validate_coordinates`.
"""

import io
import sys
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    enforce_tree_schema,
    get_with_retry,
    normalize_species,
    validate_coordinates,
)

DATASET_URL = (
    "https://www.geelongdataexchange.com.au/api/explore/v2.1/catalog/datasets/"
    "plaprodplacestreepoints_prod/exports/parquet?lang=en&timezone=UTC"
)

COLUMNS = [
    "tree_id", "genus", "species", "dbh", "crown_width", "height", "plant_year",
    "unittype", "age", "point_x", "point_y",
]

# Source (genus, species) pairs that are not genus + epithet + cultivar: a
# cultivar standing in for the epithet, or a name written backwards.  Keyed
# on the upper-case pair with whitespace collapsed.
SOURCE_SPELLINGS: dict[tuple[str, str], str] = {
    ("PYRUS", "CHANTICLEER"): "Pyrus calleryana 'Chanticleer'",
    ("PYRUS", "CAPITAL"): "Pyrus calleryana 'Capital'",
    ("CALLISTEMON", "KINGS PARK SPECIAL"): "Callistemon 'Kings Park Special'",
    ("CALLISTEMON", "HARKNESS"): "Callistemon 'Harkness'",
    ("FRAXINUS", "RAYWOOD"): "Fraxinus angustifolia 'Raywood'",
    ("PRUNUS", "SNOFOZAM"): "Prunus 'Snofozam'",
    ("PRUNUS", "ELVINS"): "Prunus 'Elvins'",
    ("MALUS", "REJOICE"): "Malus 'Rejoice'",
    ("ULMUS", "CARPINIFOLIAX PARVIFILIA FRONTIER"): "Ulmus 'Frontier'",
    ("HAKEA", "DRUPACEA - WAS SUAVEOLENS"): "Hakea drupacea",
    ("HIPPOCASTANUM", "AESCULUS"): "Aesculus hippocastanum",
    ("WILGA", "PARVIFOLIA"): "Geijera parviflora",
    ("VIRGILIA", "FABACEAE"): "Virgilia",
    ("CAMILLEA", "CAMILLEA"): "Camellia",
    ("PROTEA", "P.CAFFRA"): "Protea caffra",
    ("FAN PALM", "FAN PALM"): "Palm",
    ("BRACHYCHITON", "ACERIFOLIA X POPULNEUS"): "Brachychiton acerifolius x populneus",
}

# Misspelt genus + first epithet word, corrected before any cultivar words
# after them are quoted (`ACER` / `FREMANII CELEBRATION` ->
# `Acer x freemanii 'Celebration'`).
EPITHET_SPELLINGS: dict[tuple[str, str], str] = {
    ("ACER", "FREMANII"): "Acer x freemanii",
    ("ALLOCASUARINA", "CUNNINGHAMI"): "Allocasuarina cunninghamiana",
    ("CALLISTEMON", "SIERBI"): "Callistemon sieberi",
    ("CALLISTEMON", "VIMINALLIS"): "Callistemon viminalis",
    ("CALLITRIS", "COLUMERAUIS"): "Callitris columellaris",
    ("COTONEASTER", "GLAUCOPHYLLA"): "Cotoneaster glaucophyllus",
    ("CUPRESSUS", "FUNABRIS"): "Cupressus funebris",
    ("ERITHRINA", "CAFFRA"): "Erythrina caffra",
    ("EUCALYPTUS", "LEHMANII"): "Eucalyptus lehmannii",
    ("FRAXINUS", "PENNSYLVANNICA"): "Fraxinus pennsylvanica",
    ("FUSCHIA", "MAGELLANICA"): "Fuchsia magellanica",
    ("HAKEA", "BACCULENTA"): "Hakea bucculenta",
    ("JUGLENS", "NIGRA"): "Juglans nigra",
    ("LEUCOPOGAN", "PARVIFLORUS"): "Leucopogon parviflorus",
    ("LIGUSTRUM", "LUCIDEN"): "Ligustrum lucidum",
    ("MELALEUCA", "NESOPHYLIA"): "Melaleuca nesophila",
    ("MELALEUCA", "NESSOPHILA"): "Melaleuca nesophila",
    ("PICEA", "ALBES"): "Picea abies",
    ("PLATANUS", "ACERIFOLIA"): "Platanus x acerifolia",
    ("PODOCARPUS", "ELONGATES"): "Podocarpus elongatus",
    ("SYAGRUS", "ROMANZOSSIANA"): "Syagrus romanzoffiana",
    ("TOONA", "CILLIATA"): "Toona ciliata",
    ("EUONYMUS", "JAPONICA"): "Euonymus japonicus",
}

# Record statuses written where a name goes; they publish as `Unknown`.
NOT_A_NAME = frozenset(
    {
        "natives - mixed", "natives- mixed", "native", "unknown",
        "ornamentals", "ornamentals - mixed", "fruit tree", "conifer",
    }
)

# Words that qualify the epithet and keep the word after them in the name.
RANK_WORDS = frozenset({"spp", "spp.", "subsp", "subsp.", "ssp", "ssp.", "var", "var.", "x"})

# DBH bands, metres -> midpoint.  `> 2.5` is open-topped: its bound plus half
# the 0.5 m width of the bands below it.
DBH_BAND_M: dict[str, float] = {
    "0.0-0.2": 0.1,
    "0.2-0.4": 0.3,
    "0.4-0.6": 0.5,
    "0.6-0.8": 0.7,
    "0.8-1.0": 0.9,
    "1.0-1.5": 1.25,
    "1.5-2.0": 1.75,
    "2.0-2.5": 2.25,
    ">2.5": 2.75,
}
MAX_BAND_PARSE_FAILURES = 0.01


def words(value: str | None) -> list[str]:
    return (value or "").upper().split()


def is_status(genus: list[str], epithet: list[str]) -> bool:
    return " ".join(genus).lower() in NOT_A_NAME or " ".join(epithet).lower() in NOT_A_NAME


def species_of(genus_value: str | None, species_value: str | None) -> str | None:
    """The scientific name, cultivar quoted; None publishes `Unknown`."""
    genus = words(genus_value)
    epithet = words(species_value)
    if not genus or is_status(genus, epithet):
        return None
    key = (" ".join(genus), " ".join(epithet))
    if key in SOURCE_SPELLINGS:
        return normalize_species(SOURCE_SPELLINGS[key])
    # `EUCALYPTUS SPP` / `EUCALYPTUS SPP`, `GREVILLEA` / `SPP`, `CORDYLINE` /
    # `CORDYLINE`: the genus.
    if (
        len(genus) > 1
        or not epithet
        or epithet[0].lower() in {"spp", "spp.", "sp", "sp."}
        or epithet[0] == genus[0]
    ):
        return normalize_species(genus[0].capitalize())
    fixed = EPITHET_SPELLINGS.get((genus[0], epithet[0]))
    name = fixed.split() if fixed else [genus[0].capitalize(), epithet[0].lower()]
    rest = epithet[1:]
    while len(rest) >= 2 and rest[0].lower() in RANK_WORDS:
        rank = rest[0].lower().rstrip(".")
        name += ["subsp." if rank in {"spp", "ssp", "subsp"} else rank, rest[1].lower()]
        rest = rest[2:]
    if rest:
        name.append("'" + " ".join(w.capitalize() for w in rest) + "'")
    return normalize_species(" ".join(name))


class BandReader:
    """Reads the DBH band column, counting the labels it does not know."""

    def __init__(self) -> None:
        self.read = 0
        self.failures: dict[str, int] = {}

    def __call__(self, value: str | None) -> float | None:
        self.read += 1
        text = "".join((value or "").split())
        if not text:
            return None
        mid = DBH_BAND_M.get(text)
        if mid is None:
            self.failures[text] = self.failures.get(text, 0) + 1
        return mid

    def check(self) -> None:
        bad = sum(self.failures.values())
        if not bad:
            return
        share = bad / max(self.read, 1)
        print(
            f"Geelong ingest: {bad} unreadable `dbh` values ({share:.2%}): "
            f"{sorted(self.failures.items(), key=lambda kv: -kv[1])[:10]}",
            file=sys.stderr,
        )
        if share > MAX_BAND_PARSE_FAILURES:
            raise RuntimeError(
                f"Geelong `dbh`: {share:.2%} of rows carry a band label this "
                "ingest does not know; the portal has changed its bands"
            )


def is_empty_site(rec: dict) -> bool:
    return (rec.get("unittype") or "").strip().upper() == "NOTREE" or (
        (rec.get("age") or "").strip().lower() == "stump"
    )


def positive(value: float | None) -> float | None:
    return float(value) if value is not None and value > 0 else None


def planting(value: date | None) -> date | None:
    return date(value.year, 1, 1) if value is not None else None


def download() -> pa.Table:
    response = get_with_retry(DATASET_URL, timeout=600)
    return pq.read_table(io.BytesIO(response.content), columns=COLUMNS)


def transform(raw: pa.Table) -> pa.Table:
    dbh_reader = BandReader()
    rows: dict[int, dict] = {}
    seen: dict[int, tuple] = {}
    empty_sites = missing_id = repeats = 0

    for rec in raw.to_pylist():
        if is_empty_site(rec):
            empty_sites += 1
            continue
        tid = rec.get("tree_id")
        if tid is None:
            missing_id += 1
            continue
        signature = tuple(rec.get(c) for c in COLUMNS)
        if tid in seen:
            if seen[tid] != signature:
                raise RuntimeError(f"Geelong tree_id {tid} repeats with different values")
            repeats += 1
            continue
        seen[tid] = signature
        dbh_m = dbh_reader(rec.get("dbh"))
        rows[tid] = {
            "tree_id": f"gee-{int(tid)}",
            "species": species_of(rec.get("genus"), rec.get("species")),
            "plant_date": planting(rec.get("plant_year")),
            "latitude": rec.get("point_y"),
            "longitude": rec.get("point_x"),
            "diameter_at_breast_height": dbh_m * 100 / 2.54 if dbh_m is not None else None,
            "crown_width_m": rec.get("crown_width"),
            "recorded_height_m": positive(rec.get("height")),
        }

    print(
        f"Geelong ingest: dropped {empty_sites:,} empty sites and stumps, "
        f"{missing_id:,} rows with no tree_id, {repeats:,} repeated identical rows",
        file=sys.stderr,
    )
    dbh_reader.check()

    records = list(rows.values())
    n = len(records)

    def col(name: str, kind: pa.DataType) -> pa.Array:
        return pa.array([r[name] for r in records], type=kind)

    return pa.table(
        {
            "tree_id": col("tree_id", pa.string()),
            "city": pa.array(["AUGEE"] * n, type=pa.string()),
            "species": col("species", pa.string()),
            "plant_date": col("plant_date", pa.date32()),
            "latitude": col("latitude", pa.float64()),
            "longitude": col("longitude", pa.float64()),
            "diameter_at_breast_height": col("diameter_at_breast_height", pa.float64()),
            "crown_width_m": col("crown_width_m", pa.float64()),
            "recorded_height_m": col("recorded_height_m", pa.float64()),
        }
    )


def tree_info() -> pa.Table:
    table = transform(download())
    table = validate_coordinates(table, city="Geelong", city_code="AUGEE")
    table = enforce_tree_schema(table, city="Geelong", data_source="GEELONG_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
