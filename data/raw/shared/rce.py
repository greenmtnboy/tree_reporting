"""The Dutch national monument register, as a city's landmark source.

The rijksmonumenten kept by the Rijksdienst voor het Cultureel Erfgoed (RCE),
read from its INSPIRE Protected Sites service on PDOK
(`service.pdok.nl/rce/ps-ch/wfs/v1_0`, layers `rce_inspire_polygons` and
`rce_inspire_points`), whose capabilities state CC BY 4.0: the statutory
designation register, the runbook's first preference for a landmark source,
and the Dutch counterpart of `shared/nrhp.py`.

* The monument number is the last segment of `ciCitation`
  (`https://monumentenregister.cultureelerfgoed.nl/monumenten/14636`).  A
  monument with parts has one point per part (`16237.00`, `16237.01`), and
  rows are grouped by number; the polygon is used where the register draws
  one, the first point otherwise.
* The service is national and carries no municipality, so features are read
  inside `CITY_BOUNDS[code]` and kept when they fall inside the municipality
  (PDOK `bestuurlijkegebieden` `Gemeentegebied`, Kadaster, by its `GM` code).
  The register's protected townscapes (`nlps-stadsendorpsgezichten`) and
  world heritage areas are areas, not monuments, and are skipped.
* **Only monuments the register names publish.**  RCE's `text` is the
  monument's name where it has one (`Evoluon`, `H. Lambertuskerk`); empty,
  `-` and bare building types (`Woonhuis`, `Kantoor`) are dropped with a
  count, and a name several monuments share gets its number appended.

Keyed `{prefix}-rm-{number}`, with `category` "Rijksmonument" and the number
as `register_number`.  Eindhoven and Groningen read the same layers through
loops of their own, merged with their municipal registers.
"""

from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

import pyarrow as pa

from shared.ingest import CITY_BOUNDS, get_json_with_retry, get_with_retry
from shared.platforms.wfs import geojson_to_wkt

RCE_WFS = "https://service.pdok.nl/rce/ps-ch/wfs/v1_0"
RCE_LAYERS = ("ps-ch:rce_inspire_polygons", "ps-ch:rce_inspire_points")
RCE_NAMESPACE = "nlps-rijksmonumenten"
BOUNDARY_WFS = "https://service.pdok.nl/kadaster/bestuurlijkegebieden/wfs/v1_0"
# The service answers at most 1,000 features a request, whatever `count` asks
# for (a `count=10000` read of Amsterdam's box returned exactly 1,000 of its
# 7,967 points), refuses a `startIndex` past 50,000, and can return a page a
# feature or two short of `count` in the middle of a box.  So a box is read by
# `startIndex` until the `resultType=hits` total is covered, never until a
# short page.
PAGE = 1000
MAX_START = 50_000

NATIONAL_CATEGORY = "Rijksmonument"
# A label that only says what kind of building it is.
GENERIC_NAMES = frozenset(
    {"-", "kantoor", "woonhuis", "woning", "woningen", "boerderij", "pand", "villa",
     "schuur", "huis", "winkel", "fabriek", "school", "kerk", "kapel", "toren",
     "poort", "hek", "complex", "monument", "bedrijfspand", "herenhuis",
     "gemeenschapshuis"}
)


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split()).strip(" ;,")
    return text or None


def polygons_of(geometry: dict | None) -> list:
    if not geometry:
        return []
    if geometry.get("type") == "Polygon":
        return [geometry["coordinates"]]
    if geometry.get("type") == "MultiPolygon":
        return list(geometry["coordinates"])
    return []


def shape_of(polygons: list) -> dict:
    if len(polygons) == 1:
        return {"type": "Polygon", "coordinates": polygons[0]}
    return {"type": "MultiPolygon", "coordinates": polygons}


def usable_name(text: str | None) -> str | None:
    text = clean(text)
    if text is None or text.lower() in GENERIC_NAMES:
        return None
    # `t Withuis`: the article 't with its apostrophe lost.
    if text.startswith("t "):
        return "'" + text
    if text.startswith("'t "):
        return text
    return text[0].upper() + text[1:]


def _in_ring(lon: float, lat: float, ring: list) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def in_polygons(lon: float, lat: float, polygons: list) -> bool:
    return any(
        _in_ring(lon, lat, poly[0]) and not any(_in_ring(lon, lat, hole) for hole in poly[1:])
        for poly in polygons
    )


