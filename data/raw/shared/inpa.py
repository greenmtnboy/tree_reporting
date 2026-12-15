"""Luxembourg's protected buildings, as a commune's landmark source.

The register is the state's: buildings classed as national monuments
(*immeubles classés monuments nationaux*) and those on the supplementary
inventory (*inscrits à l'inventaire supplémentaire*), kept by the Institut
national pour le patrimoine architectural (INPA).  Its geometries are
published on data.public.lu as "Géométries des immeubles protégés par l'Etat
luxembourgeois" (CC0) and served by the national geoportal's OGC API
Features endpoint, which is what this reads:

    https://features.geoportail.lu/collections/709/0   monuments nationaux
    https://features.geoportail.lu/collections/709/1   inventaire supplémentaire

The runbook's first preference (an official designation register, read
live), and the counterpart of `shared/rce.py` and `shared/nrhp.py`.

* **The register names nothing.**  A feature's `name` is the service's own
  key: the commune, the locality, often the street and number, a building
  type and the year of the decision (`BETN-BETN_EGLI_MN_2026`,
  `LAR_MEY_château_MN`, `LUX_LUX_notd_9_MN`).  The landmark's name is built
  from what can be read reliably: the building type where the key spells
  one out (`TYPES`), and the address the national address register
  (`collections/152`, CC0, BD-Adresses) has inside the protected footprint,
  or nearest it within `ADDRESS_REACH_M`: `Gare, 16 Place de la Gare,
  Luxembourg`, or the address alone (`11 Rue du Nord, Luxembourg`), the
  protection being the `category` column.  A footprint with no address near
  it (a wayside cross, a castle ruin) is named by its type, or its category,
  and the locality of the nearest address: `Croix, Beidweiler`.
* **One landmark per key.**  The service draws a protected property as
  several polygons (the building, its grounds), each with the same key;
  they are united into one MultiPolygon.
* The service is national and carries no commune, so features are read
  inside `CITY_BOUNDS[code]` and kept when their first ring's centre falls
  inside the commune's boundary (`shared/boundary.py`, the ACT's INSPIRE
  administrative units).

Keyed `{prefix}-inpa-{key}`, with `category` "Monument national" or
"Inventaire supplémentaire" and the service key as `register_number`.
"""

from __future__ import annotations

import math
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone

import pyarrow as pa

from shared.boundary import city_boundary
from shared.ingest import CITY_BOUNDS, get_json_with_retry
from shared.platforms.wfs import geojson_to_wkt

FEATURES = "https://features.geoportail.lu/collections"
REGISTERS = (("709/0", "Monument national"), ("709/1", "Inventaire supplémentaire"))
ADDRESSES = "152"
# The service answers at most this many features a page and links the next.
PAGE = 1000
# How far from a footprint an address still names it: a protected house's
# address point sits on its facade or in its parcel, a few metres out.
ADDRESS_REACH_M = 30.0

# The building types the register's keys spell out, by their abbreviation in
# the current keys (`EGLI`) and the word in the older ones (`église`).
TYPES = {
    "egli": "Église", "eglise": "Église",
    "chap": "Chapelle", "chapelle": "Chapelle",
    "chat": "Château", "chateau": "Château", "burg": "Château",
    "ferm": "Ferme", "ferme": "Ferme",
    "moul": "Moulin", "moulin": "Moulin",
    "croi": "Croix", "croix": "Croix",
    "ecol": "École", "ecole": "École",
    "cime": "Cimetière", "cimetiere": "Cimetière",
    "pres": "Presbytère", "presbytere": "Presbytère",
    "gare": "Gare",
    "tour": "Tour",
    "porte": "Porte",
    "fort": "Fort",
    "villa": "Villa",
    "calvaire": "Calvaire",
    "allee": "Allée",
    "parc": "Parc",
    "jardin": "Jardin",
    "pont": "Pont",
    "omil": "Ouvrage militaire",
    "site": "Site archéologique",
    "forges": "Forges",
    "halle": "Halle",
}


