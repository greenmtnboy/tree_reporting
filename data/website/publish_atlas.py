#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb", "numpy", "pillow"]
# ///

"""Publish the arborary.world atlas: everything the site needs from every tree.

    gs://trilogy_public_models/arborary/website/v1/atlas/index.json
    gs://trilogy_public_models/arborary/website/v1/atlas/images/{sha256}.webp

Run by the `publish-website-atlas` [[cloud.job]] (`website_atlas.preql` `call`s
this script) after the homepage and species feeds. The site used to scan every
city's parquet on each deploy for these; now it downloads this feed.

The index holds:

- `atlas`: per city, the tree count by kind of source and the median position;
  per country, the leading species; per catalogued species, the largest trunks.
- `profiles`: per city, the size, crown, planting and native-range breakdowns
  the city pages chart.
- `maps`: per country with published boundaries, the tree-dot images
  (`country_maps.py`) and the projection they were drawn with.

The cities are the ones the live homepage feed counts trees in, and the species
the ones in the live species release, so the three feeds describe one site.

Each city is read once, at the generation listed when the run started, or at
the live one when the city republished since. The run stops early when no input
and no code changed. Images are content-addressed and uploaded first; the index
is the commit point, written with `x-goog-if-generation-match`. An image no
index has named for RETAIN_DAYS is deleted.

Locally, for a few cities, writing nothing to the bucket:

    uv run website/publish_atlas.py --dry-run --country Luxembourg --output-dir /tmp/atlas
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "world"))

import country_maps  # noqa: E402
from publish_blocks import IMMUTABLE_CACHE_CONTROL, MANIFEST_CACHE_CONTROL, Bucket, connect, gone  # noqa: E402
from publish_homepage import (  # noqa: E402
    BUCKET, OBJECT as HOMEPAGE, PUBLIC_HOST, SENTINELS, TREES_BASE, HmacClient, PublishError, city_url, dumps,
    ecoregion_url, enrichment_url, head_generation, now_iso, pinned, read_json, slugify,
)
from publish_species import INDEX as SPECIES_INDEX, ROOT as SPECIES_ROOT  # noqa: E402

SCHEMA_VERSION = 1
PREFIX = "arborary/website/v1/atlas"
INDEX = f"{PREFIX}/index.json"
FRAMES = HERE / "country_frames.json"
#: The rows every city carries whatever its inventory; any other source is the
#: city's own or a local partner's.
GENERIC_SOURCES = {"PREDICTED_": "predicted", "OSM_": "osm", "COMMUNITY_": "community", "SATELLITE_": "satellite"}
#: Trunks over this many inches are data errors, as in the species release.
MAX_DBH = 240
LARGEST = 5
LEADING = 3
#: A candidate with fewer trees than this share of the live index's is refused.
KEPT_RATIO = 0.75
RETAIN_DAYS = 3
REPIN_ATTEMPTS = 3
#: Cities read at a time.
WORKERS = 4
SENTINEL_SQL = ", ".join(f"'{s}'" for s in SENTINELS)


def log(message: str) -> None:
    print(f"[atlas] {message}", flush=True)


def builder_version() -> str:
    """A digest of the code and frames that shape the output, so a change to them rebuilds."""
    digest = hashlib.sha256()
    for path in (Path(__file__), HERE / "country_maps.py", FRAMES):
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:16]


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


def object_name(url: str) -> str:
    return url.removeprefix(f"{PUBLIC_HOST}/{BUCKET}/")


class Inputs:
    """Generations of public objects: from a listing with credentials, else a HEAD each."""

    def __init__(self, bucket: Bucket | None):
        self.listed: dict[str, dict] = {}
        self.bucket = bucket
        if bucket:
            for prefix in (object_name(TREES_BASE) + "/", HOMEPAGE, SPECIES_INDEX, f"{PREFIX}/"):
                self.listed |= bucket.listing(prefix)

    def generation(self, name: str) -> int | None:
        if self.bucket:
            return (self.listed.get(name) or {}).get("generation")
        return head_generation(f"{PUBLIC_HOST}/{BUCKET}/{name}")

    def read(self, name: str) -> tuple[dict, int]:
        generation = self.generation(name)
        if not generation:
            raise PublishError(f"gs://{BUCKET}/{name} is missing")
        return read_json(pinned(f"{PUBLIC_HOST}/{BUCKET}/{name}", generation)), generation

    def file_info(self, name: str, generation: int) -> dict:
        """Match size and modification time to the exact generation used for the scan."""
        meta = self.listed.get(name)
        if meta and meta["generation"] == generation:
            size, modified = meta["size"], meta["modified"]
        else:
            # Local dry runs and a city replaced after the initial listing.
            url = pinned(f"{PUBLIC_HOST}/{BUCKET}/{name}", generation)
            with urlopen(Request(url, method="HEAD"), timeout=60) as response:
                size = int(response.headers["Content-Length"])
                modified = parsedate_to_datetime(response.headers["Last-Modified"])
        return {"bytes": size, "last_modified": modified.isoformat(timespec="seconds")}


def read_catalogue(inputs: Inputs) -> dict:
    index, _ = inputs.read(SPECIES_INDEX)
    return read_json(f"{PUBLIC_HOST}/{BUCKET}/{SPECIES_ROOT}/releases/{index['revision']}/catalogue.json") | {
        "revision": index["revision"]}


def species_key(catalogue: dict) -> str:
    """Stable across timestamp-only republishes. Keep in sync with website/scripts/build_atlas.py."""
    fields = ("species", "rank", "is_genus_only", "slug", "common_name")
    rows = sorted([[s[k] for k in fields] for s in catalogue["species"]])
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def inputs_key(cities: list[dict], generations: dict[str, int], species_digest: str, version: str) -> str:
    """What the output depends on. The homepage moves daily; only its roster matters here."""
    roster = [[c["code"], c["name"], c["country"], c.get("ecoregion")] for c in cities]
    return hashlib.sha256(json.dumps([version, species_digest, roster, generations], sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------------------
# One city
# ---------------------------------------------------------------------------


def source_kind(data_source: str | None) -> str:
    for prefix, kind in GENERIC_SOURCES.items():
        if (data_source or "").startswith(prefix):
            return kind
    return "municipal" if data_source else "unknown"


def load_city(con, url: str, code: str) -> list[dict]:
    # Older inventories can predate the crown width column.
    parquet = con.read_parquet(url)
    columns = parquet.columns
    stamp = f"{code.lower()}_published_data_updated_through"
    if stamp not in columns or not code.isalnum():
        raise PublishError(f"{code}: missing publication timestamp")
    crown = "crown_width_m::DOUBLE" if "crown_width_m" in columns else "NULL::DOUBLE"
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE records AS
        SELECT "{stamp}" AS updated_through, species, tree_id::VARCHAR AS tree_id,
               diameter_at_breast_height::DOUBLE AS dbh, {crown} AS crown,
               plant_date, longitude::DOUBLE AS longitude, latitude::DOUBLE AS latitude, data_source,
               coalesce(starts_with(data_source, 'PREDICTED_'), false) AS predicted
        FROM read_parquet(?)
    """, [url])
    return [{"name": name, "type": str(kind)} for name, kind in zip(columns, parquet.types)]


