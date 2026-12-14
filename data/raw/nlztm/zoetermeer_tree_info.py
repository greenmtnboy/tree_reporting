#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Zoetermeer's municipal trees: the Gemeente Zoetermeer "Bomen" layer.

Source: layer 0 of the city's own ArcGIS MapServer `Public/Bomen` on
geoportaal.zoetermeer.nl ("De service laat de bomen in de gemeente Zoetermeer
zien. De gegevens van deze service worden wekelijks bijgewerkt": refreshed
weekly), registered on ArcGIS Online as item 08218c748d4246c1ae014ceced3421da
and catalogued on data.overheid.nl as "Bomen"
(https://data.overheid.nl/dataset/bomen), both under CC0.  47,415 rows on
2026-12-09.

**The server sends an incomplete TLS chain**: only its leaf (`CN=gis.zoetermeer.nl`,
which also names geoportaal) and not the issuing "Sectigo Public Server
Authentication CA DV R36".  curl and browsers fetch the intermediate from the
leaf's AIA URL; OpenSSL under requests does not, so every request failed with
`unable to get local issuer certificate` -- on any OS, since it is the chain
and not a cipher or protocol.  The intermediate is registered for this host
in `shared/tls_intermediates.py` (fetched from http://crt.sectigo.com/SectigoPublicServerAuthenticationCADVR36.crt,
chains to the "Sectigo Public Server Authentication Root R46" certifi already
trusts), so `get_json_with_retry` verifies
against certifi plus that one certificate.  Verification stays on and no
trust anchor is added.  Drop it once `openssl s_client -showcerts` shows the
server sending its full chain.

**The geometry is a one-point multipoint** (`{"points": [[x, y]]}`), not a
point, so `esri_point` cannot read it; `point_of` takes the single point.

**Ids are `BMN_GEOVISIA_ID`**, a GUID: non-null and distinct over every row
(2026-12-09), published lower-case without braces as `zoetermeer-{guid}`.
`BMN_ID`, `BMN_BOOMNUMMER` and `OBJECTID` are also distinct, but the GUID is
the register's own object identity, the one a weekly reload keeps.  A row
without one is dropped with a count; `enforce_tree_schema` refuses a repeat.

**Species is `BMN_BOOMSOORT_LAT`**, the scientific name with a quoted cultivar
(`Tilia europaea 'Pallida'`; 561 values).  `parse_name` takes the cultivar
from the first to the last quote (the shared parser stops at the apostrophe
of `'Westhof's Glorie'`, 791 ashes), reads an unquoted capitalised tail as a
cultivar too (`Fraxinus ornus Obelisk`, `Prunus Royal Flame`), keeps a
`var.` pair, and mends the few heads in `HEAD_FIXES` (pear cultivars written
as epithets, `Salix sepulcralis` without its hybrid sign).  The hybrid sign is never written (`Platanus hispanica`, `Tilia
europaea`); the schema's synonym map folds those.  `NTB` ("niet te
benoemen"), `Fruitboom` ("fruit tree") and an empty name publish as Unknown:
208 rows carry no species, 123 of them no other attribute either (no street,
manager or height) -- points in the register all the same, kept as Unknown
trees.  `BMN_BOOMSOORT_NED`, the Dutch name, is not read.

**`BMN_PLANTJAAR` is the planting year** as text (1855-2025, 124 empty),
published as 1 January of it.  The round-year spikes (1975 3,512, 1990
3,360, 1980, 1985) sit beside their neighbours and are a surveyed stock's
estimates, not one stamped default; kept.

**Owner**: `BMN_EIGENAAR` is the municipality on 42,952 rows, empty on 3,719,
and private (499), Leidschendam-Voorburg (180), the water board (57), the
province or NS on a few.  The layer is the trees standing in Zoetermeer that
the city records, whoever owns them, so all are kept; `validate_coordinates`
clips what stands outside the city's territory (292 rows on 2026-12-09,
in the neighbouring towns).

