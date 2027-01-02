"""
Shared OpenStreetMap tree extraction, behind both of the ways a city extracts.

NOT a uv inline script — a regular importable module, like `shared.ingest`.

**Not a refresh-time ingest.** This is the extraction pass the refresh pipeline
reads *from*.  It queries Overpass for `natural=tree` nodes in a city's
bounding box, normalises them to the canonical tree schema, and publishes
`{code}_osm_staging.parquet` to GCS; `raw/osm_probe.py`, called with the city's
code from its tree model, reports that
object's publication time as the freshness watermark, so re-running an extract
is what makes the city's Parquet stale.

Overpass is flaky (429/504 under load, and it answers an over-budget request
with HTTP 200 carrying an error remark rather than a 4xx) and its database
timestamp advances every minute, which is why extraction is decoupled from
a city's refresh instead of fetching inline — see EXTENDING.md.

**A country with many cities is one extract, not one per city**
(`OSM_COUNTRY_EXTRACTS`): 342 Dutch towns were 342 Overpass queries a week.
Its `osm-{country}` job reads Geofabrik's file of the whole country, gives
each tree to the city whose territory holds it, and publishes one
`{country}_osm_staging.parquet` that every city there reads its own rows of.
What follows is the other countries' path, one Overpass query a city.

Two callers, one body:

* `stage_city_rows` is the scheduled path and the normal one.  Every city has
  a weekly `osm-{code}` [[cloud.job]] whose `trilogy refresh` materialises
  `osm_staging/{code}_osm_staging.preql`.  All seventeen models point at one
  datasource script (`osm_staging/osm_rows.py`) and name their city in a
  `where` clause, so DuckDB writes the GCS object with the job's own HMAC
  credentials.
* `extract_city` is the manual counterpart, `raw/osm_extract.py {CODE}`,
  which fetches and uploads from a workstation with application-default
  credentials.  It stays because a brand-new city needs its staging object
  before its tree model can build, and its cloud job does not exist until the
  sync runs on merge.

Both share `fetch_osm_trees` / `build_table`, so they cannot drift on content —
the only difference is who writes the object.  Keeping the per-city files thin
is the point: they used to be 160-line copies of each other differing in five
lines, which is how Boston's shipped with a docstring claiming it extracted
Tempe's trees.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared import city_registry  # noqa: E402
from shared.ingest import (  # noqa: E402
    city_territory,
    in_city_territory,
    OVERPASS_HEADERS,
    OSM_DATA_SOURCES,
    circumference_cm_to_dbh_inches,
    enforce_tree_schema,
    head_with_retry,
    normalize_species,
    normalize_species_parts,
    SPECIES_SENTINELS,
    UpstreamUnavailable,
    parse_plant_date_year,
    post_json_with_retry,
    upload_staging,
    validate_coordinates,
)

# Default is the main instance; point OVERPASS_URL at a mirror (e.g.
# https://overpass.kumi.systems/api/interpreter) when it is overloaded.
OVERPASS_URL = os.environ.get("OVERPASS_URL", "https://overpass-api.de/api/interpreter")

# The countries staged whole: two-letter code -> Geofabrik's path.  Adding one
# needs `osm_staging/{country}_osm_staging.preql`, an `osm-{country}` job, its
# first object (`raw/osm_extract.py NL`), and then `tools/sync_cities.py`, once
# its cities' own staging models and [jobs.osm] are removed.  Worth it from a
# couple of dozen cities; the file is the whole country's however few it has.
GEOFABRIK_URL = "https://download.geofabrik.de"
OSM_COUNTRY_EXTRACTS: dict[str, str] = {
    "LU": "europe/luxembourg",
    "NL": "europe/netherlands",
}

# Cities with no `natural=tree` node in their territory when they were wired,
# so an empty answer is the true one and stages an empty object instead of
# raising.  The raise exists because an over-budget Overpass answers 200 with
# no elements, and that is indistinguishable from an unmapped town; a city is
# listed here only after a control query in the same request (a mapped
# neighbour's box) came back non-empty.  Once mappers add trees, a spurious
# empty answer is still caught one step later: the city target's
# `@source_kept(..., 'OSM_{CODE}', 0.75)` refuses the collapse.  Remove the
# city from this set when its extract first stages rows.
OSM_UNMAPPED_CITIES: frozenset[str] = frozenset(
    {
        # 2026-10-30: 0 nodes in the territory; Madison's isthmus 3,825.
        "USSTO",
        # 2026-11-25: 0 nodes in the territory; Lynn's box next door 7,009
        # (one request, the maps.mail.ru mirror).
        "USSWA",
        # 2026-11-25: 0 nodes inside the polygon; the same answers held 37
        # (Winthrop: East Boston and Logan) and 91 (Lynnfield: its neighbours)
        # in the envelope around it.
        "USWNT",
        "USLYF",
        # 2026-12-17: 0 nodes inside the polygon, for 30 of the 81 towns carved
        # from the Marin, San Mateo and Washington-area counties; the same
        # answer held 51,415 nodes, 29,480 of them in Menlo Park.
        "USBKV",
        "USBNV",
        "USBWH",
        "USCCF",
        "USCCT",
        "USCCW",
        "USCLF",
        "USCTC",
        "USDHT",
        "USEDM",
        "USEHB",
        "USFMH",
        "USFRX",
        "USGEC",
        "USGLD",
        "USGPK",
        "USHBH",
        "USLVH",
        "USMAD",
        "USMSD",
        "USNBW",
        "USNCC",
        "USNCR",
        "USPLV",
        "USROS",
        "USSLT",
        "USSPL",
        "USUMB",
        "USUPK",
        "USWGV",
        # 2026-12-17: 0 nodes inside the polygon, for 13 of the 33 cities carved
        # from Pinellas, Sarasota and East Baton Rouge; the same answer held 7,090
        # nodes, 1,221 of them in Clearwater.
        "USBAK",
        "USBEB",
        "USBFS",
        "USBIR",
        "USBSH",
        "USKNC",
        "USNRB",
        "USRDN",
        "USRDS",
        "USSAF",
        "USSOU",
        "USSPE",
        "USZAC",
        # 2026-12-18: 0 nodes in the envelope; Upper Arlington's 2,783 in the
        # same request.
        "USMYV",
    }
)

_CIRCUMFERENCE_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(cm|m)?\s*$", re.I)

# What each city is called in logs, and any column its OSM partition has to
# carry beyond the canonical tree schema.  Both used to be arguments passed by
# a per-city shim script; they live here because the shims are gone -- one
# `osm_staging/osm_rows.py` now serves every city and learns which one from the
# model's pushed-down `where city = '<CODE>'`.
#
# An extra column is not decoration.  A column a city's municipal and community
# sources declare has to exist on its OSM partition too, or that partition
# drops out of the union and the remaining two stop covering the source enum --
# Trilogy reports it as `complete where` clauses "not provably exhaustive over
# that type", which is a long way from "you forgot a column".  London is the
# only instance today.
# Generated from the city manifests (raw/{code}/city.toml) by tools/sync_cities.py.
OSM_CITY_NAMES: dict[str, str] = city_registry.OSM_CITY_NAMES

OSM_EXTRA_NULL_COLUMNS: dict[str, dict[str, "pa.DataType"]] = {
    "GBLON": {"borough": pa.string()},
    "JPTYO": {"borough": pa.string()},
    "KRSEL": {"borough": pa.string()},
    # Bogotá's localidad, Taipei's 區 and Copenhagen's bydel are the same
    # concept as London's borough and ride the same column.
    "COBOG": {"borough": pa.string()},
    "TWTPE": {"borough": pa.string()},
    "DKCPH": {"borough": pa.string()},
    # Vienna's Bezirk and Basel's Gemeinde (Basel, Riehen, Bettingen).
    "ATVIE": {"borough": pa.string()},
    "CHBAS": {"borough": pa.string()},
    # Lyon's commune (the Métropole spans 59 of them).
    "FRLYO": {"borough": pa.string()},
}


def osm_city_label(city_code: str) -> str:
    """The name used in log lines, e.g. "London OSM"."""
    return f"{OSM_CITY_NAMES.get(city_code, city_code)} OSM"



def osm_country(city_code: str) -> str | None:
    """The country whose one extract holds this city, or None when the city
    has an extract of its own."""
    return city_code[:2] if city_code[:2] in OSM_COUNTRY_EXTRACTS else None


def country_cities(country: str) -> list[str]:
    """Every city the country's extract assigns trees to."""
    return sorted(code for code in OSM_DATA_SOURCES if code[:2] == country)


