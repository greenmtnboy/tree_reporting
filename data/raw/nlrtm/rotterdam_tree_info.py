#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Rotterdam's municipal trees: Gemeente Rotterdam's "Bomen" register.

Source: the WFS feature type `ms:obs_bmn_alg` ("bomen algemeen", all trees)
on the city's MapServer, ows.gis.rotterdam.nl, catalogued on data.overheid.nl
as "Bomen Rotterdam" (https://data.overheid.nl/dataset/6098-bomen-rotterdam,
synced from the national georegister) under the Public Domain Mark 1.0; the
service's capabilities state no access constraints.  199,314 rows on
2026-12-09, the city's managed trees from Hoek van Holland and Rozenburg to
Nesselande.

**The service is MapServer, so GML only.**  JSON output is refused; pages are
read with `count` + `startIndex` over `sortBy=ID` and the members parsed with
a regex over each page (the members are flat: one `ms:` element per column
and one `gml:pos`, which in EPSG:4326 reads latitude first).  **The bytes are
Windows-1252, whatever the header says**: the hybrid sign arrives as the
single byte 0xD7 (42k species values), so a page is decoded as cp1252 and its
entities (`&#39;`, `&gt;`) unescaped.

**`ID` is the key** (`rotterdam-{ID}`): non-null and distinct over every row,
sparse over 18..546,724, and the member's own `gml:id`.  A row without one
is dropped with a count; `enforce_tree_schema` refuses a repeat.

