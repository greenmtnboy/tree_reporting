"""Write the world tiles and the city files built from them (docs/WORLD_TILES.md).

Every tree is settled in a Web Mercator z11 tile. From the manifests this writes

  raw/tiles/z11_{x}_{y}.preql      one per tile a city's territory touches: the
                                   source rows of every city within MARGIN of
                                   it, its staged predictions, LIDAR heights;
                                   published to tiles/z11_{x}_{y}_v2.parquet
  raw/{code}/{slug}_tree_city.preql  the city's published parquet,
                                   {code}_tree_info_v2.parquet, read back from
                                   its tiles: what every consumer reads

and the jobs between the `sync_tiles: jobs` markers in trilogy.toml: a
`tile-{x}-{y}` for each tile. tools/sync_cities.py writes each city's
`source-{code}` (its hand-written tree model, on the city's own cron) and
`city-{code}` (the file above); tiles, cities and their derived jobs share
TILE_SCHEDULE, so the platform orders them by the datasources they name.

Run by sync_cities.py; tests/test_world_tiles.py fails while it would write
anything. Edit the city's tree model or its manifest, never a file this writes.
"""

from __future__ import annotations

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
TILES = RAW / "tiles"
TOML = DATA / "trilogy.toml"
JOBS_MARKERS = ("# >>> sync_tiles: jobs\n", "# <<< sync_tiles: jobs\n")
NOTE = "# Written by tools/sync_tiles.py: edit {what}, not this.\n"
# Tiles, the cities read back from them and the cities' derived jobs: one
# daily tick, early enough to settle before the 06:00 UTC core chain.
TILE_SCHEDULE = "0 0 1 * * *"
TILE_TIMEOUT = 3600
# A tile with a city that publishes predictions holds up to 2.9 million rows
# (Prince George's, 2026-12-15); every other tile is an inventory's few
# thousand to a few hundred thousand.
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


# Keep the generated models' prose short: 2,203 tiles ship in the cloud bundle
# (tests/test_cloud_jobs.py budgets it), so a sentence per tile is ~250 KB.
# The `{x}_row` datasources name the files a model reads by the names their
# jobs write, so a city's source-{code} runs before its tiles, and its tiles
# before the city.
def tile_model(world: World, inputs: TileInputs) -> str:
    name = inputs.name
    edges = "".join(f"""
key {name}_{code.lower()}_row string;
root datasource {world.by_code[code].slug}_tree_source (
    tree_id: {name}_{code.lower()}_row,
)
grain ({name}_{code.lower()}_row)
file f`{url(f"{code.lower()}_tree_source_v{{data_version}}.parquet")}`;
""" for code in inputs.sources)
    return f"""# World tile {name} (docs/WORLD_TILES.md).
{NOTE.format(what="the cities' manifests")}
import ..tile_common;

property <*>.{name}_inputs_through datetime; # the newest of the tile's inputs
root datasource {name}_inputs (
    data_updated_through: {name}_inputs_through
)
file `../tile_probe.py`('{inputs.argument()}');
{edges}
root datasource {name}_trees extends world_tile_trees ()
file `../tile_trees.py`('{inputs.argument()}');

datasource {name} extends world_tile_trees (
    published_data_updated_through: {name}_inputs_through,
)
{published(f"tiles/{name}_v{{data_version}}.parquet")}
where tree_id is not null
freshness by {name}_inputs_through
assert @sources_kept(tree_id, 0.75)
assert @predictions_kept(tree_id, 0.25);
"""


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


def jobs_block(world: World) -> str:
    predicted = {c.code for c in world.cities if c.predicted}
    out = [JOBS_MARKERS[0]]
    for tile, inputs in world.tiles.items():
        memory = TILE_MEMORY_PREDICTED if predicted & set(inputs.sources) else TILE_MEMORY
        key = inputs.name.removeprefix("z11_").replace("_", "-")
        out.append(f"""[[cloud.job]]
key = "tile-{key}"
name = "urban-tree-tile-{key}"
entrypoint = "raw/tiles/{inputs.name}.preql"
operation = "refresh"
schedule = "{TILE_SCHEDULE}"
timeout_seconds = {TILE_TIMEOUT}
memory_mb = {memory}

""")
    out.append(JOBS_MARKERS[1])
    return "".join(out)


def planned() -> dict[Path, str]:
    world = World(load_all())
    files = {TILES / f"{inputs.name}.preql": tile_model(world, inputs) for inputs in world.tiles.values()}
    for city in world.cities:
        files[city.path.parent / f"{city.slug}_tree_city.preql"] = city_model(world, city)
    toml = TOML.read_text(encoding="utf-8")
    start, end = toml.index(JOBS_MARKERS[0]), toml.index(JOBS_MARKERS[1]) + len(JOBS_MARKERS[1])
    files[TOML] = toml[:start] + jobs_block(world) + toml[end:]
    return files


def leftovers(files: dict[Path, str]) -> list[Path]:
    """A tile no city touches any more, or a city file of a city gone."""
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
        TILES.mkdir(exist_ok=True)
        for p in stale:
            p.write_text(files[p], encoding="utf-8", newline="\n")
        for p in gone:
            p.unlink()
    return 1 if "--check" in argv and (stale or gone) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