def staging_name(code: str) -> str:
    """The staging object a city's OSM trees are in: its own
    (`ussfo_osm_staging.parquet`), or its country's (`nl_osm_staging.parquet`,
    for any Dutch city and for `NL` itself)."""
    return f"{(osm_country(code) or code).lower()}_osm_staging.parquet"


def circumference_tag_to_cm(value: str | None) -> float | None:
    """OSM `circumference` in cm, tolerating the tag's unit mess.

    The documented default unit is metres, but bare numbers are frequently
    entered in centimetres anyway.  A unit suffix wins; a bare value above 10
    is treated as cm (no living tree has a 10 m trunk circumference — the
    record holders sit around 36 m and are not street trees).
    """
    if not value:
        return None
    m = _CIRCUMFERENCE_RE.match(value)
    if not m:
        return None
    number = float(m.group(1).replace(",", "."))
    unit = (m.group(2) or "").lower()
    if number <= 0:
        return None
    if unit == "cm":
        return number
    if unit == "m":
        return number * 100
    return number if number > 10 else number * 100


def crown_diameter_tag_to_m(value: str | None) -> float | None:
    """OSM `diameter_crown` in metres.

    The documented unit is metres and most values are bare numbers or carry
    `m`.  A `cm` suffix is honoured, and a bare value above 50 is read as
    centimetres, as `circumference` is: no street tree has a 50 m crown.
    enforce_tree_schema nulls whatever is still out of range.
    """
    if not value:
        return None
    m = _CIRCUMFERENCE_RE.match(value)
    if not m:
        return None
    number = float(m.group(1).replace(",", "."))
    unit = (m.group(2) or "").lower()
    if number <= 0:
        return None
    if unit == "cm":
        return number / 100
    if unit == "m":
        return number
    return number / 100 if number > 50 else number


