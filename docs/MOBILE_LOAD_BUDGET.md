# The mobile load budget

Why NYC and Boston crash Safari tabs on phones, what was measured, what the
first stage changed, and the plan for the second. The measurements are from
2026-10-23 on the production build, real GCS data, headless Chromium with an
iPhone 13 profile; "peak" is the renderer process's private memory, which the
page and its dedicated workers (DuckDB included) share.

## The constraint

iOS Safari reloads a tab whose process outgrows its budget: about 1 GB on a
first visit, and 300 to 500 MB after reloads
([WebKit bug 269777](https://bugs.webkit.org/show_bug.cgi?id=269777)). The
map materialises the whole city in the DuckDB-wasm heap, that heap never
shrinks, and the heap's size is set by the *peak* during the city load, not by
what stays resident. So the number to manage is the peak, and every transient
(a hash join, an aggregate, a wide intermediate table) counts as much as the
tables that remain.

## Before and after stage 1

| Load | Rows | Peak before | Peak after | Trees on screen before | after |
|---|---:|---:|---:|---:|---:|
| SF, phone | 145k | 831 MB | 789 MB | 7.2 s | 6.0 s |
| Boston, phone | 404k | 1,033 MB | 879 MB | 24.4 s | 16.9 s |
| NYC, phone | 1.16M | 1,682 MB | 1,064 MB | 16.2 s | 10.1 s |
| NYC, desktop | 1.16M | 2,454 MB | 1,338 MB | 37.6 s | 30.1 s |

Entry JavaScript went from 8.8 MB (2.4 MB gzip) to 3.0 MB (0.8 MB gzip); the
dashboard, species and chat code now load when first shown.

Bytes from GCS did not change (48 MB for NYC, 34 MB of it the city parquet)
and are not the problem: the phone that crashes has finished downloading.

### What the first stage changed

All of it is in `src/`; no published file changed.

- **The city row is narrow** (`src/workers/cityTables.ts`). Species, display
  name, source name, cultivar, source and city are per-city `ENUM` columns,
  two bytes instead of a sixteen-byte string slot plus heap. One tile index
  pair is stored (z20) and coarser zooms shift it; the old table stored
  eight pairs. NYC's resident table went from 393 MB to 145 MB (native
  DuckDB, same storage format as wasm). The `trees` view casts the ENUMs back
  to VARCHAR, so chat SQL and the URL filters see the published types.
- **The vocabularies are read before the rows.** Each ENUM is built from a
  `SELECT DISTINCT` projection of the parquet, so the one row scan casts
  straight into the ENUMs and the wide VARCHAR table never exists. (This
  once said the projection cost no extra bytes as column-chunk range
  requests. It cost none because the worker downloaded the whole file
  anyway; see "Range reads" below.) Retyping
  columns in place after the load was tried first; it materialised the wide
  table and cost four seconds of `ALTER`.
- **The crown prediction is a column, not a table.** The per-city slice is
  joined at load without an aggregate (its grain is one row per tree); only
  the all-city fallback file is aggregated first.
- **No per-tree colour table.** The default colour is a `CASE` over
  `tree_form`; a chat override is a sparse table that exists only while it is
  active and is `COALESCE`d over the default. The city load no longer builds
  a 1.16M-row colour map, and no tile query joins one.
- **Overview tiles are viewport-bounded.** At zooms 11 to 14 a tile is served
  from an aggregate over the 4x4 block of tiles it sits in; nothing builds
  the whole city at once. The whole-city overview batch and the z14
  aggregate cache were the largest single transient after the load itself.
  (Stage 1 kept them for the desktop prewarm; the tile-latency work below
  removed them.)
- `SET preserve_insertion_order = false`: nothing depends on row order, and
  keeping it made every `CREATE TABLE AS` buffer its input.
- **Routing and layout load the dashboards lazily** (`src/router.ts`,
  `MobileLayout.vue`, `App.vue`).
- **The rankings lookup is city-scoped.** `loadTreeRanking` filters the
  312 MB rankings parquet by `ranking_city` as well as id; the file is
  ordered by city, so DuckDB prunes the other cities' row groups from the
  footer. An id-only lookup from the check-in dialog read most of the id
  column.

### What still sets the peak

The timeline for NYC on a phone: 400 MB before any city data (the 34 MB wasm
module compiled, MapLibre, the page), about 1,000 MB at the end of the city
load, 1,064 MB once the first tiles are up. The 600 MB of load growth against
185 MB of resident tables is the parquet read, the predictions join and the
ENUM casts; the wasm heap keeps whatever those grew it to.

How much of that growth the load's SQL shape owns was measured by replaying
the shipped statements in native DuckDB (single thread, NYC, each variant in
a fresh process, peak process memory sampled during the `CREATE TABLE`):

| Load | Peak growth | Time |
|---|---:|---:|
| As shipped: enrichment join, predictions join, vocabulary reads | +260 MB | 0.88 s |
| Same, without the predictions join | +178 MB | 0.70 s |
| One scan of a pre-projected 24 MB parquet, no joins | +173 MB | 0.48 s |

The resident table is 179 MB in all three, so below the predictions join
there is no transient left: the growth is the table. The join is a third of
the native growth, the enrichment join and vocabulary reads cost nothing
measurable, and the other 340 MB the browser shows is wasm's allocator and
range-request buffers, which no file shape changes.

### The browser projection (stage 1b)

The pipeline now publishes the worker's row shape per city
(`data/raw/city_derived.preql`, `{code}_tree_browser_v2.parquet`): the
display name, the growth form and the crown prediction are columns, so the
load is one scan and a cast, with no enrichment join, no predictions join
and no probes. The worker falls back to assembling the shape itself for a
city whose projection is not out yet. `ecoregion_browser_v2.parquet` is the
same for the ecoregion dimension: three columns instead of 5.75 MB.

Measured on NYC, phone layout, the same production build serving both files
from localhost, twice each, with the bench's zoom walk (z13, 15, 16, 17, 18):

| Path | Trees on screen | Renderer at load | Peak over the zoom walk (inflated; see below) |
|---|---:|---:|---:|
| Assembled (the stage 1 load) | 13.2 s, 14.8 s | 973 MB, 981 MB | 1,866 MB, 2,020 MB |
| Projection | 9.0 s, 12.3 s | 988 MB, 970 MB | 2,061 MB, 1,754 MB |

So the projection is worth about three seconds of a thirteen-second load
and nothing at all in memory: wasm's heap after the load is the same with
or without the joins, which the native probe's 80 MB did not predict. The
pipeline job stays because the load is simpler, faster and probe-free, and
because the projection is the file stage 2 partitions.

### The zoom walk's spike was the bench's

The figures above, and every "peak over the zoom walk" measured before
2026-10-27, include a transient of 600 to 850 MB that the page never
allocated. `bench:memory` moved the camera with
`page.evaluate(() => window.__treeMap.jumpTo(...))`; `jumpTo` returns the
map, so Playwright serialized the whole MapLibre object graph back to Node
on every step, tile buffers included, as base64 (1.35 GB of allocation in
1.6 s on the renderer's main thread, attributed to Playwright's own
`innerSerialize` and `typedArrayToBase64` in an allocation profile that
counts collected objects). Over open water the same walk spiked less, which
made it look like the cost of drawing trees. The bench now evaluates a block
body that returns nothing, and reports each step's peak, a per-second
timeline of the step, and the worker's `[Perf]` lines during it.

How it was isolated, for the next spike: `MAP_BENCH_ISOLATE=1` serves the
app cross-origin isolated, which unlocks the per-realm breakdown
(`measureUserAgentSpecificMemory`). That showed DuckDB's heap at 691 MB from
the load to z18, and the JS realms small, so the transient was freed memory
outside both. A memory-infra trace then showed the renderer's main thread
blocked for 1.6 s inside the evaluate, and a CPU and allocation profile of
that one call named the serializer. The worker isolation is safe because it
ships no threaded DuckDB bundle; isolation does not change the engine.

Boston on a phone with the corrected bench, centred on its densest square
(Blue Hills, 62% predicted rows), z13 to z18, two runs each, local files.
The subsets are squares of the published projection cut around that centre:

| Trees loaded | Renderer after load | Peak over the walk | Peak, old bench |
|---:|---:|---:|---:|
| 38k (2 km) | 533 MB | 598, 613 MB | 710, 716 MB |
| 96k (4 km) | 557 MB | 645, 657 MB | 1,072, 1,284 MB |
| 169k (6 km) | 575 MB | 724, 736 MB | 1,190, 1,378 MB |
| 311k (9 km) | 605 MB | 812, 824 MB | 1,430, 1,579 MB |
| 495k (13 km) | 650 MB | 859, 886 MB | 1,283, 1,468 MB |
| 1.57M (whole metro) | 1,173 MB | 1,288, 1,310 MB | 1,924, 2,195 MB |

What sets the peak is the load, plus 100 to 250 MB for the overview zooms
(z13 and z14 aggregate the visible block); z15 to z18 add nothing above
that. DuckDB's heap does not move during the walk. So a phone tab survives
zooming in if it survives the load and the overview, and the levers are the
rows held and the overview batch, not the detail tiles or the crowns. A
window of up to about 500k trees keeps the whole walk under 900 MB; the
whole Boston metro is over budget at the load alone.

Levers, in the order they are worth trying:

1. **Hold a window, not the city.** Done for phones (stage 2 below); the
   file side is `docs/TRILOGY_ORDER_BY_SPEC.md`.
2. **Coarser overview grids at z11 and z12.** Done in the tile-latency work
   below: 128 m at z11, 64 m at z12, where the heatmap is the only layer.
3. **Size the neighbourhood block by tree count, not by zoom.** Now only a
   latency question: the detail-zoom batches do not show in memory.
4. **Replace the spatial extension.** Done 2026-11-16 (`pointTiles.ts`; see
   "Near Me: the wait before the first tree" below). The download was the
   case: 6 MB on the wire and 23 MB of wasm to compile, fetched after the
   engine and before the first tree. The encoding moved to JavaScript costs
   about 50 ms for a street view's 8,300 trees.

## Tile latency

> **Since 2026-11-16 the worker has no spatial extension and no z15 feature
> table.** Tile queries return rows and `pointTiles.ts` encodes them, so
> there is no `ST_AsMVTGeom` for the wasm planner to push into a scan and no
> per-tree geometry worth materialising. What follows is how the tile path
> got its batching; read "feature table" and `ST_AsMVT` as history.

Stage 1 made the map slower to use while making it cheaper to load, and
the load bench could not see it: it settles at one camera. `pnpm bench:tiles`
covers interaction. It loads a city, waits for the desktop intro to land,
then jumps through z11 to z18 with pans and records, per step, the time until
the camera is still and every tile is loaded ("settled"), when the trees
source's first tile arrived and how long the rest trickled in, and the
renderer's memory. Boston, desktop 1400x900, each build served from
localhost against the same live data (1.57M rows, 62% of them predicted;
the stage 1 table above measured Boston at 404k):

| Step | Before stage 1 (f380c0c) | Stage 1 + 1b | Batching fixes | + intro fix |
|---|---:|---:|---:|---:|
| Trees on screen | 50 s | 19 to 29 s | 11 to 14 s | 7 to 10 s |
| Intro lands | 66 s | 51 to 75 s | after 120 s | 18 to 22 s |
| z11 settles | 13.1 s | 16.3 to 22.7 s | 2.6 s | 3.6 to 3.8 s |
| z12 | 4.8 s | 7.8 to 8.6 s | 2.9 s | 2.9 to 3.1 s |
| z13 | 1.6 s | 2.0 to 2.8 s | 2.4 s | 1.2 to 2.1 s |
| pan at z13 | 0.4 s | 1.5 to 1.7 s | 0.3 s | 0.3 s |
| z14 | 1.0 s | 1.7 to 2.2 s | 3.3 s | 2.8 to 3.4 s |
| z15 | 0.65 s | 2.0 to 2.5 s | 1.1 s | 0.65 to 2.4 s |
| Whole walk | 24.1 s | 36.5 to 40.0 s | 15.2 s | 16.8 to 17.0 s |
| Renderer peak | 2,029 MB | 2,072 to 2,082 MB | 1,772 MB | 1,659 to 1,663 MB |

The "batching fixes" column walked the map two minutes after the load,
once the prewarm had long finished; the last column walks it as soon as
the intro lands, so its first steps share the connection with the
prewarm's last few seconds.

What the worker's `[Perf]` timeline showed on the stage 1 build, in order
of cost:

- The z15 feature table (20 to 28 s of wasm) was built twice: the first
  build started under tile-query revision 0 just before the first
  `setTileQuery` bumped it to 1, so its guard discarded the result.
- Each overview zoom ran two overlapping neighbourhood aggregates, one for
  the 4x4 block and one for the reported visible range, 15 s apiece at z11.
  That is the popping at the far zoom: the tiles land when the second
  aggregate does.
- The 32 m grid at z11 is half a pixel (76 m per pixel there), so the far
  zoom aggregated half a million cells to draw a heatmap.
- The desktop prewarm then built whole-city z14 and z13 batches, 27 s on
  the single connection right after the load. Every tile request queued
  behind them, which is the "less snappy once it is up".
- Republishing an unchanged tile query or tree filter invalidated every
  cache.

A native profile of the same SQL (DuckDB, one thread, Boston projection)
put the z11 overview at 5.8 s on the 32 m grid through the `trees` view and
0.8 s on a 128 m grid; MVT encoding dominates at about 6 µs a feature, and
a z18 points batch costs 211 to 332 ms through the view against 55 ms
reading `trees_fast` directly.

What changed (`src/workers/duckdbPipeline.worker.ts`):

- Overview grids follow the pixel: 128 m at z11, 64 m at z12, 32 m at z13,
  24 m at z14. The circle layer starts at z12.8 and the heatmap weights by
  `grid_m`, so z11 and z12 look the same.
- The feature table is keyed by its content (base query, tree filter,
  zoom), not by the revision counter, so a republish of the same query
  reuses it; and `setTileQuery` and `setPublishedTreeIdFilterSql` return
  early when nothing changed.
- Overview batches cover the fixed 4x4 block only, and a request whose
  range an in-flight batch already covers waits for that batch.
- The default tile query reads `trees_fast` directly instead of joining
  the `trees` view back to it; a chat or URL query still goes through the
  view.
- The whole-city overview batch, the z14 aggregate cache and the prewarm's
  z13 and z14 calls are gone. The prewarm builds the z15 feature table and
  the z16 to z18 blocks around the camera.
- Every batch, feature-table build, prewarm and cache invalidation logs a
  `[Perf]` line with its milliseconds and reason, so the bench's timeline
  is the worker's.

What it costs: a z13 or z14 view that falls outside a built block costs
1.5 to 3 s with tiles trickling in, where the stage 1 desktop served them
instantly after its 27 s stall; a pan within the block is free. Dropping
the feature table saves another 360 MB of peak but makes a z15 view cost
12 s, so it stays.

### The intro

The batching fixes left the desktop intro held at its start pose for over
two minutes. The cause had been there since the intro was written and
grew with the city: Boston went from 404k rows to 1.57M when the predicted
partition went live.

- The intro gates its motion on a prefetch of the z15 and z16 tiles in
  view, and the z15 prefetch built the whole-city z15 feature table first.
- The prewarm started at the same moment, and the worker has one
  connection, so every query queued behind the other.
- Each "four-tile" points batch cost 8 to 15 s. `EXPLAIN ANALYZE` in the
  browser showed why: DuckDB-WASM (1.33) pushes the outer
  `WHERE feature.geom IS NOT NULL AND NOT ST_IsEmpty(feature.geom)` into
  the scan, ahead of the tile-range filter, and runs `ST_AsMVTGeom` on
  every tree in the city to keep 1,585. Native DuckDB 1.5 orders the same
  filter correctly (82 ms), so a native profile never shows it.

What changed:

- The points batch and the feature-table reader carry the geometry guard
  as the aggregate's `FILTER (WHERE ...)`, which cannot be pushed down:
  8.3 s to 32 ms for a four-tile z16 batch, same bytes. The feature table
  drops the guard (a point clipped to its own tile is never empty; 0 of
  1,573,245 were): 11.4 s to 3.6 s, where the filter ran the geometry
  twice. The aggregate modes filter above their GROUP BY, which already
  stops the pushdown.
- The intro's z15 prefetch batches the visible range only and no longer
  builds the feature table.
- The prewarm, which still builds it, starts once the intro has landed
  (or at once after a city switch, which has no intro).

On Boston the intro now starts moving one to two seconds after the
trees appear, lands 10 s later (the animation's length), and the prewarm is
done 7 to 10 s after that. The phone layout's walk settles in 10.5 s.

### The fly-out's own levels

Once the intro moved again its trees vanished on the way out. Tile
fetching is paused while the camera moves, so a tile not already in the
worker's cache is answered empty (with a 1.5 s expiry), and only z16 and
z15 were warmed. On Boston the map was blank from z14.7 through landing
and for 4 s after it, and the city view filled in 6 s after landing.

The intro now predicts the footprint it will show at each level below the
sprites (z15, z14, z13) from its start pose: the canvas corners, scaled
with the zoom and turned with the bearing along the path, padded a quarter
tile. It warms those ranges nearest first, each as one aggregate (an
overview zoom's tile requests batch fixed 4x4 blocks, and Boston's z14
footprint spans six of them: 7.3 s, against 2.1 to 2.6 s for the range).
The camera brakes to a hover above any level not yet warm and speeds up
again once it is; a level still cold after 15 s is entered anyway.

On Boston the predicted ranges match the tiles MapLibre requested exactly,
the fly-out never holds, it lands in 10.6 to 11.0 s after the trees
appear (10.2 s before) and the trees stay on screen the whole way down.
`src/tests/introFlyOut.test.ts` pins both halves without a browser: the
footprint against the tiles requested from that start pose, and the
pacing, which must not show a level before its gate opens.

Worth re-measuring: the 12 s z15 view that kept the feature table (above)
was a points batch, and so paid the same pushdown. With it fixed the
table may no longer earn its 360 MB.

## Stage 2: the phone's window

> **Since 2026-11-09 the window's source is the world's block files, not a
> city's projection** (`docs/SEAMLESS_WORLD.md`). The rules below are
> unchanged: z14 cells, the row budget, the zoom floor, eviction by distance.
> What changed is where a cell's rows come from (a range read of its z12
> block's file, whose rows are in cell order, in place of a range read of
> the city file),
> that the vocabulary is the world's (186 KB, one file) and needs no
> verification against a projection, and that the window is no longer
> bounded by a city: a phone panned over a border loads the next
> inventory's cells. A desktop now runs the same window with a block as its
> cell and a 3M-row budget; "Desktop holds the whole city" below is history.
> None of this has been re-measured on a phone: the peaks in this document
> are the city load's. A view now reads from up to four block files where it
> read from one city file, so it makes more requests for about the same rows.

The premise is that what the map shows is arbitrary (linked-in filters, chat
publishes, colour overrides), so there is one rendering path, DuckDB over
whatever rows are resident, and the question is which rows are resident. On
a phone (the mobile layout below 768 px) the answer is the ground near the
camera, and the map cannot zoom out past a floor, so that ground is bounded.
Desktop holds the whole city, as before.

How it works (`src/workers/cityWindow.ts`, `src/composables/useMapWindow.ts`):

- **Cells.** The load and eviction unit is a z14 web-mercator tile, about
  1.8 km across at Boston's latitude. Every tree belongs to one cell (its
  own z20 tile index, shifted), so loads never overlap.
