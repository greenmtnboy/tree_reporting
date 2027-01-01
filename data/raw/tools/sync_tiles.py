"""Write the world tiles and the city files built from them (docs/WORLD_TILES.md).

Every tree is settled in a Web Mercator z11 tile. From the manifests this writes

  raw/tile.preql                   the one tile model: the source rows of
                                   every city within MARGIN of the tile, its
                                   staged predictions, LIDAR heights;
                                   published to tiles/z11_{x}_{y}_v2.parquet
  raw/tiles.csv                    a row for each tile a city's territory
                                   touches: the parameters of its job
  raw/tile_jobs.preql              those rows as a model, selected
  raw/{code}/{slug}_tree_city.preql  the city's published parquet,
                                   {code}_tree_info_v2.parquet, read back from
                                   its tiles: what every consumer reads

and the entry between the `sync_tiles: jobs` markers in trilogy.toml, which
`trilogy cloud sync` reads as a `tile-{x}-{y}` job for each row
tile_jobs.preql selects. tools/sync_cities.py writes each city's
`source-{code}` (its hand-written tree model, on the city's own cron) and
`city-{code}` (the file above); tiles, cities and their derived jobs share
TILE_SCHEDULE, so the platform orders them by the datasources they name.

Run by sync_cities.py; tests/test_world_tiles.py fails while it would write
anything. Edit the city's tree model or its manifest, never a file this writes.
"""

from __future__ import annotations

import csv
import io
import re
import sys
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
RAW = TOOLS.parent
DATA = RAW.parent
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(RAW))

from city_manifest import City, load_all  # noqa: E402
from shared.canopy import CANOPY_STAGED_WITH  # noqa: E402
from shared.ingest import CITY_TERRITORY  # noqa: E402
from shared.tile_build import TileInputs  # noqa: E402
from shared.world_tiles import MARGIN, tile_name, tiles_of_boxes  # noqa: E402

BUCKET = "trilogy_public_models/duckdb/trees"
TILE_MODEL = RAW / "tile.preql"
TILE_ROWS = RAW / "tiles.csv"
TILE_JOBS = RAW / "tile_jobs.preql"
TILES = RAW / "tiles"  # a model a tile, before the one model: removed where found
TOML = DATA / "trilogy.toml"
JOBS_MARKERS = ("# >>> sync_tiles: jobs\n", "# <<< sync_tiles: jobs\n")
NOTE = "# Written by tools/sync_tiles.py: edit {what}, not this.\n"
# Tiles, the cities read back from them and the cities' derived jobs: one
# daily tick, early enough to settle before the 06:00 UTC core chain.
TILE_SCHEDULE = "0 0 1 * * *"
TILE_TIMEOUT = 3600
# A tile with a city that publishes predictions holds up to 2.9 million rows
# (Prince George's, 2026-12-15), and a city whose own job needs as much holds
# them without any (Pune's census puts 1.9 million trees in one tile); every
# other tile is an inventory's few thousand to a few hundred thousand.
TILE_MEMORY_PREDICTED = 8192
TILE_MEMORY = 2048

# The tree columns every city's file carries, in the order the city builds
# published them (tree_dedup.preql's published_tree_info).
BASE = (
    "tree_id", "city", "species", "?tree_name", "?plant_date", "?diameter_at_breast_height",
    "?latitude", "?longitude", "?submission_photo_url", "?cultivar", "?crown_width_m",
    "?height_m", "?significance", "?significance_source", "cluster_id", "merged_sources", "?merged_tree_ids",
    "reported_missing", "data_source",
)
# A column some cities' targets add, as the target line reads (with the city's
# code as X), and what the city's file writes for it.
EXTRAS = {
    "?borough,": "?borough",
    "?source_latitude,": "?source_latitude",
    "?source_longitude,": "?source_longitude",
    "?position_adjustment,": "?position_adjustment",
    "?position_shift_m,": "?position_shift_m",
    "X_border_duplicate,": "{lc}_border_duplicate: border_duplicate",
}
# What a target line may carry that every file already has.
KNOWN = {"data_source: X_source,", "?species,", "X_published_data_updated_through,",
         "X_published_data_updated_through", "published_data_updated_through: X_published_data_updated_through,",
         "published_data_updated_through: X_published_data_updated_through",
         "border_duplicate: X_border_duplicate,"}


