# The seamless world

The map draws the trees under the camera, whichever inventory published
them. A city is a bookmark: a name, a centre, and the scope of what is said
about it (the URL, the selector, the landmarks, the chat, the dashboards).
Open the map on Boston and fly to Burlington, Vermont, or to San Francisco:
the trees there load and draw, and the bookmark follows the camera.

Before this, a city was the unit of everything. The worker loaded one city's
projection file into one table, and going anywhere else dropped it and loaded
another behind an overlay. #187 had already made the desktop's renderer
city-free (chunks of one global grid); this makes the data and the loader
match it.

## What is published

`publish-world-blocks` (`data/world/publish_blocks.py`, run by
`data/world_tree_blocks.preql`) cuts every city's browser projection into
blocks, once a day, after the projections (and the few listed trees that stand
in no city, `raw/world_trees.preql`, under the city code `WORLD`):

```
gs://trilogy_public_models/duckdb/trees/world/v1/
  manifest.json                    the list of blocks; the commit point
  blocks/{key}-{hash}.parquet      one Web Mercator z12 tile of trees
  vocab-{hash}.parquet             every value of the string columns
  notable-{code}-{hash}.parquet    one city's notable trees: name and blurb
  state-{hash}.parquet             each city's rows fingerprinted by block; the next run's, not the map's
```

- **A block** is the z12 tile `key = x * 4096 + y`: the grid the desktop's
  point chunks already use (`CHUNK_ZOOM` in `src/src/workers/cityPoints.ts`),
  7.2 km across in Boston. It holds every tree in it whichever city
  published it, in the projection's columns less its watermark and the
  notable text (`tree_name`, `significance`, `significance_source`). Rows are in
  Morton order of their z20 tile, so a phone's z14 cell is one run of rows.
- **A block's position is a DECIMAL**, `latitude` as `DECIMAL(9,7)` and
  `longitude` as `DECIMAL(10,7)`: degrees to seven decimals (about a
  centimetre), written with Parquet v2's encodings (`BLOCK_TYPES`). Parquet
  stores a DECIMAL as its scaled integer, which v2 delta-packs: over rows in
  Morton order that is a few bits a tree, where the projection's doubles,
  their low bits noise below any survey's precision, were a third of a
  block. Measured on 2026-12-02 over the 43 blocks around San Francisco
  (1.04M trees): 27.6 MB as doubles, 18.8 MB as decimals (−32%); the rest of
  a block is mostly `tree_id`, whose 20- and 36-character hashes do not
  compress. A bulk prediction's id is no longer one: it names the model,
  the imagery year and the detection's z28 Web Mercator cell as a z-order
  code (`prediction_id` in `imagery_model/src/urban_tree_ml/bulk_predict.py`),
  so trees next to each other in a block share most of their id. Measured on
  2026-12-10 over the 87 blocks under the four predicted metros (13.9M rows,
  13.2M of them predictions): `tree_id` 159.9 MB -> 66.1 MB, the blocks
  303.5 MB -> 209.7 MB (-31%), the id still 25 characters. The names, the degrees and the manifest's format are unchanged:
  the worker's scan casts the position to DOUBLE, as it always did. The
  phone's footer reader (`parquetFooter.ts`) scales the integer statistics
  by the column's declared scale to prune row groups.
- **A crown width is written to the centimetre** (`BLOCK_ROUNDED`). An
  imagery model's estimate is a float32 widened to a double, and its low
  bits were 3% of San Francisco's block; no inventory records a crown finer
  than a centimetre.