- **Tile requests pull cells in.** `getTile` loads the cells a tile draws
  from before the tile is queued. Requests are gathered for 40 ms, so a
  view's tiles cost one scan of the file. The scan lands in a staging table
  that is split into one table per cell; `trees_fast` is a view over them.
  A tile below the floor, or farther than `radiusCells` from the camera (one
  MapLibre asks for mid-flight), is answered empty and transient.
- **Nothing partial is cached.** A tile batch reaching past the held cells
  is drawn but not cached, so it is asked for again once they load.
- **Eviction.** Once the held rows pass the budget, the cells farthest from
  the camera are dropped, never one within `radiusCells` of it. DuckDB-wasm
  reuses a dropped table's memory: ten pans across Boston held its heap flat.
- **The vocabularies are whole-city.** The ENUMs are built before any cell
  loads, so a value first met in a later cell is already in them. They come
  from the city's vocabulary file (`{code}_tree_vocab_v2.parquet`), not the
  projection; see "Range reads" below.
- **Reads a window cannot answer** go to `trees_published` (the projection
  file on a phone, `trees_fast` on desktop): the deep-linked tree's
  position and the check-in dialog's species count. The deep link then loads
  the tree's cell (`ensureWindowAt`) before its card is read. Every URL
  filter, chat publish and colour override is row-local, so it is correct on
  whatever is held. The one list that is not row-local is the colours the
  map draws a heatmap layer for: a window lists every override colour and
  every category default, rather than reading them off the held rows, so a
  colour first met in a cell loaded later still draws.