def canopy_owners() -> dict[str, set[str]]:
    """Each canopy table, by its owner's code, and the cities it covers."""
    owners = {p.name.split("_")[0].upper() for p in (DATA / "canopy_staging").glob("*_canopy_staging.preql")}
    covers = {code: {code} for code in owners}
    for city, owner in CANOPY_STAGED_WITH.items():
        covers.setdefault(owner, {owner}).add(city)
    return covers


def has_heights(code: str) -> bool:
    """Whether the city's file carries LIDAR heights: it is surveyed."""
    return any(code in cities for cities in canopy_owners().values())


def source_model(city: City) -> Path:
    return city.path.parent / f"{city.slug}_tree_info.preql"


def target_lines(city: City) -> list[str]:
    """The column lines of the city's source target, with its code as X."""
    text = source_model(city).read_text(encoding="utf-8")
    found = re.search(
        rf"^partial datasource {city.slug}_tree_source extends published_tree_info \((.*?)\n\)\n", text, re.S | re.M
    )
    if not found:
        raise ValueError(f"sync_tiles: {source_model(city)} has no `{city.slug}_tree_source` target")
    return [re.sub(city.lc, "X", line.strip()) for line in found.group(1).strip().splitlines()
            if line.strip() and not line.strip().startswith("#")]


def contract_columns(city: City) -> list[str]:
    """The columns of the city's published file, as its target datasource writes them."""
    extras, base = [], list(BASE)
    for line in target_lines(city):
        if line == "?species,":
            # The city's species may be null (an inventory without one), and
            # its file says so: a non-null binding would drop those rows in
            # every join the app plans.
            base[base.index("species")] = "?species"
            continue
        if line in KNOWN:
            continue
        if line not in EXTRAS:
            raise ValueError(f"sync_tiles: {city.code}'s target stores {line!r}, which a tile does not carry "
                             "(shared/tile_build.py EXTRA_COLUMNS, tile_common.preql, EXTRAS here)")
        extras.append(EXTRAS[line].format(lc=city.lc))
    heights = ["?height_crown_radius_m"] if has_heights(city.code) else []
    return [*base, *extras, *heights]


@dataclass
class World:
    cities: list[City]

    @cached_property
    def territory(self) -> dict[str, tuple]:
        return {c.code: tuple(CITY_TERRITORY[c.code]) for c in self.cities}

    @cached_property
    def city_tiles(self) -> dict[str, list[tuple[int, int]]]:
        """The tiles each city's own ground touches."""
        return {code: sorted(tiles_of_boxes(boxes)) for code, boxes in self.territory.items()}

    @cached_property
    def tiles(self) -> dict[tuple[int, int], TileInputs]:
        """Every tile, with the cities whose source rows reach it (their
        ground within MARGIN of it) and the canopy tables over it."""
        reach: dict[tuple[int, int], set[str]] = {}
        for code, boxes in self.territory.items():
            for tile in tiles_of_boxes(boxes, margin=MARGIN):
                reach.setdefault(tile, set()).add(code)
        surveyed: dict[tuple[int, int], set[str]] = {}
        for owner, covered in canopy_owners().items():
            for code in covered:
                for tile in tiles_of_boxes(self.territory.get(code, ())):
                    surveyed.setdefault(tile, set()).add(owner)
        owned = {t for tiles in self.city_tiles.values() for t in tiles}
        return {
            tile: TileInputs(tile_name(*tile), tuple(sorted(reach[tile])), tuple(sorted(surveyed.get(tile, ()))))
            for tile in sorted(owned)
        }

    @cached_property
    def by_code(self) -> dict[str, City]:
        return {c.code: c for c in self.cities}


def url(path: str) -> str:
    return f"https://storage.googleapis.com/{BUCKET}/{path}"


def published(path: str) -> str:
    return f"file f`{url(path)}`:f`gcs://{BUCKET}/{path}`"