- **A tree two inventories both publish** (an OpenStreetMap node inside two
  cities' territories) is written once, to the first city by code. The
  projections carry 15,459 such rows today; drawn from city files they were
  two trees on one spot.
- **The vocabulary** is one file for the world, `(kind, value)` rows for the
  five string columns the worker stores as ENUMs (city, source, species,
  cultivar, display name).
- **The notable files**, one per city with a notable tree, hold one row
  per block row whose `notable` bit is set: `tree_id, city, tree_name,
  significance, significance_source`. A block carries only the bit; the map
  fetches a city's file when one of its notable trees' cards opens
  (`docs/NAMED_TREES_AND_CROWN_POSITION.md`). Each city's manifest entry
  names its file in `notable` (null without one). Per city, like every
  published file, so a register's growth costs only its own city's reads.
- **The manifest** lists each block as `[key, rows, hash, [city index, rows,
  ...]]`, and each city with its tree count. 61 KB today.

Measured on 2026-11-09 from the 44 published projections: 14,479,144 trees in
1,301 blocks, 353 MB (the projections are 459 MB; the blocks are zstd). The
median block holds 893 trees, the 99th percentile 130,000, the largest
321,837 (Bogotá). The build takes two to three minutes under a 2.5 GB DuckDB
memory limit.

### Content-addressed, manifest last

A block's name carries a hash of its bytes, and so do the vocabulary's and
each notable file's.
That buys four things:

- Everything one manifest names belongs together, whichever run wrote it: a
  reader never sees a block beside a vocabulary that lacks its values, which
  matters because a block's strings are cast into ENUMs built from the
  vocabulary.
- Blocks are immutable, served `max-age=31536000, immutable`. The bucket's
  default hour of caching, which makes a rebuilt city file look stale, does
  not apply; a revisit reads from the browser's cache.
- A block whose trees did not change keeps its name and is not uploaded
  again. The build is deterministic: two runs over the same projections name
  all 1,301 files the same (`test_a_rebuild_of_the_same_trees_names_every_file_the_same`).
- The manifest is the only mutable object, written last with
  `x-goog-if-generation-match`, `max-age=300`.

Files no manifest names are deleted once they are three days old
(`RETAIN_DAYS`), and never the files of the manifest being replaced. A tab
keeps the manifest it opened with; if a block it names is gone it reads the
manifest again and starts over (`resetWorld` in the worker).

### A run rebuilds only what changed

Nearly every projection is republished daily, for its watermark, with the
trees it had, so a file's generation does not say whether its trees changed.
Each run fingerprints every city's rows block by block (`state-{hash}.parquet`,
named by the manifest's `state`) and compares them with the last run's:

- A block that differs is rebuilt with the eight around it, since a tree two
  cities publish can stand on either side of a block's edge. The rows of one
  more ring are loaded to settle those repeats, and not written.
- Every other block keeps its entry from the live manifest.
- The vocabulary adds to the live one. A value no tree has any more stays
  until the next full rebuild.
- A projection whose generation did not move is not read at all.

Every block is rebuilt when there is no fingerprint to compare with, when the
script or DuckDB changed, when a file the live manifest names is missing,
and when the changed blocks and their surroundings hold over 70% of the trees
(`FULL_SHARE`). `--full` asks for it. None is scheduled: the tests hold an
incremental run to a full one's files, and the one difference left in the
trees is an id two cities publish more than a block apart. Ids are unique to
a city or to a position, except OpenStreetMap's, so that takes a node moved
kilometres into another city, and lasts until the city it left is extracted
again. A full rebuild counts them as `far_repeats`: none of 187.7 million
trees on 2026-12-31.

Each run reports what it did as its `world_build` output: why it was full (or
null), how many blocks changed and were rebuilt, and the seconds each step
took.

### Guards

A candidate with fewer than 75% of the live manifest's trees, or missing a
city the live manifest has, is refused and the live one keeps serving: the
same ratio `@kept` holds each projection to, never a row floor. `--force`
publishes a deliberate shrink. A city with no projection yet is skipped with
a log line and joins once it has one.

### Why a script and not a model

Trilogy writes a target as one file. A target written as a set of files
keyed by an expression, with a manifest, is the proposal in
`docs/TRILOGY_BUCKETED_OUTPUT_SPEC.md`; pytrilogy 0.3.475 has `partition by`
for table engines and for reading hive-style files, not for writing them.
Until it does this is a `run` job in the shape of the homepage feed's: the
script builds, validates and uploads, and the spec says what would replace
it with a declaration. The per-city projections stay: they are this job's
input, and the bookmark's city-wide reads.

### Running it

```bash
cd data
# Build and validate against the bucket, upload nothing:
uv run world/publish_blocks.py --dry-run --output-dir /tmp/world
# From projections already on disk:
uv run world/publish_blocks.py --dry-run --inputs-dir /path/to/projections --output-dir /tmp/world
# Every block, not only those whose trees changed: add --full
# Publish (GOOGLE_HMAC_KEY / GOOGLE_HMAC_SECRET):
envx run -f ../.env -- uv run world/publish_blocks.py
```

To run the map against a local build, serve the output directory with CORS
and set `VITE_WORLD_BASE_URL` to it.

## How the map reads it

### The worker holds cells, not a city

`src/src/workers/duckdbPipeline.worker.ts`. At start it fetches the manifest
and the vocabulary, creates the ENUM types and an empty `trees_fast`. No tree
is loaded. From then on the rows are one table per held **cell**, and
`trees_fast` is a view over them:

| | cell | budget | loads when |
|---|---|---|---|
| desktop | a whole block (z12) | 3,000,000 rows | the resident layer or the sprites ask for a block |
| phone | a sixteenth of one (z14) | 300,000 rows (150,000 on the low tier) | a tile asks for a cell |

Past its budget the worker drops the cells farthest from the camera, never
one within its policy's radius and never one a read is using. This is the
phone's window from `docs/MOBILE_LOAD_BUDGET.md` with a block file as its
source instead of a range read of a city file, and the desktop now runs the
same rules with a larger cell. There is no whole-city mode.

How a cell's rows arrive depends on how much of its block it is:

- **A desktop wants the whole block**, so the worker fetches the file with
  `fetch`, six at a time, and hands DuckDB the bytes. DuckDB-wasm reads a
  remote file through synchronous range requests, one at a time, and a metro
  is a hundred and fifty blocks.
- **A phone wants a sixteenth of it**, so DuckDB range-reads the row groups
  its cells fall in from the published file, as it read a window out of a
  city's projection. San Francisco's first phone view is 24 cells of four
  blocks of 3.6 MB each; fetched whole that was 14.6 MB for a third of the
  rows.
- **A phone on one street wants a cell or two of one block**, and there the
  range reads lose: DuckDB-wasm's read-ahead doubles to a megabyte past every
  seek, so two cells of Boston's 3.6 MB South End block were 22 requests in
  a row and 4.6 MB (6.5 s at 9 Mbps). A load that touches two blocks or fewer
  reads them from memory instead (`WHOLE_BLOCK_LOADS`): the worker fetches
  the bytes and registers them with the engine as the file.
- **A small block is fetched whole, a large one in part.** Nine blocks in
  ten are under 30,000 trees (a megabyte) and are one request, kept for the
  block's next cell. A city centre's is not: Boston's is 129,000 trees and
  4.1 MB, and on a phone's link it was the last thing the first trees waited
  for. For those (`SPARSE_BLOCK_ROWS`) the worker reads the file's footer
  itself (`parquetFooter.ts`), fetches the row groups whose latitude and
  longitude ranges reach the cells' box, side by side, and hands the engine a
  buffer the size of the file with only those filled (`sparseBlocks.ts`).
  The engine prunes row groups by the same rule and reads nothing else: two
  cells of that block were five of thirteen row groups, 1.6 MB in three
  requests, when blocks were written in 10,240-row groups; at the 4,096 they
  are written in now it is 1.0 MB. What was not fetched is 0xFF, which the engine cannot parse, so a
  read that ever strayed there throws and the load is made again from the
  whole file; a failed range request does the same.
- **Near Me asks as soon as it has a fix** (`prefetchWindowAt`), beside the
  engine's download: for the bytes its opening view's cells need, and, once
  the engine is up, for those cells to be loaded, without waiting for the
  first tile to ask.

The phone's crowns load only the cells on screen (`TreeRenderView.view`). They
reach 1.8 km, nine z14 cells, and asking for all of them made a street's first
view most of a block. `pnpm bench:nearby` is the measure: every request
between the Near Me tap and the first trees, under a shaped network.

A generic read (the landmarks list, a chat's SQL) sees the cells held when it
runs and does not wait for loads in flight: a desktop is fetching the rest
of a metro in the background for a minute after it opens.

### A read names the cells it is about

DuckDB plans a `UNION ALL` a branch at a time. Measured on native DuckDB 1.4
with the world cut into block tables, a bounding-box count over a view of:

| tables in the view | 10 | 50 | 150 | 400 | 1,301 |
|---|---|---|---|---|---|
| ms per query | 4 | 18 | 63 | 133 | 470 |

So the reads that run on every pan do not go through `trees_fast`:

- **Point chunks** (`getPointChunks`) read the chunk's own block table.
- **Sprites** (`getMapTrees`) read the held cells under the view
  (`scopeSql`), and fall back to the view only when the view is too wide to
  list (64 cells).
- **The tree card** names `TREES_AT_TOKEN` and sends the tree's position;
  the worker loads that cell if it was dropped and substitutes its table.
- **A filter** written against the published schema (`FROM trees`) follows
  the scope: the scoped read defines a CTE named `trees` over the same
  cells, which shadows the view. Every query the map publishes is row-local
  (a URL species filter, a chat's rule or id list), which is what makes that
  sound.

Tiles (the phone, and a desktop without WebGL2) still read the view, as the
phone's window did; a phone holds at most a hundred or so cells.
`trees_fast` is redefined lazily, before the next read that uses it, not
after every load.

### The desktop's resident layer

`src/src/composables/treeDotsLayer.ts`. The chunk directory is the manifest:
every block on the planet with its count, from no query. The layer asks for
the chunks in view nearest first, in batches of at most 300,000 trees or 24
files so the near ones draw while the rest download, then the chunks within
45 km on the ground in the background, and keeps up to 6,000,000 points as
typed arrays (more than the worker holds as rows: a chunk the worker has
dropped is still drawn, and is loaded again if its card or its colours are
asked for).

A point's identity is its chunk and its row number in the block file (`rn`),
which is stable for as long as the manifest is.

**Below z9 nothing new is loaded** (`LOAD_MIN_ZOOM`). A 1280 px view at z9 is
about 200 km across; a zoom lower is several metros and millions of trees
for dots a fraction of a pixel wide. What is held stays drawn, and the
city markers say where the rest is.

### The bookmark follows the camera

`followBookmark` in `TreeMap.vue`, on every `moveend` at z10 or closer. The
city under the map's centre is the leading city of its block, or of the
fullest block within two (`bookmarkAt`), so a park or a harbour is still
that city and open country is no city. When it differs from the bookmark:

1. the worker puts the new city in context (`setCityContext`: its
   landmarks, one small file fetched whole; no tree moves);
2. the lifecycle adopts it with no phase change, so no overlay and no intro;
3. the URL's `city` is replaced, and the selector, the title and the
   landmarks follow.

Nothing is redrawn. The map's default query is the world's
(`WORLD_MAP_QUERY`), so the worker sees the same query before and after, and
the query watcher returns early when nothing the map draws has changed.

The bookmark does not follow while a chat answer about the city is painted
on the map (a bounded answer's id filter or colour override), or in the
nearby picker. A chat rule is about every tree, so the bookmark follows
under it and the rule stays when the bookmark moves. Picking a city from the selector or a globe marker still flies there
with the swoop; it now ends on trees that load for the view, not a city load.

### What the chat publishes

The chat used to publish one city's answer: a query run once over the
bookmark's file, its ids hashed into a table the tile reads joined, dropped
when the bookmark moved. Under a world of blocks that is a filter that ends
at the city limit. `publish_results` now has two shapes
(`lib/chatQueryScope.ts` tells them apart from the Trilogy text):

- **A per-tree rule**: `select tree_id where genus = 'Quercus'`, optionally
  with an `override_color`. It compiles against `models/map_trees.preql`,
  whose one tree datasource is the worker's `trees` view, so the SQL reads
  the rows the map holds and no inventory's file. The worker asks it of each
  cell as the cell loads (`applyTreeRule` in `loadWindowCells`, before the
  cell is readable, so no tile is cached from a cell the rule has not
  reached) and keeps the answers in the same two id-keyed tables, dropping
  a cell's answers when the cell is evicted. A filter to oaks is still a
  filter to oaks in the next city, and a tile or chunk read costs what an
  id list always did. The species dimension is read from the worker's
  `species_enrichment` table when the rule's columns are in it. A rule's
  palette is the hex literals in its SQL, known before a row is read, and
  grows only if the rule computes a colour it does not name.
- **A bounded answer**: anything that ranks, limits or aggregates ("the 50
  largest trees") depends on which rows it is asked over, so it still runs
  once against the published files, as before, and must name its ground: a
  city filter, or a latitude and longitude range around a landmark. An
  unbounded one is refused with an error that says how to bound it. The
  same check guards the map's `run_query`, which would otherwise read every
  inventory's rollup.

`clear_published_results` and the legend's "Show all trees" drop either.

### What is still a city

- `trees_published`: the bookmarked city's projection file, read in place,
  for a species count or a deep-linked tree. The view is bound to the file by
  the first read that names it (`publishedView` in the worker), not when the
  bookmark is set: binding reads the file's footer, eight requests for
  Boston, and the first tree used to wait behind it. Unchanged for phones; a desktop
  used to read these from its loaded table, and now reads the file's
  `tree_id` column (Boston: 33 of its 75 MB, less than the 75 MB the old
  city load fetched before it could answer).
- Landmarks, the dashboards, the species page, and the chat's bounded
  reads (`run_query`, a ranked publish). A chat rule is not.
- The colour of the season: the leaf-shade scheme takes its phase from the
  bookmark's hemisphere, for the whole map.

### Colour by trunk diameter

Was a per-tree table built from the trees held when the scheme was turned
on, so a tree paged in afterwards had no row in it and took the fallback
colour (a phone's window already had this gap). It is now a rule over the
row (`dbhColorSql`), like the tree-form colours.

## Tests

- `data/raw/tests/test_publish_world_blocks.py`: the cut, the dedup, the
  vocabulary, determinism, the guards, what the clean-up may delete, the job
  wiring, and the column contract with the worker.
- `src/src/workers/cityTables.test.ts`, `worldBlocks.test.ts`: the tables and
  the manifest helpers under native DuckDB.
- `src/src/workers/duckdbPipeline.wasm.test.ts` and
  `duckdbPipeline.window.wasm.test.ts`: the worker on DuckDB-WASM against a
  synthetic two-city world, as a desktop and as a phone.
- `src/e2e/seamless-world.spec.ts`: Boston to Burlington to San Francisco on
  a desktop, the URL it ends on reopening there, and Boston to Burlington on
  a phone, against the published blocks.

## Not done

- **Low zooms draw only what is held.** Below z9 a metro that was never
  visited is its city marker (the markers run to z9 for that reason). A
  first cut drew a dot per block from the manifest instead; it read as
  green smudges beside the real trees and was taken out. A sampled or aggregated
  level per coarse tile would let the real colours reach z6 everywhere.
- **A desktop's first view of a dense block is the whole block.** Bogotá's
  densest is 322k rows, about 8 MB, and nothing draws there until it has
  arrived. Splitting the blocks over some size into their z14 cells in the
  manifest would let the middle of the view draw first.
- **A phone's travel between cities is still the selector's flight.** Its
  zoom floor follows the ground but goes no further out than z11 (z13 over
  the densest metros), so it cannot zoom out and pan across a state; what is
  seamless on a phone is a border (Boston into its neighbours).
- **The per-city projections are still published.** They are the block
  job's input and the bookmark's city-wide reads. Building the blocks from
  the rollup and reading `trees_published` from the blocks of a city would
  retire them.
- **Load time has not been compared with the city load it replaces.** Run
  `pnpm bench:memory` and `pnpm bench:tiles` against a preview before and
  after; the numbers in `docs/MOBILE_LOAD_BUDGET.md` are the city load's.