- **The floor.** The tier's floor (z13) holds over dense ground; elsewhere
  it follows the ground (`windowFloorAt` in `cityWindow.ts`, since
  2026-11-28): out to z11 wherever the world blocks under the tiles a view
  there could ask for (screen plus a quarter-screen margin, a block partly
  under counted whole) hold no more rows than the budget. The map's
  `minZoom` and the worker's tile gate and keep-radius ask the same function
  of the same block counts; a camera panned onto denser ground eases in to
  its floor. From the 2026-11-28 manifest, 173 of 194 cities fit z12
  everywhere and 159 fit z11; Boston's metro (up to 384k rows in one block
  after the gap fill), Bogota, Madrid and the densest parts of San Francisco
  and New York keep z13. Rotation off (a rotated screen's corners reach a
  fifth further out), lifted for the city-switch flight with tile fetching
  paused. The first pinch against it shows a one-line hint.
- **Tiers.** `normal`: floor z13, 450k rows (300k until 2026-11-28, set when
  each load scanned the unsorted city file; not yet re-measured on the
  blocks). `low`: floor z14, 150k rows,
  for a phone reporting `navigator.deviceMemory` of 4 or less, or one whose
  last city load never settled (a flag set before the load and cleared 8 s
  after the first view is up; Safari's memory reload leaves it set). The low
  tier shows a banner with "Try full detail"; a second reload under full
  detail goes back to low rather than looping.

Measured 2026-10-28, Boston on a phone (iPhone 13 profile), production data
(the published projection, not yet sorted), centred on Blue Hills, then a
z13/z14 walk and ten pans east at z13:

| | Whole city | Windowed |
|---|---:|---:|
| Trees on screen | 9.7 to 11.7 s | 8.4 s |
| DuckDB heap | 691 MB | 382 MB at load, 509 MB from the first walk on |
| Renderer peak | 1,288 to 1,310 MB | 1,024 to 1,033 MB |
| Renderer settled | 1,120 to 1,160 MB | 826 to 890 MB |
| Rows held | 1.57M | 104k at load, under 300k after |

Each window load still reads the whole unsorted file in 122k-row groups
(about 0.5 s a load on localhost) and the heap keeps that transient: the
heap grew 127 MB for a 167k-row load. The 300k budget is set for that. The
fix is the file, not the loader: written in Hilbert order with 10k-row
groups (`docs/TRILOGY_ORDER_BY_SPEC.md`, pytrilogy #778) a 4.5 km window
reads 5 MB of 68, and the budget can move back toward the 500k the subset
sweep allows. Re-measure with `MAP_BENCH_PANS` when it lands.

### Range reads, the sorted file and the vocabulary

Until 2026-10-29 the worker downloaded every parquet whole. It opened
DuckDB-wasm without `db.open()`, and since duckdb-wasm 1.31 an unset
`forceFullHTTPReads` means true: one GET for the full file, whatever the
query reads. (Studio's dashboards had the same bug, fixed in
trilogy-studio-core #277, components 0.1.31.) So the Hilbert-sorted
projection pruned nothing, and every earlier byte count here is a whole
file.

Range reads alone made things worse. With 10,240-row groups each string
column chunk is a few KB, and DuckDB-wasm reads in blocks that grow from
256 KB to 16 MB, so the vocabulary pass (one `SELECT DISTINCT` per ENUM
column) read 71 of Boston's 71 MB in about 400 requests. The vocabularies
now come from `{code}_tree_vocab_v2.parquet` (171 KB for Boston, the
projection's string tuples with their tree counts, built by the same job),
which the worker trusts only when its counts sum to the projection's row
count.

Boston on a phone (iPhone 13 profile), the sorted projection served by
`scripts/bench-serve.mjs` with the data files on a 10 Mbit/s, 70 ms link,
Blue Hills, walk plus ten pans; two runs each:

| | Whole-file download (before) | Range reads + vocabulary file |
|---|---:|---:|
| City load (`init:done`) | 75.8 to 83.4 s | 8.0 to 8.9 s |
| Trees on screen | 81.7 to 92.2 s | 29.2 to 33.3 s |
| Bytes from the projection | 71.3 MB, 1 request | 40.0 to 45.6 MB, 86 to 101 |
| Renderer at load (step peak) | 823 to 826 MB | 727 to 738 MB |
| Renderer peak, whole walk | 844 to 846 MB | 804 to 873 MB |
| A pan into unloaded ground | 0.2 to 4 s (file is local) | 12 to 19 s for 60k to 95k rows |

The first view is three times sooner. The cost is a pan: the old path paid
for every pan up front, and now each new stretch of ground is a fetch.
Those fetches are larger than they need to be: a 61k-row window (about six
row groups, ~2.6 MB) was one 16.8 MB read, the readahead having grown on
the reused file handle. `enable_external_file_cache = false` and
`disable_parquet_prefetching` change nothing; the growth is in
DuckDB-wasm's web filesystem. That is the next lever for pans, and
`TIERS.normal.budgetRows` stays at 300k until it is measured. On an
unthrottled localhost the old path looks better (one local GET is free),
which is why this table is throttled.

### The chat reads the whole city

The map chat's `run_query` and `publish_results` compile against `tree_info`
(`chatModelImports.ts`), so they read the city's published file, not the
window: a question about the whole city is answered for the whole city. The
window bounds only what the map then draws of a publish. But the reads run
on the map worker's DuckDB, so their peaks land on the heap the window
protects.

Measured 2026-10-28, Boston on a phone, each step from a fresh tab
(`MAP_BENCH_CHAT`, below), renderer private memory with the map at about
820 MB:

| Chat step | Peak, before | Peak, after | Settled, before | Settled, after |
|---|---:|---:|---:|---:|
| `run_query`, top 10 species | 1,175 MB | 1,010 MB | 857 MB | 870 MB |
| `run_query`, every row (1.42M) | 2,433 MB | 1,043 to 1,269 MB | 2,050 MB | 937 to 949 MB |
| `publish_results`, every tree | 1,234 MB | 1,160 to 1,178 MB | 1,047 MB | 1,020 to 1,060 MB |
| `publish_results`, every tree coloured | 2,252 MB | 1,305 MB | about 1,950 MB | 1,146 MB |

The two gigabyte steps were the main thread copying whole results it then
discarded: `run_query` fetched every row to keep 100, and `publish_results`
ran the colour query to the main thread only to see whether it failed. Now
`run_query` streams on its own connection, keeping 100 rows and counting the
rest, and `publish_results` counts the ids and evaluates every colour in one
pass that returns two numbers. The published ids and colours are held as
64-bit hashes of the tree id (`treeKeySql`), 11 MB for Boston rather than the
strings. None of this changes what the agent or the map gets, so it applies
to desktop too; only the heatmap colour list above is phone-only.

What remains is the scan itself. The per-realm breakdown puts it in DuckDB's
heap, which grows from 382 MB at the city load to 605 MB after a streamed
read of every row and 701 MB after a publish of every tree, and keeps that
high-water mark. The hashed ids are 11 MB of it; turning off DuckDB's
external file cache changed nothing. The chat reads `{code}_tree_info_v2`
(90 MB for Boston, in DuckDB's default 122k-row groups), and the likely
lever is that file's row-group size, as for the projection; not yet
measured. A question that reads a few columns of a small subset costs far
less than these whole-city steps.

The summary and species screens' chat and dashboards run on a second
DuckDB-WASM instance (`useSummaryDashboardExecution.ts`), with its own heap
in the same tab. Those views are not windowed; the plan for phones is
targeted aggregates for the default dashboard loads, which Trilogy resolves
to for non-interactive cuts, with interactivity off (and a banner) on
mobile.

The bucketed-output proposal (`docs/TRILOGY_BUCKETED_OUTPUT_SPEC.md`,
one file per cell and a manifest) is not needed for this: one sorted file
prunes as well from its footer.

## Near Me: the wait before the first tree

Measured 2026-11-16 with `pnpm bench:nearby`: iPhone 13 Mini emulation,
Boston's South End, every request (the workers' included) shaped to 9 Mbps
and 85 ms, desktop CPU. The link is the constraint in these runs, so a phone
adds compile and query time on top; unshaped, on localhost, the same load
went from 5.7 to 8.9 s down to 1.9 s.

| From | Before (#206) | After |
|---|---:|---:|
| Opened straight into Near Me, to trees | 20.8, 21.6 s | 12.9, 13.3 s |
| The tap, after 3 s on the entry screen | 21.4, 24.2 s | 9.1, 9.2 s |
| The tap, after 8 s on the entry screen | 20.2 s | 5.1, 5.5 s |

Where the 24 seconds went, from the waterfall:

| | Before | Now |
|---|---|---|
| DuckDB's wasm, 34 MB (9 MB gzipped) | 8.5 s, from the tap | from the entry screen; what is left of it at the tap |
| Parquet extension, 3 MB | 0.9 s, after the engine | beside the engine |
| Spatial extension, 23 MB (6 MB on the wire) | 5.8 s, after that | gone |
| The bookmark's projection footer and landmarks | 2.1 s, 13 requests in a row | not before the trees; landmarks one request beside the engine |
| The block under the view | 4.1 MB whole | 1.6 MB, three requests side by side |
| Colour scheme, layers, cells, tiles, draw | 4.5 s, one after another | the cells load beside the set-up |

What changed:

- **The spatial extension is gone.** It encoded tiles and did nothing else.
  The tile queries return one row per tree or overview cell and
  `pointTiles.ts` writes the protobuf: points with an id, a diameter and a
  count, a source layer per colour. The z15 feature table went with it: it
  existed to hold `ST_AsMVTGeom`'s output, and without that it is a copy of
  the rows. `pnpm test:wasm` no longer needs the network.
- **The engine's files download from the entry screen** (`prefetchEngine`,
  `MapExperience.vue`). Both of the entry's buttons lead to the map, so the
  wasm, the engine's worker script and the parquet extension are asked for
  400 ms after the entry appears. Nothing is compiled and no data is read
  there, which is what slowed the Species tab when #206 tried starting the
  engine on the entry screen. A viewer who asked their browser to save data
  is left alone. The wasm is kept as a blob and the engine instantiates from
  it, since a second request for a response still arriving is a second
  download in some browsers. That path gives up compiling while downloading,
  so it is taken only when a prefetch was started; a page opened straight
  into Near Me fetches as before, with the extension beside the engine
  instead of after it.
- **The first tree does not wait for the bookmark's projection.**
  `trees_published` is bound by the first read that names it (a deep-linked
  tree, the check-in's species count). Binding it read the projection's
  footer: eight requests and 0.6 MB for Boston. The landmarks file is fetched
  whole when the fix names the city, not read by the engine in five requests.
- **A large block is read in part** (`sparseBlocks.ts`, `parquetFooter.ts`,
  and "How the map reads it" in `docs/SEAMLESS_WORLD.md`): its footer, then
  the row groups under the view's cells.
- **The view's cells load as soon as the engine is up**, from the fix, not
  when the first tile asks, which is after the bookmark, the colour scheme
  and the layers.

What is left, in the order it would pay:

1. **The engine itself.** 9 MB on the wire, and nothing before it can draw a
   tree. With the prefetch the wait is whatever of it the viewer did not
   spend on the entry screen; a first visit that taps at once still waits
   about eight seconds for it on this link. The bytes are DuckDB's.
2. **Smaller row groups in the blocks.** Done for the next build of the
   blocks: `ROW_GROUP_SIZE` in `data/world/publish_blocks.py` is 4,096. The
   block measured above was written at 10,240, where the two cells of this
   view (16,136 trees) reach five groups, 51,200 rows and 1.56 MB. The same
   block rewritten, the same view:

   | Row group | Groups read | Rows | Bytes | Footer | File |
   |---:|---:|---:|---:|---:|---:|
   | 10,240 | 5 of 13 | 51,200 | 1.56 MB | 21 KB | 4.15 MB |
   | 4,096 | 8 of 32 | 32,768 | 0.96 MB | 50 KB | 4.16 MB |
   | 2,048 | 12 of 64 | 24,576 | 0.74 MB | 99 KB | 4.32 MB |

   2,048 is the smallest DuckDB writes. It was passed over for 4,096: it
   grows the file a desktop fetches whole, and its footer no longer fits the
   64 KB the worker reads for it in one request (`TAIL_BYTES`). At 4,096 the
   footer fits for a block of up to about 165,000 trees; fourteen blocks are
   larger (eight in Boston's metro, the rest Bogotá's and one of San
   Francisco's) and take a second request for it. One block and one view;
   the wait itself has not been measured again.
3. **The colour scheme's table** (`setSpeciesShadeSql`): nine statements,
   about 0.3 s on a desktop and more on a phone, between the engine and the
   first tile. The 3,200-row `INSERT` of snapped shades is a third of it.
4. **A real phone.** None of this was measured on one: the bench shapes the
   link, not the CPU of the workers.

## Measuring

`pnpm bench:nearby` (`scripts/bench-nearby.mjs`) is the measure for the wait
before the first tree: it taps Near Me (after `MAP_BENCH_ENTRY_MS` on the
entry screen, or opens straight into it), and prints every request in order
with its range and size, the worker's `[Perf]` lines among them, and the
time until tree features are on screen. `MAP_BENCH_NET=4g` shapes every
request in the route handler, the only place that sees a worker's worker;
that turns the browser's cache off, so the handler stands in for it where
the app relies on it (the build's assets and DuckDB's extensions are charged
once). Shaped runs inflate CPU-bound steps about threefold, since Playwright
carries every body; compare those between builds, not against a clock.

```powershell
cd src
pnpm build
pnpm preview --port 6180            # second terminal
$env:MAP_BENCH_URL = 'http://localhost:6180/'; $env:MAP_BENCH_CITY = 'USNYC'
$env:MAP_BENCH_LAT = '40.7128'; $env:MAP_BENCH_LNG = '-74.0060'
pnpm bench:memory                   # MAP_BENCH_LAYOUT=desktop for the other layout
```

`scripts/bench-map-memory.mjs` prints the renderer's private memory at each
step (settled, the step's peak, and one figure per second of the step, from
a 250 ms sample; `MAP_BENCH_SAMPLE_MS` to change it), the worker's `[Perf]`
lines during the step, and the bytes each remote file cost, counted from the
worker's own requests. It reads process memory from the OS on Windows and
Linux. `MAP_BENCH_PANS=n` adds n pans a screen east at the walk's first
zoom, which is what makes a phone's window load and drop cells.
`MAP_BENCH_CHAT` runs the map chat's tools after the load through the page's
`__treeChatTool` handle, the path an agent's tool call takes (the live
resolver compiles, the map worker runs), with no model: `1` for every step,
or a comma list of `aggregate`, `rows`, `publish`, `colour`. Measure one step
per run; they stack.
`MAP_BENCH_ISOLATE=1` adds the per-realm breakdown after each step
(DuckDB's worker, the page, MapLibre's workers); the breakdown allocates
too, so a step's peak starts after it. Compare peaks, not final figures, run
one scenario at a time (a second browser on the machine skews both), and
run each scenario twice: identical runs agree within about 30 MB.

Anything the bench passes to `page.evaluate` must return a plain value.
Returning a MapLibre object has Playwright serialize its whole graph, which
was the 600 to 850 MB "zoom spike" in every walk measured before 2026-10-27.

`pnpm bench:tiles` (`scripts/bench-tile-latency.mjs`) takes the same
`MAP_BENCH_*` variables, defaults to the desktop layout, and prints one row
per step of its walk (`MAP_BENCH_STEPS` to change it, e.g.
`z11,pan,z13,pan,z15`) followed by the page's `[Perf]` lines with seconds
since navigation. Run it before and after any change to the tile queries,
the batching or the prewarm, on the same data, with a baseline build served
from a second preview port. Settle times move by about half a second between
identical runs; the trickle span and the `[Perf]` batch milliseconds are
the steadier signal.

`pnpm bench:dashboard` (`scripts/bench-dashboard.mjs`) opens the summary
dashboard (`#/summary?city=$DASH_BENCH_CITY`) on the phone layout and reports
the bytes per data file, the resolver round trips, the renderer's settled and
peak memory, and when the data requests stopped (`DASH_BENCH_QUIET_MS` of no
traffic, default 5 s). `DASH_BENCH_CLEAR=1` then presses "Clear all" and
measures the no-city view as a second step; the app has no URL for it. Compare
two local builds served the same way, and run each one at least twice: in
Boston's first measurements the settle time moved between 32 and 61 s and the
tree file's bytes between 79 and 104 MiB across identical runs. The no-city
view reads 400-560 MiB of `full_tree_info` and its renderer can peak above
3 GB, so it needs a machine with the memory free.

To measure against a file that is not published yet, build with
`VITE_TREES_BASE_URL=http://localhost:6180/local-trees` and put the files
the worker will ask for under `src/public/local-trees/` (gitignored): the
city parquet, `tree_enrichment_v2.parquet`, the city's predictions slice
and the candidate file. Removing the candidate from `dist/local-trees/`
between runs gives the fallback path on the same build.

`pnpm preview` is not the bucket for byte counts: its static server answers
`Range: bytes=0-0`, the probe DuckDB-wasm opens a file with, with the whole
file, where GCS sends one byte. Serve `dist/` with a server that implements
ranges, such as `node scripts/bench-serve.mjs dist 6180` (with `THROTTLE_MBPS`
and `RTT_MS` to give the data files a phone's link), before comparing
bytes. `MAP_BENCH_RANGES=<substring>` prints every request
for matching URLs with its `Range` header, size and time.

The worker logs `[Perf] duckdb-worker:city-load` with per-statement
milliseconds and DuckDB's own memory tags after every city load, so a
regression in the load shape shows in the console before it shows on a
phone.