def read_city(con, city: dict, url: str, context: dict, frame: dict | None) -> dict:
    """Everything the feed says about one city, from one read of its file."""
    columns = load_city(con, url, city["code"])
    sources = Counter()
    breakdown = con.execute("""
        SELECT data_source, count(*) FROM records GROUP BY 1 ORDER BY 2 DESC, 1
    """).fetchall()
    for source, n in breakdown:
        sources[source_kind(source)] += n
    trees, lon, lat, updated = con.execute("""
        SELECT count(*), round(median(longitude), 5), round(median(latitude), 5),
               epoch(max(updated_through)) FROM records
    """).fetchone()
    if not trees:
        raise PublishError(f"{city['code']}: no trees, but the homepage counts them")
    result = {
        "inventory": {
            "columns": columns,
            "updated_through": datetime.fromtimestamp(updated, timezone.utc).isoformat(timespec="seconds")
            if updated is not None else None,
            "sources": [{"data_source": source, "trees": n} for source, n in breakdown],
        },
        "place": {
            "url": city_url(city["code"]), "name": city["name"], "country": city["country"], "trees": trees,
            "predicted": sources["predicted"], "osm": sources["osm"], "municipal": sources["municipal"],
            "coordinates": [lon, lat] if lon is not None and lat is not None else None,
        },
        "species": dict(con.execute("""
            SELECT species, count(*) FROM records WHERE species IS NOT NULL GROUP BY 1
        """).fetchall()),
        "largest": con.execute(f"""
            SELECT species, tree_id, dbh FROM records
            WHERE dbh > 0 AND dbh <= {MAX_DBH} AND tree_id <> '' AND species IS NOT NULL AND NOT predicted
            QUALIFY row_number() OVER (PARTITION BY species ORDER BY dbh DESC, tree_id) <= {LARGEST}
        """).fetchall(),
        "profile": city_profile(con, city.get("ecoregion"), context),
        "dots": None,
    }
    if frame:
        rows = con.execute("""
            SELECT longitude, latitude, predicted FROM records WHERE longitude IS NOT NULL AND latitude IS NOT NULL
        """).fetchnumpy()
        result["dots"] = country_maps.pixels(
            frame["projection"], rows["longitude"], rows["latitude"], rows["predicted"])
    con.execute("DROP TABLE records")
    return result