No diameter or crown spread is published.  `BMN_BHR_BOOMHOOGTE` is a height
band (`6 tot 12 m`) and is not published.  `BMN_CONDITIE` is empty on every
row; the register has no stump or vacant-site records.
"""

import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, iter_features
from shared.ingest import (
    UNKNOWN_SPECIES,
    enforce_tree_schema,
    parse_plant_date_year,
    stream_to_table,
    validate_coordinates,
)

HOST = "geoportaal.zoetermeer.nl"
LAYER = FeatureLayer(
    f"https://{HOST}/arcgis/rest/services/Public/Bomen/MapServer/0", timeout=300
)
OUT_FIELDS = "OBJECTID,BMN_GEOVISIA_ID,BMN_BOOMSOORT_LAT,BMN_PLANTJAAR"
ID_PREFIX = "zoetermeer-"


# `BMN_BOOMSOORT_LAT` values that name no taxon: "niet te benoemen" (cannot
# be named) and "fruit tree".
UNIDENTIFIED = frozenset({"ntb", "fruitboom"})
QUOTES = "'‘’`\""
# Heads the parser would misread, one to a few rows each: pear cultivars
# written as epithets ('Oomskinderen' and 'Jodepeer' are old Dutch pears;
# `aciaca` is no pear epithet), and the weeping willow without its hybrid sign
# (321 rows; the synonym map folds the hybrid spelling, not this one).
HEAD_FIXES = {
    "Pyrus oomskinderen": ("Pyrus", "Oomskinderen"),
    "Pyrus jodepeer": ("Pyrus", "Jodepeer"),
    "Pyrus aciaca": ("Pyrus", None),
    "Salix sepulcralis": ("Salix x sepulcralis", None),
}
RANKS = {"var.": "var.", "var": "var.", "subsp.": "subsp.", "ssp.": "subsp.", "f.": "f."}

dropped: Counter[str] = Counter()


def parse_name(raw: str | None) -> tuple[str, str | None]:
    """`(species text, cultivar)` from one `BMN_BOOMSOORT_LAT` value."""
    text = " ".join((raw or "").split())
    if not text or text.lower() in UNIDENTIFIED:
        return UNKNOWN_SPECIES, None
    cultivar = None
    starts = [i for i, ch in enumerate(text) if ch in QUOTES]
    if starts:
        first, last = starts[0], starts[-1]
        inner = text[first + 1 : last] if last > first else text[first + 1 :]
        inner = " ".join(inner.split()).strip(" -")
        if any(c.isalpha() for c in inner):
            cultivar = inner
        text = text[:first].strip()
    if text in HEAD_FIXES:
        head, fixed = HEAD_FIXES[text]
        return head, cultivar or fixed
    words = text.split()
    name = [words[0].capitalize()]
    rest = words[1:]
    while rest:
        word = rest[0]
        if word.lower() in RANKS and len(rest) >= 2:
            name += [RANKS[word.lower()], rest[1].lower()]
            rest = rest[2:]
        elif word == "x" or word.islower():
            name.append(word)
            rest = rest[1:]
        else:
            break
    # A capitalised tail is an unquoted cultivar or trade name.
    if rest and cultivar is None:
        cultivar = " ".join(rest)
    return " ".join(name), cultivar


def point_of(geometry: dict | None) -> tuple[float | None, float | None]:
    """`(latitude, longitude)` of a one-point Esri multipoint."""
    points = (geometry or {}).get("points") or []
    if len(points) != 1:
        if len(points) > 1:
            dropped["multipoint with several points (no single location)"] += 1
        return None, None
    x, y = points[0][:2]
    return float(y), float(x)


def guid(rec: dict) -> str | None:
    value = (rec.get("BMN_GEOVISIA_ID") or "").strip().strip("{}").lower()
    return value or None


def keep(feature: dict) -> bool:
    if guid(feature.get("attributes") or {}) is None:
        dropped["no BMN_GEOVISIA_ID"] += 1
        return False
    return True


def transform(features: list[dict]) -> pa.Table:
    tree_id: list[str] = []
    species: list[str] = []
    cultivar: list[str | None] = []
    plant_date: list[date | None] = []
    latitude: list[float | None] = []
    longitude: list[float | None] = []

    for feature in features:
        rec = feature.get("attributes") or {}
        lat, lon = point_of(feature.get("geometry"))
        name, selection = parse_name(rec.get("BMN_BOOMSOORT_LAT"))
        year = (rec.get("BMN_PLANTJAAR") or "").strip()
        tree_id.append(f"{ID_PREFIX}{guid(rec)}")
        species.append(name)
        cultivar.append(selection)
        plant_date.append(parse_plant_date_year(year or None))
        latitude.append(lat)
        longitude.append(lon)

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["NLZTM"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "cultivar": pa.array(cultivar, type=pa.string()),
        "plant_date": pa.array(plant_date, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array([None] * n, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    pages = iter_features(
        LAYER, out_fields=OUT_FIELDS, return_geometry=True, out_sr=4326
    )
    table = stream_to_table(pages, transform, keep=keep, label="Zoetermeer Bomen")
    if dropped:
        print(
            "Zoetermeer: " + ", ".join(f"{n} {why}" for why, n in dropped.items()),
            file=sys.stderr,
        )
    table = validate_coordinates(table, city="Zoetermeer", city_code="NLZTM")
    table = enforce_tree_schema(
        table, city="Zoetermeer", data_source="ZOETERMEER_OPENDATA"
    )
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