def municipality_polygons(gm_code: str) -> list:
    payload = get_json_with_retry(
        BOUNDARY_WFS,
        params={
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typeNames": "bestuurlijkegebieden:Gemeentegebied",
            "outputFormat": "application/json",
            "srsName": "EPSG:4326",
            "filter": (
                "<Filter><PropertyIsEqualTo><ValueReference>identificatie</ValueReference>"
                f"<Literal>{gm_code}</Literal></PropertyIsEqualTo></Filter>"
            ),
        },
        timeout=120,
    )
    polygons = [p for f in payload.get("features") or [] for p in polygons_of(f.get("geometry"))]
    if not polygons:
        raise RuntimeError(f"PDOK bestuurlijkegebieden: no boundary for {gm_code}")
    return polygons


def _bbox(city_code: str) -> str:
    lat0, lat1, lon0, lon1 = CITY_BOUNDS[city_code]
    return box_param((lat0, lon0, lat1, lon1))


def box_param(box: tuple[float, float, float, float]) -> str:
    """(lat0, lon0, lat1, lon1) as the WFS `bbox` parameter."""
    lat0, lon0, lat1, lon1 = box
    return f"{lat0},{lon0},{lat1},{lon1},urn:ogc:def:crs:EPSG::4326"


def _number_matched(bbox: str, layer: str) -> int:
    response = get_with_retry(
        RCE_WFS,
        params={
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typeNames": layer,
            "resultType": "hits",
            "bbox": bbox,
        },
        timeout=60,
    )
    match = re.search(r'numberMatched="(\d+)"', response.text)
    if match is None:
        raise RuntimeError(f"PDOK RCE {layer}: no numberMatched in the hits answer")
    return int(match.group(1))


def rce_features(city_code: str, layer: str) -> list[dict]:
    """Every feature of *layer* inside the city's box."""
    lat0, lat1, lon0, lon1 = CITY_BOUNDS[city_code]
    return rce_box_features(layer, (lat0, lon0, lat1, lon1))


def rce_box_features(layer: str, box: tuple[float, float, float, float]) -> list[dict]:
    """Every feature of *layer* inside (lat0, lon0, lat1, lon1), a page at a time."""
    bbox = box_param(box)
    total = _number_matched(bbox, layer)
    if total > MAX_START:
        raise RuntimeError(f"PDOK RCE {layer}: {total} features in {box}; split the read")
    features: dict[str, dict] = {}
    for start in range(0, total, PAGE):
        payload = get_json_with_retry(
            RCE_WFS,
            params={
                "service": "WFS",
                "version": "2.0.0",
                "request": "GetFeature",
                "typeNames": layer,
                "outputFormat": "application/json",
                "srsName": "EPSG:4326",
                "count": PAGE,
                "startIndex": start,
                "sortBy": "localId",
                "bbox": bbox,
            },
            timeout=180,
        )
        page = payload.get("features")
        if not isinstance(page, list):
            raise RuntimeError(f"PDOK RCE {layer}: no features array")
        for feature in page:
            features[str(feature.get("id"))] = feature
    return list(features.values())


def monument_number(props: dict) -> str | None:
    citation = clean(props.get("ciCitation")) or ""
    tail = citation.rstrip("/").rsplit("/", 1)[-1]
    return tail if tail.isdigit() else None


def representative_point(geometry: dict) -> tuple[float, float] | None:
    kind = geometry.get("type")
    coords = geometry.get("coordinates")
    if kind == "Point":
        return coords[0], coords[1]
    if kind == "MultiPoint":
        return coords[0][0], coords[0][1]
    ring = (polygons_of(geometry) or [[[]]])[0][0]
    if not ring:
        return None
    return sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)