def native_range_bucket(region: dict | None, native_ids: set[int], regions: dict) -> str | None:
    """Compare each taxon once, even when it occurs in several native regions."""
    if not region or not native_ids:
        return None
    if region["id"] in native_ids:
        return "ecoregion"
    matches = [regions.get(i, (None, None)) for i in native_ids]
    if region["biome"] and any(biome == region["biome"] for biome, _ in matches):
        return "biome"
    if not region["biome"] or not region["realm"] or not all(biome for biome, _ in matches):
        return None
    if any(realm == region["realm"] for _, realm in matches):
        return "realm"
    return "elsewhere" if all(realm for _, realm in matches) else None


def city_profile(con, location: dict | None, context: dict) -> dict:
    """The breakdowns a city page charts, from the loaded `records`."""
    regions, taxa, ranks = context["regions"], context["taxa"], context["ranks"]
    found = regions.get(location["id"]) if location else None
    region = {**location, "biome": found[0], "realm": found[1]} if found else None
    profile = {"trees": 0, "named": 0, "taxa": 0, "region": region,
               "native_range": Counter(), "dbh": {}, "crown": {}, "plantings": {}}
    genera, families, ranked = Counter(), Counter(), {}
    rows = con.execute(f"""
        WITH classified AS (
            SELECT CASE WHEN trim(species) <> '' AND trim(species) NOT IN ({SENTINEL_SQL})
                        THEN trim(species) END AS name,
                CASE WHEN isfinite(dbh) AND dbh > 0 THEN CASE
                    WHEN dbh < 6 THEN 1 WHEN dbh < 12 THEN 2 WHEN dbh < 24 THEN 3 WHEN dbh < 36 THEN 4
                    ELSE 5 END END AS dbh,
                CASE WHEN isfinite(crown) AND crown > 0 THEN CASE
                    WHEN crown < 3 THEN 1 WHEN crown < 5 THEN 2 WHEN crown < 8 THEN 3 WHEN crown < 12 THEN 4
                    ELSE 5 END END AS crown,
                CASE WHEN year(plant_date) > 1800 AND plant_date <= current_date
                     THEN (year(plant_date) // 10) * 10 END AS decade
            FROM records
        )
        SELECT name, dbh, crown, decade, grouping(name) AS measurement, count(*)
        FROM classified GROUP BY GROUPING SETS ((name), (dbh), (crown), (decade))
        ORDER BY name, dbh, crown, decade
    """).fetchall()
    for name, dbh, crown, decade, measurement, count in rows:
        if measurement:
            for field, bucket in (("dbh", dbh), ("crown", crown), ("plantings", decade)):
                if bucket is not None:
                    profile[field][str(bucket)] = count
            continue
        profile["trees"] += count
        if name is None:
            continue
        if name in ranks:
            ranked[name] = count
        profile["named"] += count
        profile["taxa"] += 1
        genus, family, native_ids = taxa.get(name, (None, None, set()))
        if genus:
            genera[genus] += count
        if family:
            families[family] += count
        bucket = native_range_bucket(region, native_ids, regions)
        if bucket:
            profile["native_range"][bucket] += count
    leaders = sorted(ranked, key=lambda name: (-ranked[name], ranks[name]))[:LEADING]
    profile["leading_species"] = [{"species": name, "trees": ranked[name]} for name in leaders]
    for counts, key in ((genera, "top_genus"), (families, "top_family")):
        if counts:
            name = min(counts, key=lambda name: (-counts[name], name))
            profile[key] = {"name": name, "trees": counts[name]}
    return profile