**Species is `BOOMSORTIMENT`**, the scientific name in capitals (872 values):
`PLATANUS × HISPANICA`, `PYRUS CALLERYANA 'CHANTICLEER'`, and, for a cultivar
sold under a trade name, the trade name unquoted and the registered cultivar
in brackets (`ZELKOVA SERRATA GREEN VASE ('FLEKOVA')`, `ULMUS LUTECE
('NANGUEN')`), sometimes cut off at the column's width (`FRAXINUS ORNUS
OBELISK ('PAUS JOHANNES PAULUS I`).  `parse_name` keeps the genus, a hybrid
sign, the epithet and a `subsp.`/`var.` pair, takes the cultivar from the
quotes, and drops the trade name between them.  `ASSORTIMENT ONBEKEND`
("assortment unknown"), `CONIFEREN` ("conifers"), `OVERIG` ("other") and
`NIET (REGULIER) INBOETEN` ("do not replant") publish as Unknown.  The Dutch
name (`BOOMSORTIMENT_NEDERLANDS`) is not read.

**`DIAMETER` is the trunk diameter in metres** as text (`.25`, `1.25`;
median 0.25, 809 empty), converted to inches; the schema nulls zero.
**`KROONOMVANG` is the crown spread in whole metres** (1-30), published as
`crown_width_m`.  **`AANLEGJAAR` is the planting year** (1800-2027),
published as 1 January of it; `9999` and `2095` are nulled by the schema as
dates in the future.  `HOOGTE` is a height band and is not published.

Dead trees (`CONDITIE` Dood, 1,566) are trees and stay.  The register holds
no empty sites or stumps.  `BOOMSTATUS` marks 4,058 trees as monumental,
dendrologically unique, memorial or gift trees; it is not mapped here.
"""

import html
import re
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    UNKNOWN_SPECIES,
    enforce_tree_schema,
    get_with_retry,
    parse_plant_date_year,
    stream_to_table,
    validate_coordinates,
)

WFS_URL = (
    "https://ows.gis.rotterdam.nl/cgi-bin/mapserv.exe"
    "?map=d:%5Cgwr%5Cwebdata%5Cmapserver%5Cmap%5Cbbdwh_pub.map"
)
TYPENAME = "ms:obs_bmn_alg"
PAGE = 25_000
COLUMNS = ("ID", "BOOMSORTIMENT", "DIAMETER", "KROONOMVANG", "AANLEGJAAR")
ID_PREFIX = "rotterdam-"

MEMBER = re.compile(r"<ms:obs_bmn_alg\b[^>]*>(.*?)</ms:obs_bmn_alg>", re.S)
FIELD = re.compile(r"<ms:(\w+)>(.*?)</ms:\1>", re.S)
POS = re.compile(r"<gml:pos>\s*([-\d.]+)\s+([-\d.]+)\s*</gml:pos>")

# `BOOMSORTIMENT` values that name no taxon.
UNIDENTIFIED = frozenset(
    {"assortiment onbekend", "coniferen", "overig", "niet (regulier) inboeten"}
)
RANKS = {"subsp.": "subsp.", "subsp": "subsp.", "ssp.": "subsp.", "var.": "var.", "var": "var."}
HYBRID = {"×", "x"}
# Epithets cut short to fit the column: `PTEROCARYA RHOI. KYOTO CONVENTION`,
# `HIBISCUS SYR. PURPLE PILLAR`.
EPITHET_ABBREVIATIONS = {"rhoi.": "rhoifolia", "syr.": "syriacus"}
QUOTE = "'"

dropped: Counter[str] = Counter()


def parse_name(raw: str | None) -> tuple[str | None, str | None]:
    """`(species text, cultivar)` from one `BOOMSORTIMENT` value."""
    text = " ".join((raw or "").split())
    if not text:
        return None, None
    if text.lower() in UNIDENTIFIED:
        return UNKNOWN_SPECIES, None
    cultivar = None
    head = text
    if QUOTE in text:
        # `('` opens the registered cultivar after a trade name; a bare quote
        # elsewhere can be part of the trade name (`MALUS POM'ZAI
        # ('COURTABRI')`).
        first = text.index("('") + 1 if "('" in text else text.index(QUOTE)
        head = text[:first]
        inner = text[first + 1 :]
        if QUOTE in inner:
            inner = inner[: inner.index(QUOTE)]
        inner = " ".join(inner.split()).strip(" -()")
        if inner and any(c.isalpha() for c in inner):
            cultivar = inner.title()
    # A word carrying a quote before the cultivar is part of a trade name.
    words = [w for w in head.replace("(", " ").split() if QUOTE not in w]
    name: list[str] = []
    if words:
        name.append(words[0].capitalize())
        rest = words[1:]
        if rest and rest[0].lower() in HYBRID:
            name.append("x")
            rest = rest[1:]
        if rest:
            epithet = rest[0].lower()
            name.append(EPITHET_ABBREVIATIONS.get(epithet, epithet))
            rest = rest[1:]
            if len(rest) >= 2 and rest[0].lower() in RANKS:
                name += [RANKS[rest[0].lower()], rest[1].lower()]
                rest = rest[2:]
        # What is left before the quote is a trade name; without a quote it
        # is an unquoted cultivar.
        if rest and cultivar is None:
            cultivar = " ".join(rest).title()
    return " ".join(name) or None, cultivar


def metres_to_inches(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return float(value) * 100 / 2.54
    except ValueError:
        dropped["unreadable DIAMETER (published null)"] += 1
        return None


def crown(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        dropped["unreadable KROONOMVANG (published null)"] += 1
        return None


def parse_page(text: str) -> list[dict]:
    rows = []
    for member in MEMBER.finditer(text):
        body = member.group(1)
        rec = {k: html.unescape(v).strip() for k, v in FIELD.findall(body) if k in COLUMNS}
        pos = POS.search(body)
        rec["lat"], rec["lon"] = (float(pos.group(1)), float(pos.group(2))) if pos else (None, None)
        rows.append(rec)
    return rows


def iter_pages():
    start = 0
    while True:
        response = get_with_retry(
            WFS_URL,
            params={
                "service": "WFS",
                "version": "2.0.0",
                "request": "GetFeature",
                "typenames": TYPENAME,
                "srsName": "urn:ogc:def:crs:EPSG::4326",
                "sortBy": "ID",
                "count": str(PAGE),
                "startIndex": str(start),
            },
            timeout=600,
        )
        text = response.content.decode("cp1252", errors="replace")
        if "ExceptionReport" in text[:2000]:
            raise RuntimeError(f"Rotterdam WFS refused page {start}: {text[:500]}")
        rows = parse_page(text)
        if rows:
            yield rows
        if len(rows) < PAGE:
            return
        start += len(rows)


def keep(rec: dict) -> bool:
    if not rec.get("ID", "").isdigit():
        dropped["no ID"] += 1
        return False
    return True


def transform(rows: list[dict]) -> pa.Table:
    tree_id, species, cultivar, plant_date = [], [], [], []
    latitude, longitude, dbh, crown_width = [], [], [], []
    for rec in rows:
        name, selection = parse_name(rec.get("BOOMSORTIMENT"))
        tree_id.append(f"{ID_PREFIX}{int(rec['ID'])}")
        species.append(name)
        cultivar.append(selection)
        plant_date.append(parse_plant_date_year(rec.get("AANLEGJAAR") or None))
        latitude.append(rec["lat"])
        longitude.append(rec["lon"])
        dbh.append(metres_to_inches(rec.get("DIAMETER")))
        crown_width.append(crown(rec.get("KROONOMVANG")))
    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["NLRTM"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "cultivar": pa.array(cultivar, type=pa.string()),
        "plant_date": pa.array(plant_date, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
        "crown_width_m": pa.array(crown_width, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_pages(), transform, keep=keep, label="Rotterdam Bomen")
    if dropped:
        print(
            "Rotterdam: " + ", ".join(f"{n} {why}" for why, n in dropped.items()),
            file=sys.stderr,
        )
    table = validate_coordinates(table, city="Rotterdam", city_code="NLRTM")
    table = enforce_tree_schema(table, city="Rotterdam", data_source="ROTTERDAM_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
