"""The Ruhr's listed monuments, as a city's landmark source.

The Regionalverband Ruhr (RVR) collects the municipal monument lists
(Denkmallisten, kept by each town's Untere Denkmalbehörde under the NRW
heritage act) into one INSPIRE Protected Sites service,
`geodaten.metropoleruhr.de/inspire/schutzgebiete/metropoleruhr` (MapServer
WFS), catalogued on opendata.ruhr as "Schutzgebiete der Metropole Ruhr -
Denkmäler punkthaft - unclustered" (Geoportal Ruhr record
2aa51c54-209d-49d1-912f-2372485d39a7) under Datenlizenz Deutschland – Zero –
Version 2.0 ("Quelle: © Regionalverband Ruhr").  A statutory designation
register, the runbook's first preference for a landmark source.

* **`denkmal_point_unclustered`**, one point per listed monument: 3,846 rows
  when this was written, from the towns that have sent theirs (Dortmund
  1,518, Bochum 1,399, Wesel 148, ...; not Duisburg or Essen).  The polygon
  layer is a different set of towns and is not read.
* Rows are selected by `gemeinde` (the town's name, `GEMEINDE` below) and
  kept when they stand inside the city's boundary polygon.  The points are
  ETRS89 / UTM 32N, converted with `shared/utm.py`.
* Keyed on `inspire_id` (`DE_05913000_A0285_DL-1`: the municipality key, the
  list -- A buildings, B archaeological sites, C movable monuments, D
  protected areas -- and the number), published as
  `{prefix}-dl-05913000-a0285-dl-1`.  11 ids repeat on two points; the
  first is kept.
* `bezeichnun` is the monument's name as the list writes it, often with its
  address (`Wohnhaus Adlerstraße Adlerstraße 88`); a row without one is
  dropped with a count.  `kategorie` is the list (1000 Baudenkmal, 2000
  Bodendenkmal, 3000 bewegliches Denkmal, 4000 Denkmalbereich), published as
  `category`; `datum`, the day it was entered in the list, as
  `designation_date`; the list number as `register_number`.

`register_modified_at` is the freshness half: the newest `datum` among the
town's rows.  A monument added to the list moves it; a removal or a renamed
entry does not, and reaches the map at the next addition.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from datetime import date, datetime, timezone

import pyarrow as pa

from shared.boundary import city_boundary
from shared.ingest import get_json_with_retry, make_point_wkt
from shared.utm import utm32_to_wgs84_checked

RVR_WFS = "https://geodaten.metropoleruhr.de/inspire/schutzgebiete/metropoleruhr"
LAYER = "denkmal_point_unclustered"

# The register's `gemeinde` for each city that reads it.
GEMEINDE = {
    "DEDTM": "Dortmund",
    "DEWES": "Wesel",
}

CATEGORIES = {
    "1000": "Baudenkmal",
    "2000": "Bodendenkmal",
    "3000": "Bewegliches Denkmal",
    "4000": "Denkmalbereich",
}

# The Metropole Ruhr in UTM 32N, padded: tells metres from degrees.
EASTING_RANGE = (280_000.0, 470_000.0)
NORTHING_RANGE = (5_650_000.0, 5_780_000.0)

SCHEMA = pa.schema(
    [
        ("landmark_id", pa.string()),
        ("name", pa.string()),
        ("city", pa.string()),
        ("geometry_raw", pa.string()),
        ("category", pa.string()),
        ("register_number", pa.string()),
        ("designation_date", pa.date32()),
    ]
)

_LIST_NUMBER = re.compile(r"_([A-D])0*(\d+)_DL-\d+$", re.IGNORECASE)


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def register_features(timeout: int = 180) -> list[dict]:
    """Every point of the register: one request (~1.5 MB)."""
    payload = get_json_with_retry(
        RVR_WFS,
        params={
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typeNames": LAYER,
            "outputFormat": "geojson",
        },
        timeout=timeout,
    )
    features = payload.get("features")
    if not isinstance(features, list) or not features:
        raise RuntimeError(f"RVR {LAYER}: the register came back empty")
    return features


def _town_rows(city_code: str, features: list[dict]) -> list[dict]:
    town = GEMEINDE[city_code]
    rows = [f for f in features if clean((f.get("properties") or {}).get("gemeinde")) == town]
    if not rows:
        raise RuntimeError(f"RVR {LAYER}: no monument names {town!r} as its gemeinde")
    return rows


def _designation_date(value) -> date | None:
    text = clean(value)
    if text is None:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def register_number(inspire_id: str) -> str | None:
    """`DE_05913000_A0285_DL-1` -> `A 285`, the list and its number."""
    match = _LIST_NUMBER.search(inspire_id)
    return f"{match.group(1).upper()} {match.group(2)}" if match else None


def monuments_table(city_code: str, prefix: str, features: list[dict] | None = None) -> pa.Table:
    """The city's listed monuments inside its boundary."""
    boundary = city_boundary(city_code)
    if boundary is None:
        raise RuntimeError(f"{city_code} has no boundary polygon to cut the RVR register with")
    rows: dict[str, list] = {field.name: [] for field in SCHEMA}
    seen: set[str] = set()
    dropped: Counter = Counter()
    for feature in _town_rows(city_code, features if features is not None else register_features()):
        props = feature.get("properties") or {}
        inspire_id = clean(props.get("inspire_id"))
        name = clean(props.get("bezeichnun"))
        geometry = feature.get("geometry") or {}
        coords = geometry.get("coordinates") or []
        if inspire_id is None:
            dropped["no id"] += 1
            continue
        if inspire_id in seen:
            dropped["repeated id"] += 1
            continue
        if name is None:
            dropped["no name"] += 1
            continue
        if geometry.get("type") != "Point" or len(coords) < 2:
            dropped["no point"] += 1
            continue
        lat, lon = utm32_to_wgs84_checked(
            float(coords[0]), float(coords[1]),
            easting_range=EASTING_RANGE, northing_range=NORTHING_RANGE, label=f"RVR {city_code}",
        )
        if not boundary.contains(lat, lon):
            dropped["outside the boundary"] += 1
            continue
        seen.add(inspire_id)
        rows["landmark_id"].append(f"{prefix}-{inspire_id.lower().replace('_', '-')}")
        rows["name"].append(name)
        rows["city"].append(city_code)
        rows["geometry_raw"].append(make_point_wkt(lon, lat))
        rows["category"].append(CATEGORIES.get(clean(props.get("kategorie")) or ""))
        rows["register_number"].append(register_number(inspire_id))
        rows["designation_date"].append(_designation_date(props.get("datum")))
    print(
        f"RVR monuments {city_code}: {len(seen)} kept"
        + (f"; dropped {dict(dropped)}" if dropped else ""),
        file=sys.stderr,
    )
    return pa.table(rows, schema=SCHEMA)


def register_modified_at(city_code: str, timeout: int = 180) -> datetime:
    """The newest entry date among the city's monuments."""
    dates = [
        d
        for d in (
            _designation_date((f.get("properties") or {}).get("datum"))
            for f in _town_rows(city_code, register_features(timeout))
        )
        if d is not None
    ]
    if not dates:
        raise RuntimeError(f"RVR {LAYER}: no entry date on any {GEMEINDE[city_code]} monument")
    return datetime.combine(max(dates), datetime.min.time(), tzinfo=timezone.utc)