# One model for every tile. A tile job hands it the tile as parameters
# (`[[cloud.job]] for_each`, TILE_ROWS): `x` and `y` name the file it
# publishes, `inputs` is the argument of the two programs. The platform
# identifies each job's output by that file, so a city-{code} job, whose model
# names its tiles' files, waits on exactly its own tiles.
def tile_model() -> str:
    return f"""# A world tile (docs/WORLD_TILES.md): one model, a job per tile.
{NOTE.format(what="the cities' manifests")}#
# Locally, with a row of tiles.csv:
#   trilogy refresh raw/tile.preql --param x=321 --param y=707 --param 'inputs=z11_321_707|CAVIC|'

import tile_common;

param x string; # the tile's z11 column
param y string; # and row
param inputs string; # name|source cities|canopy tables (shared/tile_build.py TileInputs)

property <*>.tile_inputs_through datetime; # the newest of the tile's inputs
root datasource tile_inputs (
    data_updated_through: tile_inputs_through
)
file `./tile_probe.py`(inputs);

root datasource tile_trees extends world_tile_trees ()
file `./tile_trees.py`(inputs);

datasource world_tile extends world_tile_trees (
    published_data_updated_through: tile_inputs_through,
)
{published("tiles/z11_{x}_{y}_v{data_version}.parquet")}
where tree_id is not null
freshness by tile_inputs_through
assert @sources_kept(tree_id, 0.75)
assert @predictions_kept(tree_id, 0.25);
"""


def tile_jobs_model() -> str:
    """The tile jobs as a model: `for_each` runs it and makes a job of every
    row of its last select."""
    return f"""# The tile jobs, a row each (docs/WORLD_TILES.md): what the tile entry's
# `for_each` in trilogy.toml reads. `x`, `y` and `inputs` become the job's
# parameters. `memory` is typed as std.cloud's `job_memory_mb`, which is what
# makes it the job's memory rather than a fourth parameter.
{NOTE.format(what="the cities' manifests")}
import std.cloud;

key x int; # the tile's z11 column
key y int; # and row
property <x, y>.inputs string; # name|source cities|canopy tables
property <x, y>.memory int::job_memory_mb; # only where a tile needs more than the entry's

datasource tile_jobs (
    x: x,
    y: y,
    inputs: inputs,
    memory_mb: ?memory,
)
grain (x, y)
file `./{TILE_ROWS.name}`;

select x, y, inputs, memory order by x asc, y asc;
"""


def large_cities(world: World) -> set[str]:
    """The cities whose tiles get `TILE_MEMORY_PREDICTED`."""
    return {c.code for c in world.cities if c.predicted or c.job("city")["memory_mb"] >= TILE_MEMORY_PREDICTED}


def tile_rows(world: World) -> list[dict[str, str]]:
    """A row a tile job: its parameters, and its memory where it differs."""
    large = large_cities(world)
    return [
        {
            "x": str(x),
            "y": str(y),
            "inputs": inputs.argument(),
            "memory_mb": str(TILE_MEMORY_PREDICTED) if large & set(inputs.sources) else "",
        }
        for (x, y), inputs in world.tiles.items()
    ]


def rows_csv(world: World) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=["x", "y", "inputs", "memory_mb"], lineterminator="\n")
    writer.writeheader()
    writer.writerows(tile_rows(world))
    return out.getvalue()


