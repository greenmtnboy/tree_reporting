#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Münster's tree register (Digitales Baumkataster), from the city's WFS.

Source: GovData "Digitales Baumkataster Münster"
(`digitales-baumkataster-munster`), published by the Stadt Münster under
Datenlizenz Deutschland – Namensnennung – Version 2.0.  The download is the
city's MapServer WFS, `odgruen_serv`, feature type `Baeume`, read whole as
CSV (~2 MB) and checked against a `resultType=hits` count, so a truncated
answer raises.  The city's street trees: **43,114 rows** when this was
written (2026-12-27).

**Three columns, and nothing else.**  `WKT` is a WGS84 point
(`POINT (lon lat)`), `str_schl` a street key, and `baumgruppe` the tree's
**genus**, not its species (`Tilia` 10,279, `Quercus` 8,199, `Acer` 5,324).
There is no id, no species, no trunk, height, crown or date, so `species`
is the genus and every measurement is null.

**Keyed on position** (`coordinate_tree_id`): there is no id; no two rows
shared a point when this was written, and any that come to are dropped
(`drop_stacked_coordinates`).

**Values that are not a genus.**  `Baumgruppe` (412) is a point for a group
of trees, and `Standort` (227), `Leerer Standort` (2) and `Leerer` (3) an
empty site: all are dropped.  `Baum Amt62` (2,832) is a tree kept by office
62, its genus unrecorded, and publishes as `Unknown`, as do `Unbekannt` (3)
and a blank (103).  `Malus-Hybride` is Malus; `Catalpha` and `Cladrastris`
are folded onto their genus by SPECIES_MISSPELLINGS.
"""

import csv
import io
import re
import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    coordinate_tree_id,
    drop_stacked_coordinates,
    enforce_tree_schema,
    get_with_retry,
    validate_coordinates,
)

WFS_URL = "https://geo.stadt-muenster.de/mapserv/odgruen_serv"
TYPE_NAME = "Baeume"
ID_PREFIX = "muenster"
LABEL = "Münster OpenData"
TIMEOUT = 300
FIELDS = ("WKT", "baumgruppe")

# A point for a group of trees, or an empty site: not a tree.
NOT_A_TREE = frozenset({"baumgruppe", "standort", "leerer standort", "leerer"})
# A tree whose genus is not recorded.
UNNAMED = frozenset({"", "unbekannt", "baum amt62"})
GENUS_ALIASES = {"Malus-Hybride": "Malus"}

_POINT = re.compile(r"^POINT\s*\(\s*(-?[\d.]+)\s+(-?[\d.]+)\s*\)$")


def _params(**extra) -> dict[str, str]:
    return {"SERVICE": "WFS", "VERSION": "1.1.0", "REQUEST": "GetFeature", "TYPENAME": TYPE_NAME, **extra}


def feature_count() -> int:
    text = get_with_retry(WFS_URL, params=_params(RESULTTYPE="hits"), timeout=TIMEOUT).text
    match = re.search(r'numberOfFeatures="(\d+)"', text)
    if not match:
        raise RuntimeError("Münster WFS: resultType=hits returned no numberOfFeatures")
    return int(match.group(1))


def fetch_rows() -> list[dict]:
    expected = feature_count()
    response = get_with_retry(WFS_URL, params=_params(OUTPUTFORMAT="csv"), timeout=TIMEOUT)
    text = response.content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise RuntimeError("Münster WFS: the layer came back empty")
    missing = set(FIELDS) - set(rows[0])
    if missing:
        raise RuntimeError(f"Münster WFS: the layer is missing field(s) {sorted(missing)}")
    if len(rows) != expected:
        raise RuntimeError(
            f"Münster WFS: {len(rows)} rows returned of {expected} matched; the server truncated the response"
        )
    print(f"Münster WFS: {len(rows)} rows", file=sys.stderr)
    return rows


def parse_point(wkt: str | None) -> tuple[float, float] | None:
    match = _POINT.match((wkt or "").strip())
    if not match:
        return None
    return float(match.group(1)), float(match.group(2))


def parse_genus(value: str | None) -> str | None:
    text = " ".join((value or "").split())
    if text.lower() in UNNAMED:
        return None
    return GENUS_ALIASES.get(text, text)


def transform(rows: list[dict]) -> pa.Table:
    columns: dict[str, list] = {k: [] for k in ("tree_id", "species", "latitude", "longitude")}
    dropped = {"not_a_tree": 0, "no_point": 0}
    for row in rows:
        genus = " ".join((row.get("baumgruppe") or "").split())
        if genus.lower() in NOT_A_TREE:
            dropped["not_a_tree"] += 1
            continue
        position = parse_point(row.get("WKT"))
        if position is None:
            dropped["no_point"] += 1
            continue
        lon, lat = position
        columns["tree_id"].append(coordinate_tree_id(ID_PREFIX, lon, lat))
        columns["species"].append(parse_genus(genus))
        columns["latitude"].append(lat)
        columns["longitude"].append(lon)
    print(
        f"{LABEL}: dropped {dropped['not_a_tree']} group or empty-site row(s) and "
        f"{dropped['no_point']} with no point",
        file=sys.stderr,
    )
    n = len(columns["tree_id"])
    return pa.table(
        {
            "tree_id": pa.array(columns["tree_id"], type=pa.string()),
            "city": pa.array(["DEMST"] * n, type=pa.string()),
            "species": pa.array(columns["species"], type=pa.string()),
            "plant_date": pa.nulls(n, type=pa.date32()),
            "latitude": pa.array(columns["latitude"], type=pa.float64()),
            "longitude": pa.array(columns["longitude"], type=pa.float64()),
            "diameter_at_breast_height": pa.nulls(n, type=pa.float64()),
        }
    )


def tree_info() -> pa.Table:
    table = transform(fetch_rows())
    table = drop_stacked_coordinates(table, label=LABEL, identical=("species",))
    table = validate_coordinates(table, city="Münster", city_code="DEMST")
    table = enforce_tree_schema(table, city="Münster", data_source="MUENSTER_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
