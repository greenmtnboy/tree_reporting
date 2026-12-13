#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["requests", "shapely"]
# ///
"""Download a city's boundary into data/raw/boundaries/{code}.json.

    cd data/raw && uv run tools/fetch_boundary.py --code USCAM --state 25 --name Cambridge
    cd data/raw && uv run tools/fetch_boundary.py --code USSEA --at -122.3321,47.6062
    cd data/raw && uv run tools/fetch_boundary.py --code USMGC --county 24031

The source is the Census Bureau's TIGERweb: public domain, and each layer is
one tessellation for the whole country (so two neighbours' polygons share
their edge exactly).

- `--state`/`--name` read the county-subdivision layer: in New England the
  subdivision *is* the town.  `--state` is the two-digit state FIPS code and
  `--name` the town's BASENAME there.
- `--at LON,LAT` (the city's `cityConfig.json` centre) is everywhere else:
  the consolidated city, else the incorporated place, that contains the
  point.  Places never overlap one another, but a place and a county
  subdivision can: neighbours must come from the same layer.
- `--county GEOID` (five-digit state + county FIPS) reads the county layer,
  for a city that is a county: in Maryland and Virginia the county (or the
  independent city, a county equivalent) is the local government for land
  no incorporated place covers.  A county and the places inside it overlap,
  so a county city's neighbours are counties too (DC is both).

Outside the US the source is OpenStreetMap, one administrative relation per
city, read from Overpass (ODbL, the licence the OSM trees already carry):

    cd data/raw && uv run tools/fetch_boundary.py --code DECGN --osm-relation 62578
    cd data/raw && uv run tools/fetch_boundary.py --code DEHAM --osm-relation 62782 --within 53.39,53.74,9.7,10.33

- `--osm-relation ID` is the relation that is the inventory's ground: the
  municipality (Gemeinde, commune), or the body that keeps the inventory when
  that is wider (a French metropole, `boundary=local_authority`).  The id is
  written into the file, so a refetch reads the same line.  Within a country
  OSM's municipalities are one tessellation, so neighbours share their edge.
- `--minus CODE,...` takes other cities' committed boundaries out of this one:
  a county around a city that keeps its own inventory (San Mateo County
  without the City of San Mateo), since the two layers overlap.  Fetch the
  county again after refetching the city.
- `--within LAT0,LAT1,LON0,LON1` keeps only the relation's parts that reach
  into the box, for a city whose relation carries a far exclave nobody
  inventories (Hamburg's Neuwerk, out in the North Sea).  It works on a
  TIGER polygon too: San Francisco's city limits hold the Farallon Islands,
  fifty kilometres out, which would stretch its envelope over open ocean:

    cd data/raw && uv run tools/fetch_boundary.py --code USSFO --at -122.4194,37.7749 --within 37.7,37.95,-122.65,-122.25

- The Netherlands has its own national tessellation (Kadaster via PDOK,
  CC BY 4.0) and its files were fetched from there.

Workstation only: the file is committed, and nothing fetches it at build time.
After adding one, write the polygon city's CITY_TERRITORY box from the line
this prints, then run `tools/sync_osm_territory.py`.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import date
from pathlib import Path

import requests

RAW = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW))

from shared.boundary import Boundary, boundary_feature, boundary_path, rings_of  # noqa: E402

SERVICE_URL = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Places_CouSub_ConCity_SubMCD/MapServer"
LAYER_URL = f"{SERVICE_URL}/1/query"
# The current vintage's layers that hold a city, tried in this order by --at.
PLACE_LAYERS = {3: "Consolidated Cities", 4: "Incorporated Places"}
COUNTY_URL = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer/1/query"
HEADERS = {"User-Agent": "urban-tree-reporting boundary fetch"}
OVERPASS_URL = "https://overpass-api.de/api/interpreter"

Point = tuple[float, float]  # (lon, lat)


def fetch(state: str, name: str) -> dict:
    if not state.isdigit() or "'" in name:
        raise SystemExit("--state is a FIPS number and --name carries no quote")
    response = requests.get(
        LAYER_URL,
        params={
            "where": f"STATE='{state}' AND BASENAME='{name}'",
            "outFields": "GEOID,BASENAME,NAME",
            "outSR": 4326,
            "geometryPrecision": 6,
            "f": "geojson",
        },
        headers=HEADERS,
        timeout=120,
    )
    response.raise_for_status()
    features = response.json().get("features") or []
    if len(features) != 1:
        found = [f["properties"].get("NAME") for f in features]
        raise SystemExit(f"expected one subdivision named {name!r} in state {state}, found {found}")
    return features[0], "County Subdivisions", LAYER_URL


def fetch_county(geoid: str) -> tuple[dict, str, str]:
    if not (geoid.isdigit() and len(geoid) == 5):
        raise SystemExit("--county is the five-digit state + county FIPS GEOID, e.g. 24031")
    response = requests.get(
        COUNTY_URL,
        params={
            "where": f"GEOID='{geoid}'",
            "outFields": "GEOID,BASENAME,NAME",
            "outSR": 4326,
            "geometryPrecision": 6,
            "f": "geojson",
        },
        headers=HEADERS,
        timeout=120,
    )
    response.raise_for_status()
    features = response.json().get("features") or []
    if len(features) != 1:
        raise SystemExit(f"expected one county with GEOID {geoid}, found {len(features)}")
    return features[0], "Counties", COUNTY_URL


def fetch_at(longitude: float, latitude: float) -> tuple[dict, str, str]:
    """The consolidated city, else the incorporated place, containing the point."""
    for layer, layer_name in PLACE_LAYERS.items():
        url = f"{SERVICE_URL}/{layer}/query"
        response = requests.get(
            url,
            params={
                "geometry": f"{longitude},{latitude}",
                "geometryType": "esriGeometryPoint",
                "inSR": 4326,
                "spatialRel": "esriSpatialRelIntersects",
                "outFields": "GEOID,BASENAME,NAME",
                "outSR": 4326,
                "geometryPrecision": 6,
                "f": "geojson",
            },
            headers=HEADERS,
            timeout=120,
        )
        response.raise_for_status()
        features = response.json().get("features") or []
        if len(features) > 1:
            raise SystemExit(f"{len(features)} {layer_name.lower()} contain {longitude},{latitude}")
        if features:
            return features[0], layer_name, url
    raise SystemExit(f"no consolidated city or incorporated place contains {longitude},{latitude}")


def assemble_rings(ways: list[list[Point]]) -> list[list[Point]]:
    """Join a relation's member ways into closed rings.

    OSM draws a boundary as many ways that meet end to end, in any order and
    either direction; a ring is closed when it returns to its first point.
    """
    pending = [list(way) for way in ways if len(way) >= 2]
    rings: list[list[Point]] = []
    while pending:
        ring = pending.pop()
        while ring[0] != ring[-1]:
            for index, way in enumerate(pending):
                if way[0] == ring[-1]:
                    ring.extend(way[1:])
                elif way[-1] == ring[-1]:
                    ring.extend(reversed(way[:-1]))
                elif way[-1] == ring[0]:
                    ring[:0] = way[:-1]
                elif way[0] == ring[0]:
                    ring[:0] = list(reversed(way[1:]))
                else:
                    continue
                pending.pop(index)
                break
            else:
                raise SystemExit(f"a boundary way ends at {ring[-1]} and nothing continues it: the relation is broken")
        if len(ring) >= 4:
            rings.append(ring)
    return rings


def _contains(ring: list[Point], point: Point) -> bool:
    lon, lat = point
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def polygons_within(polygons: list, within: tuple[float, float, float, float]) -> list:
    """The polygons with a corner inside the box (lat0, lat1, lon0, lon1)."""
    lat0, lat1, lon0, lon1 = within
    kept = [poly for poly in polygons if any(lat0 <= lat <= lat1 and lon0 <= lon <= lon1 for lon, lat, *_ in poly[0])]
    if not kept:
        raise SystemExit("no part of the boundary reaches into --within")
    return kept


def geometry_within(geometry: dict, within: tuple[float, float, float, float]) -> dict:
    """A GeoJSON Polygon or MultiPolygon without its parts outside the box."""
    polygons = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    return {"type": "MultiPolygon", "coordinates": polygons_within(polygons, within)}


def geometry_minus(geometry: dict, others: list[dict]) -> dict:
    """*geometry* without the ground of *others*, as a MultiPolygon.  The two
    TIGER layers share their vertices, so a clean cut leaves no slivers; a
    part under about 100 square metres is one, and is dropped."""
    from shapely.geometry import mapping, shape
    from shapely.ops import unary_union

    left = shape(geometry).difference(unary_union([shape(other) for other in others]))
    parts = [part for part in getattr(left, "geoms", [left]) if part.geom_type == "Polygon" and part.area > 1e-8]
    if not parts:
        raise SystemExit("--minus leaves nothing")
    return {"type": "MultiPolygon", "coordinates": [mapping(part)["coordinates"] for part in parts]}


def osm_geometry(outer_ways: list[list[Point]], inner_ways: list[list[Point]], within=None) -> dict:
    """A MultiPolygon from a relation's outer and inner ways: each hole goes to
    the outer ring that contains it; `within` (lat0, lat1, lon0, lon1) keeps
    only the polygons with a corner inside the box."""
    polygons = [[outer] for outer in assemble_rings(outer_ways)]
    for inner in assemble_rings(inner_ways):
        owner = next((poly for poly in polygons if _contains(poly[0], inner[0])), None)
        if owner is None:
            raise SystemExit(f"an inner ring at {inner[0]} lies in no outer ring")
        owner.append(inner)
    if within is not None:
        polygons = polygons_within(polygons, within)
    if not polygons:
        raise SystemExit("no part of the relation is left")
    return {
        "type": "MultiPolygon",
        "coordinates": [[[[round(lon, 7), round(lat, 7)] for lon, lat in ring] for ring in poly] for poly in polygons],
    }


def fetch_osm(relation: int, within=None) -> tuple[dict, str, str]:
    """The administrative relation *relation*, its ways' geometry from Overpass."""
    query = f"[out:json][timeout:180];rel({relation});out geom;"
    # Overpass sheds load with 429/502/504; back off and ask again.
    for attempt in range(6):
        response = requests.post(OVERPASS_URL, data={"data": query}, headers=HEADERS, timeout=240)
        if response.status_code not in (429, 502, 503, 504):
            break
        time.sleep(15 * (attempt + 1))
    response.raise_for_status()
    elements = response.json().get("elements") or []
    if len(elements) != 1 or elements[0].get("type") != "relation":
        raise SystemExit(f"Overpass: no relation {relation}")
    element = elements[0]
    tags = element.get("tags") or {}
    if tags.get("boundary") not in ("administrative", "local_authority"):
        raise SystemExit(f"relation {relation} is boundary={tags.get('boundary')!r}, not an administrative area")
    outer, inner = [], []
    for member in element.get("members") or []:
        if member.get("type") != "way" or not member.get("geometry"):
            continue
        way = [(node["lon"], node["lat"]) for node in member["geometry"]]
        if member.get("role") == "inner":
            inner.append(way)
        elif member.get("role") in ("outer", ""):
            outer.append(way)
    feature = {
        "properties": {
            "NAME": tags.get("name"),
            "GEOID": f"osm-relation-{relation}",
            "admin_level": tags.get("admin_level"),
            "wikidata": tags.get("wikidata"),
        },
        "geometry": osm_geometry(outer, inner, within),
    }
    return feature, "OpenStreetMap administrative boundary", f"https://www.openstreetmap.org/relation/{relation}"


