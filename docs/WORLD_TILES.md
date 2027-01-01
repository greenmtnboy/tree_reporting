# Trees settled by world tile

Every tree the map draws is settled in one place: a Web Mercator **z11 tile**
(four of the map's z12 blocks). A city's own sources are merged by the city;
everything that is about ground rather than a city (bulk imagery predictions,
LIDAR heights) is joined to those trees by the tile; and the per-city files
every consumer reads are rebuilt from the tiles. The published contract does
not change: `{code}_tree_info_v2` and the four derived files keep their names,
columns and meaning.

This replaces the per-city prediction partition and the latitude bands that
the largest predicted counties needed (Prince George's 9.9M trees could not
merge in one job; a tile holds at most 2.9M, 2026-12-15).

## The flow

```
source-{code}    city sources (municipal, community, satellite, OSM, notable)
                 -> tree_dedup -> {code}_tree_source_v2.parquet
                                       |
staged predictions, one file a tile ---+--- canopy staging, per survey
                                       |
tile-{x}-{y}     the source rows inside the tile, the tile's predictions
                 not absorbed by a source tree, LIDAR height for every row
                 whose inventory recorded none
                 -> tiles/z11_{x}_{y}_v2.parquet
                                       |
city-{code}      the tiles of the city, `where city = '{code}'`
                 -> {code}_tree_info_v2.parquet          (the contract)
                                       |
derived-{code}   unchanged: predictions, browser, vocab, review
```

`publish-full`, the world blocks, the homepage and species feeds, the app's
model and the imagery tools read the per-city files as before.

## The tile

- **The grid.** z11 is the map's z12 blocks two by two, so the blocks job only
  ever cuts a tile, never joins across one. The tiles are every z11 tile a
  city's territory touches (2,180 on 2026-12-15, 1,603 of them holding trees);
  there is one model for all of them, `raw/tile.preql`, and a job for each:
  `tools/sync_tiles.py` writes `raw/tiles.csv`, a row a tile,
  `raw/tile_jobs.preql`, which selects them, and the one `[[cloud.job]]`
  entry whose `for_each` names that script (see "One model, a job a
  tile" below).
- **Sources.** A tile reads the source file of every city whose territory
  touches the tile or its margin, limited to the tile plus `MARGIN` (0.005
  degrees, some 550 m, far past any dedup cell), and publishes the source rows
  strictly inside it. Source rows are never merged with each other here: two
  neighbouring cities' inventories stay two inventories, as the city
  boundaries already guarantee.
- **Predictions.** The tile's staged predictions are given the city whose
  territory holds them (`in_city_territory`, only cities that set
  `predicted = true`; a detection in no such city is dropped, as before) and
  are dropped where a source tree shares any of the four staggered dedup cells
  of that city's `DEDUP_CELL_METRES` with them: `tree_dedup.preql`'s rule for
  a prediction, which is absorbed by any other tree and lends it nothing. A
  surviving prediction publishes as a one-row cluster, as it always has
  (`cluster_id = tree_id`, `merged_sources = data_source`).
- **Heights.** A source row arrives with its inventory's recorded
  `height_m` or none. Every row still without one, source or prediction,
  takes the LIDAR crown over its published position from the canopy tables
  that touch the tile (the snap-grid cell lookup of `shared/tile_build.py`),
  so a survey covers ground, not a city: LIDAR supplements the inventory,
  never overrides it (docs/TREE_HEIGHT.md). Every city publishes `height_m`;
  only the cities a survey covers publish `height_crown_radius_m`
  (`has_heights` in `tools/sync_tiles.py`).

- **Notable trees.** A source tree that is one of Wikipedia's [individual
  trees](https://en.wikipedia.org/wiki/List_of_individual_trees) takes its
  name and description, and one no source holds is added (see "Notable trees" below).

What changes in the values: an inventory tree no longer lists the predictions
it absorbed in `merged_sources`/`merged_tree_ids`; a prediction is matched
against the source trees' published (corrected) positions rather than their
raw ones; and a height is the crown over the published tree, not the best
crown over any member of its cluster.

## Notable trees

A city's own register of notable trees is a partition of its model
(`EXTENDING.md`, "Notable registers"). Wikipedia's list covers the world a
tree or two a city, so it is joined here, by ground, and no city is wired for
it.

- **The register.** `register-individualtrees` (Saturday) reads the page's
  "Living" tables for which trees and their species, and each tree's Wikidata
  item for its point, name and description, into
  `staging/individualtrees_register_staging.parquet`
  (`raw/shared/individual_trees.py`). Wikidata is CC0 and none of the page's
  prose is copied; the card links the article.
- **The point.** Wikidata's stated precision is often a default, so a point is
  as good as the better of what it states and the digits it is written in. One
  known to a kilometre (two decimals) is left out; everything finer is in.
- **The link** (`link_worldwide` in `raw/shared/notable.py`). The nearest
  source tree of the same species within 30 m (of the genus when none of the
  species is), and only if it stands out: the next like it is twice as far, and
  farther than the point's own precision past the first. Failing that, a tree
  within 5 m of the same genus, or with no species recorded, is the same tree;
  one without a species takes the list's. Predictions are never named.
- **One that is no source tree is added** (`add_notables`), as an OpenStreetMap
  node would be: `wikidata-{item}`, `data_source` `WIKIDATA`, in the city whose
  ground it stands on. It joins before predictions are absorbed, so the crown a
  model saw there is dropped for it. This is where the list differs from a
  city's own register, whose unmatched rows are dropped.
- **Outside every city** no tile covers the ground, so `world-trees`
  (`raw/world_trees.preql`, in the core's tick) publishes the rest as
  `world_tree_browser_v2.parquet`, shaped like a city's browser projection, and
  the block publisher reads it as one. Its `city` is `WORLD`, which no registry
  lists: the map draws the trees and keeps its bookmark, and they are in no
  city's count, dashboard or chat scope. A reported correction to one has no
  city to be published by.
- **A city comes first.** A name or blurb the tree already has (a city's
  register, an approved report) is kept.
- **The watermark.** A tile with a listed tree on its ground is stale when
  the register is staged again, which it is when the page or an item changed;
  the other tiles never are. A tree taken off the list keeps its name until the
  tile next rebuilds for another reason. Before the register's first run a
  tile builds without it; a read that fails is a failed tile, not one with its
  names gone.

## Staging

Bulk predictions are staged one file per tile,
`staging/z11_{x}_{y}_predicted_staging.parquet` in the jobs' us-east1 bucket
(`staged_tile_name`), one row group per z13 map tile inside it. A row's `city`
names the run that predicted it, never who publishes it; the tile decides that
by territory. A missing file is a tile with no predictions.

`bulk_predict upload` writes them (`imagery_model`): `assemble` records the
plan tiles the run predicted (`coverage.json`), and `upload` patches each world
tile the run touches, replacing the published rows on that ground with the
run's and keeping the rest, so two runs (or two cities' runs) share a tile.
Before the tiles it uploads the run's imagery inventory, the scenes behind each
`imagery_version` (docs/AERIAL_COVERAGE.md). The masks
(`imagery_model/prediction_masks/`) are ground too and apply to every
tile they cover. Then the tile jobs rebuild on their next tick; a forced run
of `tile-{x}-{y}` publishes at once.

## Jobs and order

| job | cron | reads | writes |
|---|---|---|---|
| `source-{code}` | the city's own | its sources | `{code}_tree_source_v2` |
| `tile-{x}-{y}` | daily | sources, staged tile, canopy, the individual trees | `tiles/z11_{x}_{y}_v2` |
| `city-{code}` | daily | its tiles | `{code}_tree_info_v2` |
| `derived-{code}` | daily | `{code}_tree_info_v2` | the four derived files |

Tiles, cities and derived share one cron, so the platform orders them by what
they read and write. A tile is stale when a source, its staged predictions,
a canopy table it reads or, with a listed tree on its ground, the register
of them moved; a city when one of its tiles did.

### One model, a job a tile

Every tile job runs `raw/tile.preql`. What makes it a tile is its parameters:

| parameter | example | used for |
|---|---|---|
| `x`, `y` | `321`, `707` | the file the job publishes, `tiles/z11_{x}_{y}_v2.parquet` |
| `inputs` | `z11_321_707\|CAVIC\|` | the argument of `tile_probe.py` and `tile_trees.py`: name, source cities, canopy tables |

`raw/tiles.csv` holds a row a tile, `raw/tile_jobs.preql` binds it as a
datasource and selects it, and one entry in `trilogy.toml` declares the jobs:

```toml
[[cloud.job]]
key = "tile-{x}-{y}"
name = "urban-tree-tile-{x}-{y}"
entrypoint = "raw/tile.preql"
for_each = "raw/tile_jobs.preql"
```

`trilogy cloud sync` runs the script and makes a job of each row of its last
select. A column typed as a job
setting (`int::job_memory_mb`, from `std.cloud`, for the tiles holding predictions or a multi-million-tree inventory) sets it for that
row's job; the other columns are its parameters. The jobs keep the keys they
had when each had a model of its own, so their history carries over.

The platform identifies a tile job's output by the file its parameters name,
and a city's model names its tiles' files, so `city-{code}` waits on exactly
its own tiles.

To build one tile by hand:

```
trilogy refresh raw/tile.preql --param x=321 --param y=707 --param 'inputs=z11_321_707|CAVIC|'
```

On the platform, a forced run of `tile-{x}-{y}` names the datasource
`world_tile`, which is the same in every tile job.

## Why the rollup is still one file

`full_tree_info_v2.parquet` repeats what the tiles hold, so pointing its
readers at the tiles, or splitting it, was measured on 2026-12-27 (108,858,106
rows either way; 1.38 GB in one file, 1.97 GB in 2,329 tiles with their extra
columns). It stays one file:

- **Reading the tiles is slower for every reader.** Counting trees by city and
  species from a workstation took 13 s over the file and 73 s over the tiles;
  held to a worker's two threads, 40 s and 358 s. The cost is requests, so a
  worker beside the bucket pays less, but `refresh-rollups` builds nine files
  from the rollup in 283 s of its 900 s. The browser reads the rollup too, for
  questions about every city, and would open 2,329 files.
- **Splitting by country saves little.** 11 of 31 countries had a tile move
  that day, and they hold 92% of the rows; the tiles that moved hold 12%. The
  US alone is 78%.
- **Writing it is cheap.** `publish-full` took 4 minutes of its 30.

It does not hold for a billion rows. In a straight line from today's run
times, `refresh-rollups` passes its 15-minute timeout near 350M rows and
`publish-full` its 30 minutes near 800M, and any split of the file is still
read whole every day.
The way out is to stop reading every tree, with the tiles as the source: each
tile publishes its partial counts and the rollups add those up, and a repeated
id is looked for inside a tile (two cities listing one tree list it at one
position). Rollups first. Not started.
