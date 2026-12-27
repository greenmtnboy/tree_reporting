"""The Flemish heritage register, as a municipality's landmark source.

The Agentschap Onroerend Erfgoed's designation layers on the Flemish
government's public Mercator WFS, whose capabilities state "Gratis open data
licentie Vlaanderen v1.2": the statutory designations under the Flemish
heritage decree, the runbook's first preference, and the Flemish counterpart
of `shared/rce.py`.  Protected monuments, cultural-historical landscapes, and
town and village views are read; the inventories that protect nothing and the
transition zones are not.

* A municipality's rows are selected server-side on `locatie`, which ends each
  address with the municipality in parentheses (`Kerkstraat 1 (Schoten)`); an
  object spanning several lists each, and is every one of theirs.
* Keyed on `aanduid_id`, unique across the layers, as `{prefix}-{id}`.  A row
  with no name or geometry, or an end date already passed, is dropped with a
  count, and a name the set repeats gets its address appended.
* A small municipality can have nothing in a layer (Edegem protects no
  landscape); one with nothing in any of them raises.

Antwerp and Ghent read the same layers through loops of their own.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from datetime import date, datetime

import pyarrow as pa

from shared.ingest import get_json_with_retry
from shared.platforms.wfs import WfsLayer, geojson_to_wkt, iter_wfs_features, parse_wfs_datetime

BASE_URL = "https://www.mercator.vlaanderen.be/raadpleegdienstenmercatorpubliek/wfs"
LAYERS = (
    ("ps:ps_bes_monument", "Protected monument"),
    ("ps:ps_bes_land", "Protected cultural-historical landscape"),
    ("ps:ps_bes_sd_gezicht", "Protected town or village view"),
)
PROPERTIES = ["aanduid_id", "naam", "locatie", "geld_start", "geld_einde", "geom"]

SCHEMA = pa.schema(
    [
        ("landmark_id", pa.string()),
        ("city", pa.string()),
        ("name", pa.string()),
        ("geometry_raw", pa.string()),
        ("category", pa.string()),
        ("address", pa.string()),
        ("designation_date", pa.date32()),
    ]
)


def _filter(municipality: str) -> str:
    return f"locatie LIKE '%({municipality})%'"


def _clean(value) -> str | None:
    return " ".join(str(value).split()) or None if value is not None else None


def _date(value) -> date | None:
    try:
        return date.fromisoformat((_clean(value) or "")[:10])
    except ValueError:
        return None


def landmark_rows(features, city_code: str, municipality: str, category: str, prefix: str, counts: Counter) -> list[dict]:
    """One layer's features as landmark rows."""
    suffix = re.compile(rf"\s*\({re.escape(municipality)}\)\s*$")
    rows = []
    for feature in features:
        props = feature.get("properties") or {}
        key, name = props.get("aanduid_id"), _clean(props.get("naam"))
        wkt = geojson_to_wkt(feature.get("geometry"))
        if key is None or name is None or wkt is None:
            counts["no id, name or geometry"] += 1
            continue
        ends = _date(props.get("geld_einde"))
        if ends is not None and ends <= date.today():
            counts["designation ended"] += 1
            continue
        rows.append(
            {
                "landmark_id": f"{prefix}-{int(key)}",
                "city": city_code,
                "name": name,
                "geometry_raw": wkt,
                "category": category,
                "address": suffix.sub("", _clean(props.get("locatie")) or "") or None,
                "designation_date": _date(props.get("geld_start")),
            }
        )
    return rows


def protected_heritage(city_code: str, municipality: str, prefix: str) -> pa.Table:
    counts: Counter = Counter()
    by_id: dict[str, dict] = {}
    for type_name, category in LAYERS:
        layer = WfsLayer(BASE_URL, type_name, timeout=300)
        for page in iter_wfs_features(
            layer, sort_by="aanduid_id", properties=PROPERTIES, cql_filter=_filter(municipality)
        ):
            for row in landmark_rows(page, city_code, municipality, category, prefix, counts):
                by_id.setdefault(row["landmark_id"], row)
    rows = list(by_id.values())
    if not rows:
        raise RuntimeError(f"{municipality}: the heritage register returned no designation")
    repeats = Counter(row["name"] for row in rows)
    for row in rows:
        if repeats[row["name"]] > 1 and row["address"]:
            row["name"] = f"{row['name']}, {row['address']}"
    kept = Counter(row["category"] for row in rows)
    print(f"{municipality} landmarks: {len(rows)} kept ({dict(kept)}); dropped {dict(counts)}", file=sys.stderr)
    return pa.Table.from_pylist(rows, schema=SCHEMA)


def register_modified_at(municipality: str, timeout: int = 120) -> datetime:
    """The latest designation in force in the municipality.  The layers carry
    no edit date, so a repeal waits for the next new designation."""
    stamps = []
    for type_name, _ in LAYERS:
        layer = WfsLayer(BASE_URL, type_name, timeout=timeout)
        payload = get_json_with_retry(
            layer.base_url,
            params=layer.params(
                count=1, sortBy="geld_start D", propertyName="geld_start",
                cql_filter=f"{_filter(municipality)} AND geld_start IS NOT NULL",
            ),
            timeout=layer.timeout,
        )
        for feature in payload.get("features") or []:
            stamp = parse_wfs_datetime((feature.get("properties") or {}).get("geld_start"))
            if stamp is not None:
                stamps.append(stamp)
    if not stamps:
        raise RuntimeError(f"{municipality}: the heritage register returned no dated designation")
    return max(stamps)