def start_date_to_year(value: str | None):
    """OSM `start_date` is free-ish text; the leading 4-digit year is the only
    part reliable enough to keep."""
    if not value or len(value) < 4 or not value[:4].isdigit():
        return None
    return parse_plant_date_year(value[:4])


def fetch_osm_trees(city_code: str, timeout_s: int = 300) -> list[dict]:
    """Every `natural=tree` node in the city's territory.

    The territory (`CITY_TERRITORY`), not the sanity box (`CITY_BOUNDS`): an
    OSM node carries no city, so which city publishes it has to be decided by
    geography, and the sanity boxes of neighbouring cities overlap -- Montreal
    and Longueuil each published the other's riverfront, 23k rows twice in the
    rollup.  Territories are explicit rectangles that never intersect, so a
    node is fetched by exactly one city.  One Overpass query, as a union over
    the city's rectangles; the post-filter applies the half-open edge rule,
    since Overpass's bbox is inclusive and a node on a shared edge would
    otherwise come back to both neighbours.
    """
    boxes = city_territory(city_code)
    union = "".join(
        f'node["natural"="tree"]({lat_min},{lon_min},{lat_max},{lon_max});'
        for lat_min, lat_max, lon_min, lon_max in boxes
    )
    query = f"[out:json][timeout:{timeout_s}];({union});out;"
    payload = post_json_with_retry(
        OVERPASS_URL, data={"data": query}, headers=OVERPASS_HEADERS
    )
    elements = [
        el
        for el in payload.get("elements") or []
        if in_city_territory(city_code, el.get("lat"), el.get("lon"))
    ]
    if not elements and city_code not in OSM_UNMAPPED_CITIES:
        raise RuntimeError(
            f"Overpass returned no tree nodes for {city_code} territory {boxes} — "
            "either the query drifted or the territory is wrong"
        )
    return elements


