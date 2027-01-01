#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb>=2"]
# ///

"""Publish the inventory of the aerial imagery our tree detections come from.

    gs://trilogy_public_models/duckdb/imagery/aerial_coverage_v1.parquet
    gs://trilogy_public_models/arborary/website/v1/aerial_coverage.geojson

One row per (label status, model run, imagery version): where on the earth
we have aerial-imagery trees, which model drew them and whether a person
reviewed them, which provider's photography of which year and flight dates
they were read from, and at what resolution (the photography's own, and the
model's). The GeoJSON is the same rows as boxes, for the website's globe.
docs/AERIAL_COVERAGE.md is the reference.

What it reads, all public:

- **The staged prediction tiles** (`staging/z11_{x}_{y}_predicted_staging.parquet`
  in the jobs' us-east1 bucket, docs/WORLD_TILES.md): every bulk prediction
  row carries `run_id` and `imagery_version`, the key of this inventory.
  These are the predictions staged, before a tile drops those an inventory
  tree absorbs: the imagery covers the ground whether or not a municipal
  tree already stands there.
- **The run inventories** (`staging/imagery_inventory/*.parquet`), which
  `bulk_predict upload` publishes before a run's tiles
  (imagery_model/src/tree_predictions/run_inventory.py): per
  `(run_id, imagery_version)` the source scenes, their dates and
  resolutions, and the box of the plan tiles predicted on them. An
  imagery version is a digest of scene ids and cannot be read back into
  scenes, so a key no inventory names publishes with what its version says
  (provider, year), its detections' box, and no scenes.
- **The reviewer's satellite export** (person-accepted detections, the
  `SATELLITE_{code}` partitions), which names each detection's run and
  imagery version and acquisition date.

**A run that changes nothing publishes nothing.** Before reading a row, the
job lists every input and hashes each one's name and generation, plus
`OUTPUT_VERSION`, into an inputs key (`inputs_key`). The live parquet
carries its key in its footer metadata and the GeoJSON at its top level. When
both match the candidate's key, the run stops there: its inputs only move
when someone runs `bulk_predict upload` or the reviewer publishes, so most
days are a listing and two small reads. The script's code is not in the key:
a refactor that publishes the same rows should not republish them. A change
that alters the rows bumps `OUTPUT_VERSION`, or is followed by one
`--rebuild` run.

Every input is read at the generation the listing returned, so a tile
replaced mid-run fails the run rather than mixing two uploads. Publishing
refuses an empty candidate, a row without a provider or year, and a
candidate holding under three quarters of the live file's trees (`--force`
publishes it anyway: a run withdrawn on purpose). Uploads are conditional on
the generation this run read, as the homepage feed's are.

Locally:

    uv run world/publish_aerial_coverage.py --dry-run --output-dir out/
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "website"))

from publish_homepage import (  # noqa: E402
    BUCKET, PUBLIC_HOST, HmacClient, PublishError, now_iso, pinned,
)

STAGING_BUCKET = "trilogy_job_data_us_east1"
STAGING_PREFIX = "duckdb/staging/"
TILE_PATTERN = re.compile(r"^duckdb/staging/z11_\d+_\d+_predicted_staging\.parquet$")
INVENTORY_PREFIX = "duckdb/staging/imagery_inventory/"
REVIEWED_BUCKET = "sf-tree-reporting-published"
REVIEWED_OBJECT = "satellite/published_trees.ndjson"
#: The footer metadata key (parquet) and top-level member (GeoJSON) the inputs key is kept in.
INPUTS_KEY = "inputs_key"
#: Part of the inputs key. Bump it with a change that alters the published rows
#: (a column, a fold, a fallback), so the next run rebuilds although no input moved.
OUTPUT_VERSION = 1

PARQUET_OBJECT = "duckdb/imagery/aerial_coverage_v1.parquet"
GEOJSON_OBJECT = "arborary/website/v1/aerial_coverage.geojson"
CACHE_CONTROL = "public,max-age=300"
#: A candidate with fewer trees than this share of the live file's is refused.
KEPT_RATIO = 0.75

PREDICTED, REVIEWED = "predicted", "reviewed"
_VERSION = re.compile(r"^([a-z]+)(\d{4})?-")


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


def list_public(bucket: str, prefix: str) -> dict[str, int]:
    """`{object name: generation}` under `prefix` of a public bucket (the JSON
    API's listing, which needs no credential on a public bucket)."""
    found: dict[str, int] = {}
    token = ""
    while True:
        url = (f"{PUBLIC_HOST}/storage/v1/b/{bucket}/o?prefix={quote(prefix, safe='')}"
               f"&fields=items(name,generation),nextPageToken&maxResults=1000"
               + (f"&pageToken={quote(token, safe='')}" if token else ""))
        with urlopen(url, timeout=60) as resp:
            page = json.loads(resp.read())
        for item in page.get("items", []):
            found[item["name"]] = int(item["generation"])
        token = page.get("nextPageToken") or ""
        if not token:
            return found


def staged_inputs(listing: dict[str, int]) -> tuple[list[str], list[str]]:
    """Pinned URLs of the staged prediction tiles and of the run inventories."""
    url = lambda name: pinned(f"{PUBLIC_HOST}/{STAGING_BUCKET}/{name}", listing[name])  # noqa: E731
    tiles = sorted(url(n) for n in listing if TILE_PATTERN.match(n))
    inventories = sorted(url(n) for n in listing if n.startswith(INVENTORY_PREFIX) and n.endswith(".parquet"))
    return tiles, inventories


def reviewed_input(listing: dict[str, int]) -> str | None:
    """The pinned URL of the reviewer's export, or None when it is not published."""
    if REVIEWED_OBJECT not in listing:
        return None
    return pinned(f"{PUBLIC_HOST}/{REVIEWED_BUCKET}/{REVIEWED_OBJECT}", listing[REVIEWED_OBJECT])


def inputs_key(urls: list[str], version: int = OUTPUT_VERSION) -> str:
    """One digest of every input's pinned URL (its name and generation) and the output version."""
    return hashlib.sha256("\n".join([f"v{version}", *sorted(urls)]).encode("utf-8")).hexdigest()


def read_reviewed(url: str | None) -> list[dict]:
    """The reviewer's published satellite detections at the listed generation."""
    if url is None:
        return []
    with urlopen(url, timeout=60) as resp:
        text = resp.read().decode("utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------


def model_code(run_id: str) -> str:
    """The run's code in its predictions' ids (bulk_predict.model_code)."""
    return hashlib.sha1(str(run_id).encode("utf-8")).hexdigest()[:4]


def version_parts(version: str) -> tuple[str | None, int | None]:
    match = _VERSION.match(str(version or ""))
    if not match:
        return None, None
    return match.group(1), int(match.group(2)) if match.group(2) else None


def register(con):
    """The macros the build's SQL calls: the run's code in its prediction ids
    (bulk_predict.model_code) and what an imagery version says by itself
    (``naip2023-<digest>``: the provider and the year)."""
    con.execute("create or replace macro model_code(run) as left(sha1(run), 4)")
    con.execute("create or replace macro version_provider(v) as "
                "nullif(regexp_extract(v, '^([a-z]+)(?:[0-9]{4})?-', 1), '')")
    con.execute("create or replace macro version_year(v) as "
                "try_cast(nullif(regexp_extract(v, '^[a-z]+([0-9]{4})-', 1), '') as integer)")
    return con


def connect(workdir: Path):
    import duckdb

    con = duckdb.connect(str(workdir / "coverage.duckdb"))
    con.execute("set memory_limit = '1.5GB'")
    con.execute(f"set temp_directory = '{(workdir / 'spill').as_posix()}'")
    con.execute("install httpfs; load httpfs")
    return register(con)


def load_detections(con, tiles: list[str], reviewed: list[dict]) -> None:
    """`detections`: per (label status, run, imagery version) the trees, the run's
    cities and the trees' box."""
    con.execute("""
        create or replace table detections (
            label_status varchar, run_id varchar, imagery_version varchar, cities varchar[], trees bigint,
            detection_west double, detection_south double, detection_east double, detection_north double,
            reviewed_start date, reviewed_end date)
    """)
    if tiles:
        files = "[" + ", ".join(f"'{u}'" for u in tiles) + "]"
        con.execute(f"""
            insert into detections
            select '{PREDICTED}', run_id, imagery_version, list_sort(list(distinct city)), count(*),
                   min(longitude::double), min(latitude::double), max(longitude::double), max(latitude::double),
                   null, null
            from read_parquet({files}, union_by_name = true)
            where run_id is not null and imagery_version is not null
            group by run_id, imagery_version
        """)
    rows = [
        (str(r.get("city") or "").upper(), str(r["runId"]), str(r["imageryVersion"]), float(r["latitude"]),
         float(r["longitude"]), str(r.get("acquisitionDate") or "")[:10] or None)
        for r in reviewed
        if r.get("runId") and r.get("imageryVersion") and r.get("latitude") is not None and r.get("longitude") is not None
        and not r.get("duplicateOfTreeId")
    ]
    if rows:
        con.execute("create or replace temp table reviewed_rows (city varchar, run_id varchar, imagery_version varchar,"
                    " latitude double, longitude double, acquired date)")
        con.executemany("insert into reviewed_rows values (?, ?, ?, ?, ?, ?)", rows)
        con.execute(f"""
            insert into detections
            select '{REVIEWED}', run_id, imagery_version, list_sort(list(distinct city)), count(*),
                   min(longitude), min(latitude), max(longitude), max(latitude), min(acquired), max(acquired)
            from reviewed_rows group by run_id, imagery_version
        """)


def load_inventories(con, inventories: list[str]) -> None:
    """`inventory`: per (run, imagery version) everything the runs that
    predicted on it recorded, folded (two run directories of one model over
    one mosaic, as a county split into batches, are one row)."""
    con.execute("""
        create or replace table inventory (
            run_id varchar, imagery_version varchar, provider varchar, imagery_year integer,
            acquisition_start date, acquisition_end date, source_item_ids varchar[],
            source_resolution_cm_min double, source_resolution_cm_max double, model_resolution_cm double,
            model_release_sha256 varchar, plan_tiles bigint, west double, south double, east double, north double,
            attribution varchar, licence varchar, run_names varchar[])
    """)
    if not inventories:
        return
    files = "[" + ", ".join(f"'{u}'" for u in inventories) + "]"
    con.execute(f"""
        insert into inventory
        select run_id, imagery_version, any_value(provider), any_value(imagery_year),
               min(acquisition_start), max(acquisition_end),
               list_sort(list_distinct(flatten(list(source_item_ids)))),
               min(source_resolution_cm_min), max(source_resolution_cm_max), max(model_resolution_cm),
               any_value(model_release_sha256), sum(tiles), min(west), min(south), max(east), max(north),
               any_value(attribution), any_value(licence), list_sort(list(distinct run_name))
        from read_parquet({files}, union_by_name = true)
        group by run_id, imagery_version
    """)


def build_coverage(con, published_at: str) -> None:
    """`coverage`: the published rows."""
    con.execute(f"""
        create or replace table coverage as
        select
            d.label_status,
            d.run_id,
            model_code(d.run_id) as model_code,
            d.cities,
            d.imagery_version,
            coalesce(i.provider, version_provider(d.imagery_version)) as provider,
            coalesce(i.imagery_year, version_year(d.imagery_version)) as imagery_year,
            coalesce(i.acquisition_start, d.reviewed_start) as acquisition_start,
            coalesce(i.acquisition_end, d.reviewed_end) as acquisition_end,
            i.source_item_ids,
            i.source_resolution_cm_min,
            i.source_resolution_cm_max,
            i.model_resolution_cm,
            i.model_release_sha256,
            i.attribution,
            i.licence,
            d.trees,
            i.plan_tiles,
            coalesce(i.west, d.detection_west) as west,
            coalesce(i.south, d.detection_south) as south,
            coalesce(i.east, d.detection_east) as east,
            coalesce(i.north, d.detection_north) as north,
            case when i.run_id is null then 'detections' else 'imagery_tiles' end as bounds_source,
            d.detection_west, d.detection_south, d.detection_east, d.detection_north,
            i.run_names,
            '{published_at}'::timestamptz as published_at
        from detections d
        left join inventory i using (run_id, imagery_version)
        order by d.label_status, d.run_id, d.imagery_version
    """)


def summary(con) -> dict:
    rows, trees, uninventoried, uninventoried_trees, bad = con.execute("""
        select count(*), coalesce(sum(trees), 0),
               count(*) filter (where bounds_source = 'detections'),
               coalesce(sum(trees) filter (where bounds_source = 'detections'), 0),
               count(*) filter (where provider is null or imagery_year is null or west > east or south > north)
        from coverage
    """).fetchone()
    return {"rows": rows, "trees": trees, "uninventoried": uninventoried,
            "uninventoried_trees": uninventoried_trees, "invalid": bad}


def validate(stats: dict, live_trees: int | None, *, force: bool = False) -> None:
    if stats["rows"] == 0:
        raise PublishError("the candidate has no rows: no staged prediction tile or reviewed detection was read")
    if stats["invalid"]:
        raise PublishError(f"{stats['invalid']} rows have no provider or year, or an inverted box")
    if live_trees and stats["trees"] < KEPT_RATIO * live_trees and not force:
        raise PublishError(
            f"the candidate holds {stats['trees']:,} trees, under {KEPT_RATIO:.0%} of the live file's "
            f"{live_trees:,}; pass --force if a run was withdrawn on purpose"
        )


def geojson(con, key: str | None = None) -> dict:
    """The rows as boxes: what the globe draws."""
    features = []
    for row in con.execute("""
        select label_status, run_id, model_code, cities, imagery_version, provider, imagery_year,
               strftime(acquisition_start, '%Y-%m-%d'), strftime(acquisition_end, '%Y-%m-%d'),
               source_resolution_cm_min, source_resolution_cm_max, model_resolution_cm,
               attribution, licence, trees, bounds_source, west, south, east, north
        from coverage
    """).fetchall():
        (status, run_id, code, cities, version, provider, year, start, end, res_min, res_max, model_res,
         attribution, licence, trees, bounds_source, west, south, east, north) = row
        features.append({
            "type": "Feature",
            "bbox": [west, south, east, north],
            "geometry": {"type": "Polygon", "coordinates": [[
                [west, south], [east, south], [east, north], [west, north], [west, south],
            ]]},
            "properties": {
                "labelStatus": status, "runId": run_id, "modelCode": code, "cities": list(cities or []),
                "imageryVersion": version, "provider": provider, "imageryYear": year,
                "acquisitionStart": start, "acquisitionEnd": end,
                "sourceResolutionCmMin": res_min, "sourceResolutionCmMax": res_max,
                "modelResolutionCm": model_res, "attribution": attribution, "licence": licence,
                "trees": trees, "boundsSource": bounds_source,
            },
        })
    return {"type": "FeatureCollection", INPUTS_KEY: key, "features": features}


def live_state(con) -> dict:
    """The live files' generations (0 = never published), the parquet's trees,
    and the inputs key each was built from (None for a file built before keys)."""
    state = {"parquet_generation": 0, "geojson_generation": 0, "trees": None,
             "parquet_key": None, "geojson_key": None}
    listed = list_live()
    parquet_generation = listed.get(PARQUET_OBJECT)
    if parquet_generation:
        url = pinned(f"{PUBLIC_HOST}/{BUCKET}/{PARQUET_OBJECT}", parquet_generation)
        state["parquet_generation"] = parquet_generation
        state["trees"] = int(con.execute(f"select coalesce(sum(trees), 0) from read_parquet('{url}')").fetchone()[0])
        state["parquet_key"] = parquet_key(con, url)
    geojson_generation = listed.get(GEOJSON_OBJECT)
    if geojson_generation:
        state["geojson_generation"] = geojson_generation
        with urlopen(pinned(f"{PUBLIC_HOST}/{BUCKET}/{GEOJSON_OBJECT}", geojson_generation), timeout=60) as resp:
            state["geojson_key"] = json.loads(resp.read()).get(INPUTS_KEY)
    return state


def parquet_key(con, path: str) -> str | None:
    """The inputs key in a parquet's footer metadata, or None."""
    found = con.execute(f"select decode(value) from parquet_kv_metadata('{path}') "
                        f"where decode(key) = '{INPUTS_KEY}'").fetchone()
    return found[0] if found else None


def list_live() -> dict[str, int]:
    """The two outputs' live generations, from listings (never the edge cache's HEAD)."""
    listed = {}
    for name in (PARQUET_OBJECT, GEOJSON_OBJECT):
        listed.update({n: g for n, g in list_public(BUCKET, name).items() if n == name})
    return listed


def unchanged(state: dict, key: str) -> bool:
    """Both live files were built from exactly these inputs by this code."""
    return state["parquet_key"] == key and state["geojson_key"] == key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="build and validate, never upload")
    parser.add_argument("--output-dir", type=Path, help="keep the parquet and GeoJSON here")
    parser.add_argument("--force", action="store_true", help="publish a candidate the kept-ratio guard refuses")
    parser.add_argument("--rebuild", action="store_true", help="build and publish even when no input changed")
    args = parser.parse_args(argv)

    client = HmacClient.from_env()
    if client is None and not args.dry_run:
        raise PublishError("GOOGLE_HMAC_KEY / GOOGLE_HMAC_SECRET are not set")
    published_at = now_iso()
    parquet_url = f"{PUBLIC_HOST}/{BUCKET}/{PARQUET_OBJECT}"

    tiles, inventories = staged_inputs(list_public(STAGING_BUCKET, STAGING_PREFIX))
    export = reviewed_input(list_public(REVIEWED_BUCKET, REVIEWED_OBJECT))
    key = inputs_key([*tiles, *inventories, *([export] if export else [])])
    log(f"{len(tiles)} staged prediction tiles, {len(inventories)} run inventories, "
        f"reviewed export {'listed' if export else 'not published'}; inputs key {key[:12]}")

    with tempfile.TemporaryDirectory(prefix="aerial-coverage-") as tmp:
        workdir = Path(tmp)
        con = connect(workdir)
        live = live_state(con)
        if unchanged(live, key) and not args.rebuild:
            log(f"no input changed since the live files were built (key {key[:12]}); not rebuilding")
            con.close()
            print(f"::trilogy-output name=aerial_coverage kind=link value={parquet_url}", flush=True)
            return 0

        out = args.output_dir or workdir / "out"
        out.mkdir(parents=True, exist_ok=True)
        reviewed = read_reviewed(export)
        load_detections(con, tiles, reviewed)
        load_inventories(con, inventories)
        build_coverage(con, published_at)
        stats = summary(con)
        validate(stats, live["trees"], force=args.force)
        parquet_path = out / "aerial_coverage_v1.parquet"
        con.execute(f"copy coverage to '{parquet_path.as_posix()}' "
                    f"(format parquet, compression zstd, kv_metadata {{{INPUTS_KEY}: '{key}'}})")
        body = json.dumps(geojson(con, key), separators=(",", ":")).encode("utf-8")
        (out / "aerial_coverage.geojson").write_bytes(body)
        con.close()
        log(f"candidate: {stats['rows']:,} rows, {stats['trees']:,} trees from {len(reviewed)} reviewed detections "
            "and the staged tiles"
            + (f" (live {live['trees']:,})" if live["trees"] else "")
            + (f"; {stats['uninventoried']:,} rows ({stats['uninventoried_trees']:,} trees) have no run inventory "
               "and are boxed by their detections" if stats["uninventoried"] else ""))

        if args.dry_run or client is None:
            log("dry run: not uploading")
            return 0
        # The parquet first: a run that fails between the two leaves the GeoJSON's
        # old key, so the next run sees a mismatch and publishes both again.
        generation = client.put(BUCKET, PARQUET_OBJECT, parquet_path.read_bytes(),
                                if_generation_match=live["parquet_generation"],
                                content_type="application/vnd.apache.parquet", cache_control=CACHE_CONTROL)
        log(f"published gs://{BUCKET}/{PARQUET_OBJECT} generation {generation}")
        generation = client.put(BUCKET, GEOJSON_OBJECT, body, if_generation_match=live["geojson_generation"],
                                content_type="application/geo+json", cache_control=CACHE_CONTROL)
        log(f"published gs://{BUCKET}/{GEOJSON_OBJECT} generation {generation}")
    print(f"::trilogy-output name=aerial_coverage kind=link value={parquet_url}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