def ascii_lower(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def building_type(key: str) -> str | None:
    """The building type the register key spells out, if it spells one.

    The first two segments are the commune and the locality (`MOND-PONT-...`
    is Mondorf's Pont, not a bridge), so the type is looked for after them."""
    segments = re.split(r"[-_/ ]+", key.strip())
    for segment in segments[2:]:
        word = ascii_lower(segment)
        if word in TYPES:
            return TYPES[word]
    return None


def features(collection: str, box: tuple[float, float, float, float], timeout: int = 120) -> list[dict]:
    """Every feature of *collection* inside (lat0, lat1, lon0, lon1), a page at a time."""
    lat0, lat1, lon0, lon1 = box
    url = f"{FEATURES}/{collection}/items"
    params: dict | None = {"f": "json", "limit": PAGE, "bbox": f"{lon0},{lat0},{lon1},{lat1}"}
    out: list[dict] = []
    while url:
        payload = get_json_with_retry(url, params=params, timeout=timeout)
        page = payload.get("features")
        if not isinstance(page, list):
            raise RuntimeError(f"geoportail {collection}: no features array")
        out.extend(page)
        nexts = [link["href"] for link in payload.get("links") or [] if link.get("rel") == "next"]
        if not page or not nexts:
            break
        url, params = nexts[0], None
    matched = payload.get("numberMatched")
    if isinstance(matched, int) and len(out) < matched:
        raise RuntimeError(f"geoportail {collection}: {len(out)} of {matched} features read in {box}")
    return out


def polygons_of(geometry: dict | None) -> list:
    if not geometry:
        return []
    if geometry.get("type") == "Polygon":
        return [geometry["coordinates"]]
    if geometry.get("type") == "MultiPolygon":
        return list(geometry["coordinates"])
    return []


def ring_centre(ring: list) -> tuple[float, float]:
    return sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)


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


def metres_to_polygons(lon: float, lat: float, polygons: list) -> float:
    """Distance from the point to the nearest vertex or edge of the polygons."""
    k = math.cos(math.radians(lat))
    best = math.inf
    for poly in polygons:
        for ring in poly:
            for (x0, y0), (x1, y1) in zip(ring, ring[1:]):
                ax, ay = (x0 - lon) * k, y0 - lat
                bx, by = (x1 - lon) * k, y1 - lat
                dx, dy = bx - ax, by - ay
                span = dx * dx + dy * dy
                t = 0.0 if span == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / span))
                px, py = ax + t * dx, ay + t * dy
                best = min(best, math.hypot(px, py))
    return best * 111_320


class AddressIndex:
    """The national address points of a box, bucketed for nearest lookups."""

    CELL = 0.002  # degrees, about 150 m north-south

    def __init__(self, rows: list[dict]):
        self.cells: dict[tuple[int, int], list[dict]] = defaultdict(list)
        for row in rows:
            self.cells[self._cell(row["lon"], row["lat"])].append(row)

    def _cell(self, lon: float, lat: float) -> tuple[int, int]:
        return int(math.floor(lon / self.CELL)), int(math.floor(lat / self.CELL))

    def near(self, lon: float, lat: float, rings: int) -> list[dict]:
        cx, cy = self._cell(lon, lat)
        return [
            row
            for dx in range(-rings, rings + 1)
            for dy in range(-rings, rings + 1)
            for row in self.cells.get((cx + dx, cy + dy), ())
        ]

    def nearest(self, lon: float, lat: float) -> dict | None:
        k = math.cos(math.radians(lat))
        for rings in (1, 3, 10, 40):
            rows = self.near(lon, lat, rings)
            if rows:
                return min(rows, key=lambda r: math.hypot((r["lon"] - lon) * k, r["lat"] - lat))
        return None


def address_rows(box: tuple[float, float, float, float]) -> list[dict]:
    rows = []
    for feature in features(ADDRESSES, box):
        props = feature.get("properties") or {}
        coords = (feature.get("geometry") or {}).get("coordinates")
        street, locality = clean(props.get("rue")), clean(props.get("localite"))
        if not coords or not street or not locality:
            continue
        rows.append(
            {"lon": coords[0], "lat": coords[1], "street": street,
             "number": clean(props.get("numero")), "locality": locality}
        )
    return rows


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split()).strip(" ;,")
    return text or None


def address_text(row: dict) -> str:
    street = f"{row['number']} {row['street']}" if row.get("number") else row["street"]
    return f"{street}, {row['locality']}"


def footprint_address(polygons: list, index: AddressIndex) -> tuple[str | None, str | None]:
    """(the address that names the footprint, the locality it lies in)."""
    lon, lat = ring_centre(polygons[0][0])
    candidates = index.near(lon, lat, 2)
    inside = [r for r in candidates if in_polygons(r["lon"], r["lat"], polygons)]
    if inside:
        # A footprint over several houses: the lowest number of the most
        # common street reads as the property's address.
        street = Counter(r["street"] for r in inside).most_common(1)[0][0]
        rows = [r for r in inside if r["street"] == street]
        rows.sort(key=lambda r: (int(re.match(r"\d*", r["number"] or "").group() or 10**6), r["number"] or ""))
        return address_text(rows[0]), rows[0]["locality"]
    scored = sorted(((metres_to_polygons(r["lon"], r["lat"], polygons), i) for i, r in enumerate(candidates)))
    if scored and scored[0][0] <= ADDRESS_REACH_M:
        row = candidates[scored[0][1]]
        return address_text(row), row["locality"]
    nearest = index.nearest(lon, lat)
    return None, nearest["locality"] if nearest else None