def geofabrik_url(country: str) -> str:
    return f"{GEOFABRIK_URL}/{OSM_COUNTRY_EXTRACTS[country]}-latest.osm.pbf"


def country_updated_at(country: str) -> datetime:
    """When Geofabrik last published the country's file (daily)."""
    header = head_with_retry(geofabrik_url(country), timeout=30).headers.get("Last-Modified")
    if not header:
        raise UpstreamUnavailable(f"{geofabrik_url(country)} has no Last-Modified")
    return parsedate_to_datetime(header).astimezone(timezone.utc)


def download_file(url: str, path: Path, attempts: int = 4) -> None:
    """Stream *url* to *path*; a body shorter than it was announced is retried."""
    import requests

    for attempt in range(attempts):
        try:
            with requests.get(url, stream=True, timeout=(30, 300), headers=OVERPASS_HEADERS) as response:
                response.raise_for_status()
                expected = int(response.headers.get("Content-Length") or 0)
                with path.open("wb") as out:
                    for block in response.iter_content(1 << 22):
                        out.write(block)
            if expected and path.stat().st_size != expected:
                raise OSError(f"{path.stat().st_size} of {expected} bytes")
            return
        except (OSError, requests.RequestException) as err:
            if attempt == attempts - 1:
                raise UpstreamUnavailable(f"cannot download {url}: {err}") from err
            print(f"{url}: {err}; retrying", file=sys.stderr)
            time.sleep(10 * (attempt + 1))


def read_country_nodes(con, country: str) -> None:
    """The country's `natural=tree` nodes, as the table `nodes` of *con*."""
    con.execute("INSTALL spatial; LOAD spatial;")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"{country.lower()}.osm.pbf"
        download_file(geofabrik_url(country), path)
        con.execute(
            "CREATE TABLE nodes AS SELECT id, lat, lon, tags "
            f"FROM ST_ReadOSM('{path.as_posix()}') "
            "WHERE kind = 'node' AND tags['natural'] = 'tree'"
        )


def stage_country_rows(country: str, read_nodes: Callable = read_country_nodes) -> pa.Table:
    """Every tree in the country's cities, each row under the city it stands in.

    The same rows `stage_city_rows` makes for each city (the nodes
    `in_city_territory` accepts, through `build_table`), cut from one file, so
    from one moment: a tree moved over a border is in one city or the other.
    A tree in no city is dropped.  A city that comes back empty is reported
    and not raised, since one town must not hold back the rest; its own build
    refuses the collapse (`@source_kept` on `OSM_{CODE}`).
    """
    import duckdb

    cities = country_cities(country)
    con = duckdb.connect(config={"memory_limit": "1GB", "threads": 2})
    read_nodes(con, country)
    (total,) = con.execute("SELECT count(*) FROM nodes").fetchone()
    if not total:
        raise RuntimeError(f"{geofabrik_url(country)} holds no natural=tree node")
    tables, empty = [], []
    for code in cities:
        where = " OR ".join(
            f"(lat >= {lat_min} AND lat < {lat_max} AND lon >= {lon_min} AND lon < {lon_max})"
            for lat_min, lat_max, lon_min, lon_max in city_territory(code)
        )
        # OSM stores seven decimals; the file's integers come back as doubles
        # with noise past them.
        elements = [
            {"id": node, "lat": lat, "lon": lon, "tags": tags}
            for node, lat, lon, tags in con.execute(
                f"SELECT id, round(lat, 7), round(lon, 7), tags FROM nodes WHERE {where} ORDER BY id"
            ).fetchall()
            if in_city_territory(code, lat, lon)
        ]
        if not elements:
            empty.append(code)
            continue
        tables.append(
            build_table(elements, code, osm_city_label(code), OSM_EXTRA_NULL_COLUMNS.get(code))
        )
    con.close()
    if not tables:
        raise RuntimeError(f"none of {country}'s {total} trees is in one of its cities")
    table = pa.concat_tables(tables)
    print(
        f"{country} OSM: {table.num_rows} of {total} trees are in {len(tables)} of {len(cities)} cities",
        file=sys.stderr,
    )
    unexpected = sorted(set(empty) - OSM_UNMAPPED_CITIES)
    if unexpected:
        print(f"{country} OSM: no trees in {' '.join(unexpected)}", file=sys.stderr)
    return table