def rijksmonumenten(city_code: str, gm_code: str, prefix: str, counts: Counter) -> list[dict]:
    """The named rijksmonumenten inside municipality *gm_code*, as landmark rows."""
    boundary = municipality_polygons(gm_code)
    polygons: dict[str, list] = defaultdict(list)
    points: dict[str, dict] = {}
    names: dict[str, Counter] = defaultdict(Counter)
    for layer in RCE_LAYERS:
        for feature in rce_features(city_code, layer):
            props = feature.get("properties") or {}
            if props.get("namespace") != RCE_NAMESPACE:
                continue
            geometry = feature.get("geometry") or {}
            number = monument_number(props)
            where = representative_point(geometry) if geometry else None
            if number is None or where is None:
                counts["no number or geometry"] += 1
                continue
            if not in_polygons(where[0], where[1], boundary):
                continue
            if layer.endswith("polygons"):
                polygons[number].extend(polygons_of(geometry))
            else:
                points.setdefault(number, geometry)
            if name := usable_name(props.get("text")):
                names[number][name] += 1
    numbers = set(polygons) | set(points)
    records = []
    for number in sorted(numbers, key=int):
        name = names[number].most_common(1)[0][0] if names[number] else None
        if name is None:
            counts["unnamed"] += 1
            continue
        shape = shape_of(polygons[number]) if polygons[number] else points[number]
        records.append(
            {
                "landmark_id": f"{prefix}-rm-{number}",
                "name": name,
                "geometry_raw": geojson_to_wkt(shape),
                "category": NATIONAL_CATEGORY,
                "register_number": number,
            }
        )
    counts["monuments in the municipality"] += len(numbers)
    counts["kept"] += len(records)
    return records


def rijksmonumenten_table(city_code: str, gm_code: str, prefix: str, *, required: bool = True) -> pa.Table:
    """The city's landmark table: named rijksmonumenten, one name per label.

    *required* False is for a municipality the register names no monument in
    (Almere, Zeewolde: its monuments there are all unnamed farmhouses and
    dykes), whose table is published empty rather than failing the job."""
    counts: Counter = Counter()
    records = rijksmonumenten(city_code, gm_code, prefix, counts)
    print(
        f"{city_code} rijksmonumenten: " + ", ".join(f"{k} {v}" for k, v in counts.items()),
        file=sys.stderr,
    )
    if not records and required:
        raise RuntimeError(f"{city_code}: no named rijksmonument in {gm_code}")
    repeats = Counter(r["name"] for r in records)
    for r in records:
        if repeats[r["name"]] > 1:
            r["name"] = f"{r['name']}, {r['register_number']}"

    def col(name: str, typ: pa.DataType) -> pa.Array:
        return pa.array([r[name] for r in records], type=typ)

    return pa.table(
        {
            "landmark_id": col("landmark_id", pa.string()),
            "city": pa.array([city_code] * len(records), type=pa.string()),
            "name": col("name", pa.string()),
            "geometry_raw": col("geometry_raw", pa.string()),
            "category": col("category", pa.string()),
            "register_number": col("register_number", pa.string()),
        }
    )


# How many of the newest features the freshness probe asks for.
PROBE_PAGE = 100


def rijksmonumenten_modified_at(city_code: str, timeout: int = 60) -> datetime:
    """The newest `versionid` among the register's features in the city's box.

    The newest few per layer, sorted descending; the later of the two layers.
    Both, because a city can hold only polygons (Zoetermeer's box has no
    point).  Never `count=1`: the service takes its page first and drops the
    features just outside the box afterwards, so a newest feature near the
    box's edge answers an empty page (Groningen, December 2026).  The box
    keeps a mutation elsewhere in the country (the register changes daily)
    from rebuilding the city.
    """
    stamps = []
    for layer in RCE_LAYERS:
        payload = get_json_with_retry(
            RCE_WFS,
            params={
                "service": "WFS",
                "version": "2.0.0",
                "request": "GetFeature",
                "typeNames": layer,
                "outputFormat": "application/json",
                "srsName": "EPSG:4326",
                "count": PROBE_PAGE,
                "sortBy": "versionid DESC",
                "propertyName": "versionid",
                "bbox": _bbox(city_code),
            },
            timeout=timeout,
        )
        features = payload.get("features")
        if not isinstance(features, list):
            raise RuntimeError(f"PDOK RCE {layer}: no features array")
        if features:
            stamp = (features[0].get("properties") or {}).get("versionid")
            if not stamp:
                raise RuntimeError(f"PDOK RCE {layer}: a feature without versionid")
            stamps.append(datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc))
    if not stamps:
        raise RuntimeError(f"PDOK RCE: no register feature inside {city_code}'s box")
    return max(stamps)
