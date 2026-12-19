"""OpenStreetMap historic sites, a US town's landmarks when the National Register has none.

Some of the small towns carved out of the county cities (Belleair Beach,
Treasure Island, ...) have no National Register listing anywhere in their box,
so their register-only landmark table was empty and their freshness probe had
nothing to stamp.  For those towns, named `historic=*` and `heritage=*` nodes and ways inside the
town's boundary polygon (memorials, monuments, historic buildings, markers) are
the landmarks instead.

Overpass is never called at refresh time (docs/LANDMARKS.md, source 3):
`tools/osm_landmarks_extract.py CODE ...` writes the rows here and uploads them
as `staging/{code}_landmarks_staging.parquet`.  The town's ingest reads that
object only when the register returns nothing, and its probe stamps the
object's publication time (`shared.nrhp`, `osm_fallback=True`).  A town OSM
also maps nothing in publishes an empty table.  OpenStreetMap data is ODbL.
"""

from __future__ import annotations

import pyarrow as pa

from shared.boundary import city_boundary
from shared.ingest import CITY_BOUNDS, OVERPASS_HEADERS, make_point_wkt, post_json_with_retry
from shared.osm import OVERPASS_URL

OSM_TYPE = "OpenStreetMap historic site"

# The NRHP town table's columns (shared.nrhp.national_register_table), so a
# town's published parquet has one schema whichever source filled it.
SCHEMA = pa.schema(
    [
        ("landmark_id", pa.string()),
        ("name", pa.string()),
        ("city", pa.string()),
        ("geometry_raw", pa.string()),
        ("address", pa.string()),
        ("lm_type", pa.string()),
        ("register_number", pa.string()),
        ("year_designated", pa.int64()),
    ]
)


def staging_name(city_code: str) -> str:
    return f"{city_code.lower()}_landmarks_staging.parquet"


def overpass_query(city_code: str) -> str:
    lat_min, lat_max, lon_min, lon_max = CITY_BOUNDS[city_code]
    bbox = f"{lat_min},{lon_min},{lat_max},{lon_max}"
    return f"""
[out:json][timeout:180];
(
  node["historic"]["name"]({bbox});
  way["historic"]["name"]({bbox});
  node["heritage"]["name"]({bbox});
  way["heritage"]["name"]({bbox});
);
out center tags;
"""


def address(tags: dict) -> str | None:
    street = " ".join(p for p in (tags.get("addr:housenumber"), tags.get("addr:street")) if p)
    return street or None


def landmark_table(city_code: str, prefix: str, elements: list[dict]) -> pa.Table:
    """Rows for the elements standing inside the town's polygon."""
    boundary = city_boundary(city_code)
    if boundary is None:
        raise RuntimeError(f"{city_code} has no boundary polygon to cut OpenStreetMap with")
    rows: dict[str, list] = {field.name: [] for field in SCHEMA}
    seen: set[str] = set()
    for el in elements:
        tags = el.get("tags") or {}
        name = " ".join(str(tags.get("name") or "").split())
        if el.get("type") == "node":
            lat, lon = el.get("lat"), el.get("lon")
        else:
            center = el.get("center") or {}
            lat, lon = center.get("lat"), center.get("lon")
        key = f"{el.get('type', '')[:1]}{el.get('id')}"
        if not name or lat is None or lon is None or key in seen:
            continue
        if not boundary.contains(lat, lon):
            continue
        seen.add(key)
        rows["landmark_id"].append(f"{prefix}-osm-{key}")
        rows["name"].append(name)
        rows["city"].append(city_code)
        rows["geometry_raw"].append(make_point_wkt(lon, lat))
        rows["address"].append(address(tags))
        rows["lm_type"].append(OSM_TYPE)
        rows["register_number"].append(None)
        rows["year_designated"].append(None)
    return pa.table(rows, schema=SCHEMA)


def fetch_landmarks(city_code: str, prefix: str) -> pa.Table:
    payload = post_json_with_retry(
        OVERPASS_URL, data={"data": overpass_query(city_code)}, timeout=240, headers=OVERPASS_HEADERS
    )
    return landmark_table(city_code, prefix, payload.get("elements") or [])


def staged_landmarks(city_code: str) -> pa.Table:
    """The town's staged OSM rows, or an empty table when none were staged."""
    import io

    import pyarrow.parquet as pq
    import requests

    from shared.ingest import staging_url

    response = requests.get(staging_url(staging_name(city_code)), headers=OVERPASS_HEADERS, timeout=60)
    if response.status_code == 404:
        return SCHEMA.empty_table()
    response.raise_for_status()
    return pq.read_table(io.BytesIO(response.content)).select(SCHEMA.names).cast(SCHEMA)