def city_model(world: World, city: City) -> str:
    lc, tiles = city.lc, [tile_name(*t) for t in world.city_tiles[city.code]]
    files = ",\n".join(f"    f`{url(f'tiles/{t}_v{{data_version}}.parquet')}`" for t in tiles)
    edges = "".join(f"""
key {lc}_{t}_row string;
root datasource {t} (
    tree_id: {lc}_{t}_row,
)
grain ({lc}_{t}_row)
file f`{url(f'tiles/{t}_v{{data_version}}.parquet')}`;
""" for t in tiles)
    writes = "".join(f"    {c},\n" for c in contract_columns(city))
    return f"""# {city.name}'s published parquet: its trees in the {len(tiles)} world tiles its
# ground touches (docs/WORLD_TILES.md). What every consumer reads.
{NOTE.format(what=f"{city.slug}_tree_info.preql or city.toml")}
import ..tile_common;

property <*>.{lc}_tiles_published_through datetime; # when the newest of the city's tiles was published
root datasource {lc}_tile_files (
    data_updated_through: {lc}_tiles_published_through
)
file `../tile_probe.py`('{city.code}:{",".join(tiles)}');

root datasource {lc}_tiles extends world_tile_trees ()
file [
{files}
];
{edges}
partial datasource {city.slug}_tree_info (
{writes}    {lc}_published_data_updated_through: {lc}_tiles_published_through,
)
grain (tree_id)
complete where city = '{city.code}'
{published(f"{lc}_tree_info_v{{data_version}}.parquet")}
where city = '{city.code}'
freshness by {lc}_tiles_published_through
assert @sources_kept(tree_id, 0.75)
assert @predictions_kept(tree_id, 0.25);
"""


def jobs_block() -> str:
    """One entry for every tile job: `trilogy cloud sync` runs TILE_JOBS and
    makes a job of each row it selects (pytrilogy >= 0.3.595). The column
    it types as `job_memory_mb` overrides the entry's; its other columns are the
    job's parameters."""
    return f"""{JOBS_MARKERS[0]}[[cloud.job]]
key = "tile-{{x}}-{{y}}"
name = "urban-tree-tile-{{x}}-{{y}}"
entrypoint = "raw/{TILE_MODEL.name}"
operation = "refresh"
schedule = "{TILE_SCHEDULE}"
timeout_seconds = {TILE_TIMEOUT}
memory_mb = {TILE_MEMORY}
for_each = "raw/{TILE_JOBS.name}"

{JOBS_MARKERS[1]}"""


def tile_jobs(world: World) -> dict[str, dict]:
    """The tile jobs the entry stands for, by key, as a sync expands them."""
    jobs = {}
    for row in tile_rows(world):
        key = f"tile-{row['x']}-{row['y']}"
        jobs[key] = {
            "key": key,
            "name": f"urban-tree-{key}",
            "entrypoint": f"raw/{TILE_MODEL.name}",
            "operation": "refresh",
            "schedule": TILE_SCHEDULE,
            "timeout_seconds": TILE_TIMEOUT,
            "memory_mb": int(row["memory_mb"] or TILE_MEMORY),
            "parameters": {k: row[k] for k in ("x", "y", "inputs")},
        }
    return jobs


def planned() -> dict[Path, str]:
    world = World(load_all())
    files = {TILE_MODEL: tile_model(), TILE_ROWS: rows_csv(world), TILE_JOBS: tile_jobs_model()}
    for city in world.cities:
        files[city.path.parent / f"{city.slug}_tree_city.preql"] = city_model(world, city)
    toml = TOML.read_text(encoding="utf-8")
    start, end = toml.index(JOBS_MARKERS[0]), toml.index(JOBS_MARKERS[1]) + len(JOBS_MARKERS[1])
    files[TOML] = toml[:start] + jobs_block() + toml[end:]
    return files


def leftovers(files: dict[Path, str]) -> list[Path]:
    """A city file of a city gone, or a tile model from before there was one."""
    found = [*TILES.glob("z11_*.preql"), *RAW.glob("*/*_tree_city.preql")]
    return sorted(p for p in found if p not in files)


def main(argv: list[str]) -> int:
    files = planned()
    stale = [p for p, text in files.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    gone = leftovers(files)
    for p in stale + gone:
        if p not in (TOML,) and len(stale) + len(gone) > 40 and "--verbose" not in argv:
            continue
        print(f"{'would change' if '--check' in argv else 'changed'} {p.relative_to(DATA)}")
    if len(stale) + len(gone) > 40:
        print(f"{'would change' if '--check' in argv else 'changed'} {len(stale) + len(gone)} files")
    if "--check" not in argv:
        for p in stale:
            p.write_text(files[p], encoding="utf-8", newline="\n")
        for p in gone:
            p.unlink()
        if TILES.is_dir() and not any(TILES.iterdir()):
            TILES.rmdir()
    return 1 if "--check" in argv and (stale or gone) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