def protected_buildings(city_code: str, prefix: str, counts: Counter) -> list[dict]:
    """The register's protected properties inside the commune, as landmark rows."""
    boundary = city_boundary(city_code)
    if boundary is None:
        raise RuntimeError(f"{city_code}: no boundary; the register is national and needs the commune's line")
    lat0, lat1, lon0, lon1 = CITY_BOUNDS[city_code]
    shapes: dict[tuple[str, str], list] = defaultdict(list)
    for collection, category in REGISTERS:
        for feature in features(collection, (lat0, lat1, lon0, lon1)):
            key = clean((feature.get("properties") or {}).get("name"))
            polygons = polygons_of(feature.get("geometry"))
            if key is None or not polygons:
                counts["no key or polygon"] += 1
                continue
            lon, lat = ring_centre(polygons[0][0])
            if not boundary.contains(lat, lon):
                continue
            shapes[(category, key)].extend(polygons)
    if not shapes:
        return []
    # The address box reaches a little past the commune's, for a footprint
    # on its edge whose nearest address is over the line.
    pad = 0.003
    index = AddressIndex(address_rows((lat0 - pad, lat1 + pad, lon0 - pad, lon1 + pad)))
    records = []
    for (category, key), polygons in sorted(shapes.items()):
        kind = building_type(key)
        address, locality = footprint_address(polygons, index)
        if address:
            name = f"{kind}, {address}" if kind else address
            counts["named by address"] += 1
        elif locality:
            name = f"{kind or category}, {locality}"
            counts["named by locality"] += 1
        else:
            counts["no address or locality"] += 1
            continue
        geometry = {"type": "Polygon", "coordinates": polygons[0]} if len(polygons) == 1 else {
            "type": "MultiPolygon", "coordinates": polygons}
        records.append(
            {
                "landmark_id": f"{prefix}-inpa-{re.sub(r'[^0-9A-Za-z]+', '-', ascii_lower(key)).strip('-')}",
                "name": name,
                "geometry_raw": geojson_to_wkt(geometry),
                "category": category,
                "register_number": key,
            }
        )
    counts["properties in the commune"] += len(shapes)
    counts["kept"] += len(records)
    return records


def protected_buildings_table(city_code: str, prefix: str, *, required: bool = True) -> pa.Table:
    """The commune's landmark table.  *required* False publishes an empty
    table for a commune the register protects nothing in."""
    counts: Counter = Counter()
    records = protected_buildings(city_code, prefix, counts)
    print(f"{city_code} INPA register: " + ", ".join(f"{k} {v}" for k, v in counts.items()), file=sys.stderr)
    if not records and required:
        raise RuntimeError(f"{city_code}: no protected building in the commune")
    # Two keys can share a landmark id once punctuation is folded, and two
    # properties a name: suffix both so ids stay unique and names tell apart.
    ids = Counter(r["landmark_id"] for r in records)
    seen: Counter = Counter()
    for r in records:
        if ids[r["landmark_id"]] > 1:
            seen[r["landmark_id"]] += 1
            r["landmark_id"] = f"{r['landmark_id']}-{seen[r['landmark_id']]}"
    names = Counter(r["name"] for r in records)
    ordinal: Counter = Counter()
    for r in records:
        if names[r["name"]] > 1:
            ordinal[r["name"]] += 1
            r["name"] = f"{r['name']} ({ordinal[r['name']]})"

    def col(name: str) -> pa.Array:
        return pa.array([r[name] for r in records], type=pa.string())

    return pa.table(
        {
            "landmark_id": col("landmark_id"),
            "city": pa.array([city_code] * len(records), type=pa.string()),
            "name": col("name"),
            "geometry_raw": col("geometry_raw"),
            "category": col("category"),
            "register_number": col("register_number"),
        }
    )


UDATA_DATASET = "https://data.public.lu/api/1/datasets/geometries-des-immeubles-proteges-par-letat-luxembourgeois/"
INSPIRE_DATASET = "https://data.public.lu/api/1/datasets/inspire-annex-i-theme-protected-sites-protected-sites-cultural-monuments/"


def register_modified_at(timeout: int = 60) -> datetime:
    """When the register last changed, as data.public.lu records it.

    The OGC API carries no edit date, so the stamp is the newer of the two
    catalogue entries the register is published under: the INPA's own and
    the INSPIRE Protected Sites export the geoportal regenerates from it.
    National, not per commune: a change anywhere rebuilds every commune's
    landmarks, which is a hundred small reads."""
    stamps = []
    for url in (UDATA_DATASET, INSPIRE_DATASET):
        payload = get_json_with_retry(url, timeout=timeout)
        stamp = payload.get("last_update") or payload.get("last_modified")
        if not stamp:
            raise RuntimeError(f"data.public.lu {url}: no last_update")
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        stamps.append(parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc))
    return max(stamps)