def extract_country(country: str) -> pa.Table:
    """Stage one country from a workstation: what `extract_city` is to a city.
    A country needs its object before its first city can build."""
    updated = country_updated_at(country)
    table = stage_country_rows(country)
    table = table.append_column(
        "osm_extracted_through",
        pa.array([updated] * table.num_rows, type=pa.timestamp("us", tz="UTC")),
    )
    out = Path(tempfile.gettempdir()) / staging_name(country)
    pq.write_table(table, out, compression="zstd")
    upload_staging(out, staging_name(country))
    return table


def build_table(
    elements: list[dict],
    city_code: str,
    city_name: str,
    extra_null_columns: dict | None = None,
) -> pa.Table:
    """Normalise Overpass nodes to the canonical tree schema.

    `extra_null_columns` maps a city-specific column name to its Arrow type and
    adds it as all-null.  OSM carries no such field, but a city whose other
    partitions declare one needs its OSM partition to declare it too: a source
    that cannot supply a requested column drops out of the union, and the
    remaining partitions then fail to cover the source enum -- Trilogy reports
    that as `complete where` clauses "not provably exhaustive", a long way from
    the actual cause.  London's `borough` is the only instance today.
    """
    rows: dict[str, list] = {
        "tree_id": [],
        "city": [],
        "species": [],
        "cultivar": [],
        "plant_date": [],
        "latitude": [],
        "longitude": [],
        "diameter_at_breast_height": [],
        "crown_width_m": [],
        "osm_ref": [],
    }
    for el in elements:
        tags = el.get("tags", {})
        species = normalize_species(tags.get("species")) or normalize_species_parts(
            tags.get("genus"), None
        )
        rows["tree_id"].append(f"osm-{el['id']}")
        rows["city"].append(city_code)
        rows["species"].append(species)
        # OSM tags a selection as `cultivar=*` (or the older `taxon:cultivar`);
        # a name quoted inside the species tag is picked up by
        # enforce_tree_schema the same way it is for every other source.
        rows["cultivar"].append(
            (tags.get("cultivar") or tags.get("taxon:cultivar") or "").strip() or None
        )
        rows["plant_date"].append(start_date_to_year(tags.get("start_date")))
        rows["latitude"].append(el.get("lat"))
        rows["longitude"].append(el.get("lon"))
        rows["diameter_at_breast_height"].append(
            circumference_cm_to_dbh_inches(
                circumference_tag_to_cm(tags.get("circumference"))
            )
        )
        rows["crown_width_m"].append(crown_diameter_tag_to_m(tags.get("diameter_crown")))
        # The municipal inventory id this node was imported from, where tagged.
        # Empty for most cities, but ref-rich ones (Berlin ~6k, Paris ~4k) can
        # dedup on it exactly rather than geometrically.
        rows["osm_ref"].append(tags.get("ref"))

    # Explicit types for the columns inference gets wrong: an all-null osm_ref
    # would land as pa.null(), and plant_date needs date32 (see EXTENDING.md on
    # type drift).  The canonical columns are enforced below anyway.
    table = pa.table(
        {
            **{
                k: pa.array(v)
                for k, v in rows.items()
                if k not in ("cultivar", "plant_date", "osm_ref")
            },
            "cultivar": pa.array(rows["cultivar"], type=pa.string()),
            "plant_date": pa.array(rows["plant_date"], type=pa.date32()),
            "osm_ref": pa.array(rows["osm_ref"], type=pa.string()),
        }
    )
    for name, dtype in (extra_null_columns or {}).items():
        table = table.append_column(name, pa.nulls(table.num_rows, type=dtype))
    # An unmapped city's empty answer (OSM_UNMAPPED_CITIES) has no coordinates
    # to validate; every other city never reaches here empty.
    if table.num_rows:
        table = validate_coordinates(table, city=city_name, city_code=city_code)
    return enforce_tree_schema(
        table, city=city_name, data_source=OSM_DATA_SOURCES[city_code]
    )