# ---------------------------------------------------------------------------
# The feed
# ---------------------------------------------------------------------------


def read_context(con, enrichment: str, ecoregions: str, catalogue: dict) -> dict:
    return {
        "regions": {region: (biome, realm) for region, biome, realm in con.execute("""
            SELECT ecoregion_id, biome, realm FROM read_parquet(?) WHERE is_terrestrial
        """, [ecoregions]).fetchall()},
        "taxa": {name: (genus, family, set(ids or [])) for name, genus, family, ids in con.execute("""
            SELECT species, genus, family, native_ecoregions FROM read_parquet(?)
        """, [enrichment]).fetchall()},
        "ranks": {s["species"]: s["rank"] for s in catalogue["species"] if not s["is_genus_only"]},
    }


def build(con, cities: list[dict], read_url, context: dict, catalogue: dict, frames: dict, out: Path) -> dict:
    """The `atlas`, `profiles` and `maps` of the index. Images are written under `out`.

    `read_url(code, again)` names the file to read, and the live one after the
    first turned out to be replaced. One country at a time: its map is half a
    gigabyte while it is being drawn."""
    names = {s["species"]: s for s in catalogue["species"]}
    places, profiles, maps, leading, inventory = {}, {}, {}, {}, {}
    largest = defaultdict(list)
    (out / "images").mkdir(parents=True, exist_ok=True)

    def save(body: bytes) -> str:
        name = f"images/{hashlib.sha256(body).hexdigest()}.webp"
        (out / name).write_bytes(body)
        return name

    by_country = defaultdict(list)
    for city in cities:
        by_country[city["country"]].append(city)
    for country, members in sorted(by_country.items()):
        frame = frames.get(country)
        drawn = set(frame["codes"]) if frame else set()

        def read(city: dict) -> dict:
            for attempt in range(REPIN_ATTEMPTS + 1):
                try:
                    with con.cursor() as cursor:
                        return read_city(cursor, city, read_url(city["code"], attempt > 0), context,
                                         frame if city["code"] in drawn else None)
                except Exception as exc:
                    if attempt == REPIN_ATTEMPTS or not gone(exc):
                        raise
            raise AssertionError("unreachable")

        counts = Counter()
        detail = country_maps.canvas() if drawn & {c["code"] for c in members} else None
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for city, result in zip(members, pool.map(read, members)):
                code = city["code"]
                inventory[code] = result["inventory"]
                places[code], profiles[code] = result["place"], result["profile"]
                for species, n in result["species"].items():
                    if species in names and not names[species]["is_genus_only"]:
                        counts[species] += n
                for species, tree, dbh in result["largest"]:
                    if species in names:
                        largest[species].append((-dbh, code, tree))
                if result["dots"]:
                    country_maps.add(detail, *result["dots"])
        leading[country] = [
            {"species": name, "slug": names[name]["slug"], "common": names[name]["common_name"], "trees": n}
            for name, n in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:LEADING]
        ]
        if detail is not None:
            overview, palette, sections = country_maps.render(detail)
            maps[slugify(country, set())] = {
                "country": country, "projection": frame["projection"], "palette": palette,
                "overview": save(overview), "tiles": {str(i): save(body) for i, body in sections.items()},
            }
        log(f"{country}: {len(members)} cities" + (f", {len(sections) + 1} images" if detail is not None else ""))
    return {
        "atlas": {
            "places": dict(sorted(places.items())),
            "leading": {country: rows for country, rows in leading.items() if rows},
            "largest": {
                name: [{"code": code, "id": tree, "inches": round(-dbh, 3)} for dbh, code, tree in sorted(rows)[:LARGEST]]
                for name, rows in sorted(largest.items())
            },
        },
        "profiles": dict(sorted(profiles.items())),
        "inventory": dict(sorted(inventory.items())),
        "maps": {"grid": country_maps.GRID, "countries": maps},
    }