def envelope(boundary: Boundary, places: int = 4) -> tuple[float, float, float, float]:
    """The boundary's box rounded outward: the city's CITY_TERRITORY rectangle."""
    scale = 10**places
    lat_min, lat_max, lon_min, lon_max = boundary.box
    return (
        math.floor(lat_min * scale) / scale,
        math.ceil(lat_max * scale) / scale,
        math.floor(lon_min * scale) / scale,
        math.ceil(lon_max * scale) / scale,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--code", required=True, help="Five-letter city code, e.g. USCAM")
    ap.add_argument("--state", help="Two-digit state FIPS code, e.g. 25 (with --name)")
    ap.add_argument("--name", help="The town's county-subdivision BASENAME in TIGER, e.g. Cambridge")
    ap.add_argument("--at", help="LON,LAT inside the city: its consolidated city or incorporated place")
    ap.add_argument("--county", help="Five-digit county GEOID, for a city that is a county, e.g. 24031")
    ap.add_argument("--osm-relation", type=int, help="OpenStreetMap relation id of the city's ground, outside the US")
    ap.add_argument("--within", help="LAT0,LAT1,LON0,LON1: keep only the parts reaching into this box")
    ap.add_argument("--minus", help="CODE,...: cities whose committed boundary is cut out of this one")
    args = ap.parse_args()

    within = tuple(float(v) for v in args.within.split(",")) if args.within else None
    if args.osm_relation:
        feature, layer_name, url = fetch_osm(args.osm_relation, within)
    elif args.county:
        feature, layer_name, url = fetch_county(args.county)
    elif args.at:
        longitude, latitude = (float(v) for v in args.at.split(","))
        feature, layer_name, url = fetch_at(longitude, latitude)
    elif args.state and args.name:
        feature, layer_name, url = fetch(args.state, args.name)
    else:
        raise SystemExit("pass --osm-relation ID, --at LON,LAT, --county GEOID, or --state and --name")
    if within and not args.osm_relation:
        feature["geometry"] = geometry_within(feature["geometry"], within)
    minus = [code.strip().upper() for code in args.minus.split(",")] if args.minus else []
    if minus:
        others = [boundary_feature(boundary_path(code))["geometry"] for code in minus]
        feature["geometry"] = geometry_minus(feature["geometry"], others)
    boundary = Boundary(rings_of(feature["geometry"]))
    if args.osm_relation:
        source = "OpenStreetMap contributors, administrative boundary (ODbL 1.0)"
        extra = {k: v for k, v in (("admin_level", feature["properties"]["admin_level"]),
                                   ("wikidata", feature["properties"]["wikidata"])) if v}
    else:
        source = f"US Census Bureau TIGERweb, {layer_name} (public domain)"
        extra = {}
    if args.within:
        extra["within"] = args.within
    if minus:
        extra["minus"] = ",".join(minus)
    document = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "city": args.code.upper(),
                    "name": feature["properties"]["NAME"],
                    "geoid": feature["properties"]["GEOID"],
                    "source": source,
                    "source_url": url,
                    "retrieved": date.today().isoformat(),
                    **extra,
                },
                "geometry": feature["geometry"],
            }
        ],
    }
    path = boundary_path(args.code)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(document, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    corners = sum(len(ring) - 1 for ring in boundary.rings)
    print(f"{path.relative_to(RAW).as_posix()}: {feature['properties']['NAME']}, {corners} corners")
    print(f"    '{args.code.upper()}': ({envelope(boundary)},),")


if __name__ == "__main__":
    main()