def extract_city(
    city_code: str,
    city_name: str | None = None,
    extra_null_columns: dict | None = None,
) -> pa.Table:
    """Fetch, normalise and publish one city's OSM trees.

    The whole body of `raw/osm_extract.py`, run once per code it is given.
    Publishing to GCS is the last step and the meaningful one: it is what
    marks the city's Parquet stale.
    """
    if country := osm_country(city_code):
        raise ValueError(
            f"{city_code} is in {country}'s one extract; stage the country: osm_extract.py {country}"
        )
    name = city_name or osm_city_label(city_code)
    if city_code not in OSM_DATA_SOURCES:
        raise ValueError(
            f"{city_code} is not in OSM_DATA_SOURCES; add it there and to that "
            f"city's `{city_code.lower()}_source` enum before extracting"
        )
    # Default from the registry exactly as `stage_city_rows` does, so the two
    # paths cannot drift on the *columns* either.  They did: the scaffolded
    # shim passes nothing, and Copenhagen's bootstrap staged a parquet without
    # `borough` while its model declared it -- the refresh then failed with
    # `Table "dkcph_osm_tree_info" does not have a column named "borough"`,
    # which is a long way from "the manual extract forgot an argument".
    extras = (
        extra_null_columns
        if extra_null_columns is not None
        else OSM_EXTRA_NULL_COLUMNS.get(city_code)
    )
    table = build_table(fetch_osm_trees(city_code), city_code, name, extras)
    name_on_gcs = staging_name(city_code)
    # Written locally first, then published. The GCS object is the artifact;
    # nothing is committed, because git does not preserve mtime and a committed
    # staging file made every fresh clone look like newly extracted data.
    out = Path(tempfile.gettempdir()) / name_on_gcs
    pq.write_table(table, out)
    upload_staging(out, name_on_gcs)
    # Not `null_count`: since the sentinel landed, `species` is never null, so
    # a null count would report every row as identified.  OSM tree nodes are
    # ~99% species-less, and that ratio is the thing worth seeing in the log.
    species = table.column("species").to_pylist()
    with_species = sum(1 for v in species if v not in SPECIES_SENTINELS)
    with_ref = table.num_rows - table.column("osm_ref").null_count
    print(
        f"{name}: published {table.num_rows} rows "
        f"({with_species} with species, {with_ref} with osm_ref) to {name_on_gcs}",
        file=sys.stderr,
    )
    return table


def stage_city_rows(
    city_code: str,
    city_name: str | None = None,
    extra_null_columns: dict | None = None,
) -> pa.Table:
    """Fetch and normalise one city's OSM trees: the staging stream's table.

    The body of `osm_staging/osm_rows.py`, the one datasource script behind
    every city's scheduled extract job: `trilogy refresh` materialises the
    staging parquet from this stream, so DuckDB writes it to GCS with the job's
    HMAC credentials and no google-cloud-storage credential is needed anywhere.

    `extract_city` above is the manual counterpart (fetch + upload from a
    workstation with application-default credentials).  Both paths share
    `fetch_osm_trees` / `build_table`, so they cannot drift on content -- the
    only difference is who writes the GCS object.

    *city_name* and *extra_null_columns* default from `OSM_CITY_NAMES` /
    `OSM_EXTRA_NULL_COLUMNS` and are arguments only so a caller can override
    them; the shared script passes neither.
    """
    if city_code not in OSM_DATA_SOURCES:
        raise ValueError(
            f"{city_code} is not in OSM_DATA_SOURCES; add it there and to that "
            f"city's `{city_code.lower()}_source` enum before extracting"
        )
    name = city_name or osm_city_label(city_code)
    extras = (
        extra_null_columns
        if extra_null_columns is not None
        else OSM_EXTRA_NULL_COLUMNS.get(city_code)
    )
    return build_table(fetch_osm_trees(city_code), city_code, name, extras)