def images(index: dict | None) -> set[str]:
    """Every image an index names, relative to PREFIX."""
    countries = (index or {}).get("maps", {}).get("countries", {}).values()
    return {name for country in countries for name in (country["overview"], *country["tiles"].values())}


def validate(index: dict, cities: list[dict], live: dict | None) -> None:
    places, profiles = index["atlas"]["places"], index["profiles"]
    roster = {c["code"] for c in cities}
    if places.keys() != roster or profiles.keys() != roster or index["inventory"].keys() != roster:
        raise PublishError("the atlas and the homepage cover different cities")
    for code, place in places.items():
        if place["predicted"] + place["osm"] + place["municipal"] > place["trees"]:
            raise PublishError(f"{code}: source counts exceed its trees")
        if sum(s["trees"] for s in index["inventory"][code]["sources"]) != place["trees"]:
            raise PublishError(f"{code}: source breakdown differs from tree count")
        if profiles[code]["trees"] != place["trees"]:
            raise PublishError(f"{code}: profile and atlas counts disagree")
    if not index["atlas"]["leading"] or not index["atlas"]["largest"]:
        raise PublishError("no species matched the catalogue")
    if live:
        before = sum(p["trees"] for p in live["atlas"]["places"].values())
        after = sum(p["trees"] for p in places.values())
        if after < before * KEPT_RATIO:
            raise PublishError(f"candidate holds {after:,} trees, the live atlas {before:,}")
        lost = live["maps"]["countries"].keys() - index["maps"]["countries"].keys()
        if lost:
            raise PublishError(f"the candidate has no map for {sorted(lost)}")


def stale_images(listed: dict[str, dict], keep: set[str], now: datetime) -> list[str]:
    cutoff = now - timedelta(days=RETAIN_DAYS)
    return sorted(
        name for name, meta in listed.items()
        if name.startswith(f"{PREFIX}/images/") and name.removeprefix(f"{PREFIX}/") not in keep
        and meta["modified"] < cutoff
    )


def publish(bucket: Bucket, index: dict, live: dict | None, live_generation: int, listed: dict[str, dict],
            out: Path) -> None:
    """Images first, the index last, then the images nothing names any more."""
    new = sorted(name for name in images(index) if f"{PREFIX}/{name}" not in listed)

    def upload(name: str) -> None:
        bucket.put(f"{PREFIX}/{name}", (out / name).read_bytes(), content_type="image/webp",
                   cache_control=IMMUTABLE_CACHE_CONTROL)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(upload, new))
    generation = bucket.put(INDEX, dumps(index), content_type="application/json",
                            cache_control=MANIFEST_CACHE_CONTROL, if_generation_match=live_generation)
    log(f"uploaded {len(new)} images; published gs://{BUCKET}/{INDEX} generation {generation}")
    stale = stale_images(listed, images(index) | images(live), datetime.now(timezone.utc))
    for name in stale:
        bucket.delete(name, listed[name]["generation"])
    if stale:
        log(f"deleted {len(stale)} images no index has named for {RETAIN_DAYS} days")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="build and validate, never upload or delete")
    parser.add_argument("--country", action="append", help="only these countries; implies --dry-run")
    parser.add_argument("--output-dir", type=Path, help="keep the index and images here")
    parser.add_argument("--force", action="store_true", help="rebuild even when no input changed")
    args = parser.parse_args(argv)
    dry_run = args.dry_run or bool(args.country)

    started = now_iso()
    client = HmacClient.from_env()
    if client is None and not dry_run:
        raise PublishError("GOOGLE_HMAC_KEY / GOOGLE_HMAC_SECRET are not set")
    bucket = Bucket(client) if client else None
    inputs = Inputs(bucket)
    live, live_generation = inputs.read(INDEX) if inputs.generation(INDEX) else (None, 0)

    homepage, _ = inputs.read(HOMEPAGE)
    cities = [c for c in homepage["stats"]["cities"]
              if c["trees"] > 0 and (not args.country or c["country"] in args.country)]
    if not cities:
        raise PublishError("no populated city to read")
    catalogue = read_catalogue(inputs)
    urls = {c["code"]: city_url(c["code"]) for c in cities} | {
        "enrichment": enrichment_url(), "ecoregions": ecoregion_url()}
    with ThreadPoolExecutor(max_workers=8) as pool:
        generations = dict(zip(urls, pool.map(lambda url: inputs.generation(object_name(url)), urls.values())))
    missing = [key for key, generation in generations.items() if not generation]
    if missing:
        raise PublishError(f"not published: {missing}")

    public_url = f"{PUBLIC_HOST}/{BUCKET}/{INDEX}"
    digest = species_key(catalogue)
    key = inputs_key(cities, generations, digest, builder_version())
    if live and live.get("inputs_key") == key and not args.force:
        log(f"no input changed since {live['generated_at']}; not rebuilding")
        print(f"::trilogy-output name=atlas_feed kind=link value={public_url}", flush=True)
        return 0

    file_info = {}

    def read_url(code: str, again: bool) -> str:
        if again:
            # The city republished after the listing: read the live generation.
            # The key keeps the listed one, so the next run rebuilds.
            generation = head_generation(urls[code])
            if generation is None:
                raise PublishError(f"{code}: {urls[code]} was deleted during the run")
            log(f"{code}: generation {generations[code]} was replaced during the run; reading {generation}")
        else:
            generation = generations[code]
        file_info[code] = inputs.file_info(object_name(urls[code]), generation)
        return pinned(urls[code], generation)

    with tempfile.TemporaryDirectory(prefix="atlas-", ignore_cleanup_errors=True) as tmp:
        out = args.output_dir or Path(tmp) / "out"
        con = connect(Path(tmp))
        try:
            context = read_context(con, pinned(urls["enrichment"], generations["enrichment"]),
                                   pinned(urls["ecoregions"], generations["ecoregions"]), catalogue)
            built = build(con, cities, read_url, context, catalogue,
                          json.loads(FRAMES.read_text(encoding="utf-8")), out)
        finally:
            con.close()
        for code, info in file_info.items():
            built["inventory"][code].update(info)
        index = {"schema_version": SCHEMA_VERSION, "generated_at": started, "inputs_key": key,
                 "species_revision": catalogue["revision"], "species_key": digest, **built}
        validate(index, cities, None if args.country else live)
        body = dumps(index)
        (out / "index.json").write_bytes(body)
        log(f"candidate: {sum(p['trees'] for p in index['atlas']['places'].values()):,} trees, {len(cities)} cities, "
            f"{len(images(index))} images ({sum((out / i).stat().st_size for i in images(index)) / 1e6:.1f} MB), "
            f"index {len(body):,} bytes")
        if dry_run:
            log("dry run: not uploading")
            return 0
        publish(bucket, index, live, live_generation, inputs.listed, out)
    print(f"::trilogy-output name=atlas_feed kind=link value={public_url}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except PublishError as exc:
        print(f"[atlas] not published: {exc}", file=sys.stderr)
        raise SystemExit(1)
