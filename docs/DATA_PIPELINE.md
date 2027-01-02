# The data pipeline

What builds the parquets the map reads, and the rules that keep it correct.
The city-addition runbook is `EXTENDING.md`.

## Where things live under `data/`

```
data/
  trilogy.toml            every [[cloud.job]], with the reason for each cadence
  raw/
    *.preql               the core model: core, tree_common, tree_dedup, the
                          rollup and landmark publishers, enrichment, predictions
    *.py                  the scripts those models' datasources run: the
                          community and satellite ingests, the parquet probes
    *.csv                 the committed coefficients tree_predictions.preql reads
    {code}/               one directory per city: its ingest, its probes, its
                          tree and landmark models
    shared/               the shared ingest library: ingest, osm, ecoregions,
                          platforms/ (arcgis, ckan, socrata, wfs) and species/
                          (one common-name table per language)
    enrichment/           the LLM enrichment package, plus admin/ (the localhost
                          correction form) and backfill.py
    tools/                workstation-only scripts: the scaffolder, the audit,
                          the calibrators, the two model fits (see its README)
    tests/                `pytest tests -q` from data/raw; offline, seconds
  osm_staging/            one thin model per city over the shared osm_rows.py, or
                          one per country staged whole (osm_country_rows.py)
  overture_staging/       one thin model per opted-in city over the shared
                          overture_snap_rows.py: the position lookup
  landmark_staging/       the curated-CSV landmark publishers
  register_staging/       one thin model per national register over the shared
                          portals.py (LANDMARKS.md, "Shared registers")
```

`shared/` ships whole in the workspace bundle. The CLI drops `tests/`;
`tools/` and `enrichment/admin/` are excluded by `[cloud] exclude` in
`trilogy.toml`, so a workstation script added to `tools/` needs no new
exclude entry and one added beside the models does.

## Jobs

Every job is a `[[cloud.job]]` in `data/trilogy.toml`, deployed by
`.github/workflows/cloud-sync.yml` on merge to main.

```
per city, three independent schedules
  osm-{code}         weekly, staggered      osm_staging/{code}_osm_staging.preql
                     (not in a country
                     staged whole)
  overture-{code}    weekly poll, monthly   overture_staging/{code}_overture_staging.preql
                     rebuild (opted-in
                     cities only)
  source-{code}      daily or twice weekly  raw/{code}/{slug}_tree_info.preql
                                            -> {code}_tree_source_v{n}.parquet
  city-{code}        daily                  raw/{code}/{slug}_tree_city.preql, its world tiles
                                            -> {code}_tree_info_v{n}.parquet (the contract)
  derived-{code}     the city job's cron     raw/{code}/{slug}_tree_derived.preql, after city-{code}
                                            -> {code}_tree_predictions_v{n}.parquet
                                               {code}_tree_browser_v{n}.parquet
                                               {code}_tree_vocab_v{n}.parquet
                                               {code}_tree_review_v{n}.parquet
  landmarks-{code}   no cron, by hand       landmark_staging/{code}_landmarks_staging.preql
  refresh-landmarks-{code}  weekly, Sun before 15:00, a minute each for a
                     live portal; Dutch and Luxembourg cities that read a
                     staged register share 06:00
                                            raw/{code}/{slug}_landmarks.preql

per country staged whole (OSM_COUNTRY_EXTRACTS: NL, LU)
  osm-{country}      weekly, SAT 02:00      osm_staging/{country}_osm_staging.preql

per national register
  register-{name}    weekly, SAT 20:00-22:30
                                            register_staging/{name}_register.preql

per world tile, daily (docs/WORLD_TILES.md)
  tile-{x}-{y}       raw/tiles/z11_{x}_{y}.preql: the source files around it,
                     its staged predictions, the canopy tables over it
                                            -> tiles/z11_{x}_{y}_v{n}.parquet

the core, daily, reading only published parquets
  publish-full          raw/full_tree_publish.preql     -> full_tree_info_v{n}.parquet
  refresh-ecoregions    raw/ecoregion_info.preql
  refresh-enrichment    raw/tree_enrichment.preql       -> tree_enrichment_v{n}.parquet
  refresh-allometry-fits, refresh-height-fits (at most weekly)
                                                        -> {age,height}_{genus,class}_fits_v{n}.parquet
  refresh-foliage-defaults  raw/foliage_defaults.preql (at most weekly)
                                                        -> foliage_defaults_v{n}.parquet
  publish-world-blocks  world_tree_blocks.preql         -> world/v1/manifest.json
                                                        world/v1/blocks/{key}-{hash}.parquet
                                                        world/v1/vocab-{hash}.parquet
  refresh-ecoregions-browser  raw/ecoregion_browser.preql -> ecoregion_browser_v{n}.parquet
  validate-core         raw/core_validate.preql
  publish-website       website_homepage.preql          -> arborary/website/v1/homepage.json
  publish-website-atlas website_atlas.preql             -> arborary/website/v1/atlas/index.json
                                                        arborary/website/v1/atlas/images/{sha256}.webp
  publish-landmarks     raw/full_landmark_publish.preql (weekly, Sun 05:00)

reference data, weekly, outside the core
  refresh-wcvp          raw/wcvp_info.preql (Mon 05:30) -> wcvp_names_v{n}.parquet
                                                        wcvp_distribution_v{n}.parquet
```

Rules:

- **A refresh job builds what its entrypoint declares, nothing it imports.**
  pytrilogy >= 0.3.368 probes imported datasources (they are the expected side
  of what it builds) and never builds them, so a refresh entrypoint must be the
  file that declares its output. An umbrella that only imports builds nothing
  and exits "up to date", which skips everything downstream;
  `test_cloud_jobs.py::test_every_refresh_entrypoint_declares_what_it_builds`
  refuses one. Check with `trilogy refresh --dry-run <entrypoint>`: a city job
  must show one asset.
- **The core never reaches a portal.** `full_tree_publish.preql` reads the
  city parquets with one `file [...]` multi-file scan; the enrichment and
  fit jobs reach published tables through root `_source.preql` views named
  the same as the managed datasources that write them. That shared name is
  the edge trilogy-cloud orders a tick by. `test_cloud_jobs.py` pins that
  the core imports no city model, and `test_tree_predictions.py` pins that
  no `_source.preql` or derived model enters the frontend bundle.
- **A city's predictions and map projection are its own job.**
  `derived-{code}` reads the city's published parquet, the enrichment table
  and the fit tables, never the rollup, so it holds one city and rebuilds
  only when one of those moves (its watermark, `shared/city_derived.py`). The
  enrichment table is rewritten most days for a few species, so it counts at
  once only for a species the city grows, and otherwise from the next Monday.
  It reads the city's parquet through a root
  named like the city job's output, so it runs after its city job in the
  same tick. `tools/sync_city_derived.py` writes every city's model and
  job, and every model calls the one probe, `raw/derived_probe.py('{CODE}')`; `test_city_derived.py` fails while it would write anything.
- **Enrichment is ordered by a declared edge.** The job refreshes
  `raw/tree_enrichment.preql`, which the browser also bundles and which must
  stay species-only: a second tree source in the browser's scope changes join
  types and chart answers (`docs/TESTING.md`). Its script reads the rollup by
  URL, so nothing in the model orders it after `publish-full`; the
  `[dependencies]` table in `trilogy.toml` does.
- **`validate-core` runs `validate datasource` over the rollup and the
  enrichment table after both land** and fails the tick on a repeated key. A
  repeated `osm-` id is usually a tree two neighbours list, one from an
  extract older than the other's boundary: re-extract that one.
- **`publish-website` publishes the arborary.world homepage feed** after the
  rollup, enrichment and ecoregions, on `when = "always"` edges so a city
  that moved still reaches the homepage on a day the rollup did not. See
  "The homepage feed" below.
- **Cadence is measured.** `tools/portal_cadence.py --record` samples every
  freshness probe into `portal_cadence.json` and derives each portal's real
  interval; its verdict column compares against the live cron. Do not retune
  a cron from one observation. Twice weekly is the floor for any city.
- **A missing job is silent.** `test_cloud_jobs.py` is the only thing that
  notices. Run the data tests after touching the job table.

### A city's file is read back from its world tiles

A city's own model (`{slug}_tree_info.preql`, hand-written) merges its
sources into `{code}_tree_source_v2.parquet` and nothing more: no prediction,
and no height but its inventory's own. The world tiles (`docs/WORLD_TILES.md`) add those, and
`{slug}_tree_city.preql`, which `tools/sync_tiles.py` writes, reads the city's
tiles `where city = '{code}'` into the contract file `{code}_tree_info_v2`.
A city is never merged whole any more, so its size is bounded by nothing but
the tile's (Prince George's 9.9 million trees took three latitude bands; the
largest tile is 2.9 million). `sync_tiles.py` runs from `sync_cities.py`;
`tests/test_world_tiles.py` fails while any tile, city file or job is stale.

## The species feed (`website/publish_species.py`)

Current per-city heat/water observations publish to stable `duckdb/context/`
paths through independent source-refresh jobs. Schemas, Trilogy source models
and seed commands are in [Context data](CONTEXT_DATA.md). They do not publish
tree snapshots or join environmental observations into the daily tree pipeline.

`publish-website-species` runs on the core's daily schedule, after the rollup,
enrichment and ecoregion producers, with `when = "always"` so independently
updated cities still reach the site. It reads generation-pinned city parquets,
never portals or the cross-city rollup. `website/species_catalogue.py` owns the
top 2,000 entries, city/diameter/age statistics, traits, overview and trunk
photos, and genus rankings over the complete named inventory.

The public pointer is
`https://storage.googleapis.com/trilogy_public_models/arborary/website/v1/species/index.json`.
It includes the compact index, schema version 1, generation timestamp and a
SHA-256 release revision. Under `species/releases/<revision>/`, `catalogue.json`
contains the full dataset (its exact bytes hash to the revision), and
`<slug>.json` wraps each individual record with the same timestamp/revision.
The website downloads only an index and the viewed record; site builds download
the catalogue for static fallback pages, without recalculating species data.

The publisher uploads immutable files with create-only generation preconditions,
then compare-and-swaps the index generation. A failure leaves the old release
live. Previously published cities cannot silently disappear or empty, and a
candidate losing over a quarter of the named inventory fails. Old releases are
retained for cached indexes and open tabs. `website/species_slugs.json` seeds
existing website URLs; the live index carries the accumulated slug registry,
including retired names, so a new taxon cannot take over an old URL.

Local validation (no uploads):
`uv run website/publish_species.py --dry-run --output species.json` from `data/`.
Merge this job, let Cloud Sync register it, and run/wait for its first successful
publication to activate the website's live species consumer. The matching site
change preserves its static fallback until the feed exists. No website deploy
is required for subsequent species updates or new shared-detail links.

## The atlas feed (`website/publish_atlas.py`)

`publish-website-atlas` publishes what the site needs from every tree: the
country tree-dot maps, each city's counts by source and median position, its
size, crown, planting and native-range breakdowns, each country's leading
species and each species' largest trunks. The index also contains an
`inventory` entry for each populated city with the file size, last modification
time, schema, freshness timestamp and counts by source. The website can add
its license and attribution metadata without opening those Parquets.

It runs after the homepage and species feeds, on `when = "always"` edges, and
takes its cities from the first and its species from the second. Each city is
read once. The publisher checks the input generations, roster, code and the
species index fields used in the atlas before scanning. The `species_key`
covers names, ranks, genus flags, slugs and common names. Republishing a
catalogue with only a new timestamp or revision leaves the key unchanged.
The original species revision stays in the index for provenance.

The index is
`https://storage.googleapis.com/trilogy_public_models/arborary/website/v1/atlas/index.json`.
Images are named by their SHA-256 and uploaded before it. An image no index
has named for three days is deleted.

`website/country_frames.json` fixes the projection of each country with
published boundaries and lists its bordered cities. The index carries the
projection, and the site draws its borders with it, so dots and borders agree.
When a boundary release changes the site's drawings, regenerate the file with
the site's `scripts/write_country_frames.mjs`. `test_publish_atlas.py` holds
the Python projections to D3's.

Local check of a few countries (no uploads), from `data/`:
`uv run website/publish_atlas.py --dry-run --country Luxembourg --output-dir atlas`.

## The contributor feed

`publish-website-contributors` runs daily at 06:15 UTC. It reads the private
`checkins` and published `treeModifications` in Firestore. An account that
has chosen a public name gets its own row: the name, distinct trees checked
in at, distinct trees updated, and the size of their union. Every other
account only adds to one `anonymous` object, the number of such accounts and
the same three counts as distinct trees across the group. A per-account
anonymous row would not be anonymous: counts are unique near the top, move by
one alongside each tree's public check-in count, and keep yesterday's numbers
when a name is withdrawn. Only the owner can save or remove a name in
`contributorPreferences/{uid}`, and the publisher uses it only with explicit
consent (`shareName == true`). The website fetches the current
`arborary/website/v1/contributors.json` directly so an opt-out takes effect
at the next successful publication without a website rebuild.

For rollout, apply the Firestore rules in `terraform/bootstrap` and configure
the Trilogy Cloud secret `CONTRIBUTOR_FIRESTORE_READER_JSON` with a dedicated
service account's JSON credentials with Firestore read access (Datastore Viewer
on `sf-tree-reporting-prod`). The website upload uses the existing GCS HMAC
secrets. The normal main-branch cloud sync registers the job. A failed read
or concurrent publish leaves the previous complete report in place.

## The homepage feed (`website/publish_homepage.py`)

arborary.world's homepage bundles a snapshot of its statistics and swaps in
`https://storage.googleapis.com/trilogy_public_models/arborary/website/v1/homepage.json`
after validating it, so city coverage, totals, species leaders, ecoregions,
download links and the globe's field notes move without a website deploy. The
contract (schema version 1) is the website's `docs/.vitepress/theme/homepage-feed.ts`
and `scripts/build_homepage.py`; the publisher ports its rules.

- Each city row includes `trees` and its unverified aerial subset `predicted`.
  The publisher counts both in one scan, including unnamed trees. The website
  subtracts `predicted` from `trees` for the inventory and reviewed count.
- **It counts the city parquets, never the rollup**, which lags any city that
  republished since the core last ran. Every input is read at the generation
  a bucket listing returned at the start of the run, so a city republishing
  mid-run fails the run instead of mixing two publications into one total.
- **All or nothing.** The candidate is validated whole and uploaded once with
  `x-goog-if-generation-match` on the generation the run read. A missing or
  empty city that the live feed counts, a network or auth error, or any
  validation failure fails the job and leaves the last good object serving.
  A city never published before goes out as pending: zero trees, no link, no
  globe stop. An unchanged candidate is not uploaded, so `generated_at` stays
  the time the data last changed.
- **The upload is a V4-signed XML API request over the org's HMAC key**, the
  pair DuckDB writes the parquets with; those keys are not ADC. Generations
  come from a listing because the public edge cache answers GETs and HEADs
  of a public object, signed or not, with a generation up to five minutes old.
- **Cities come from `data/website/city_config.json`**, a mirror of
  `src/src/cityConfig.json` (the cloud bundle holds only `data/`). The
  country is the code's ISO prefix. `tools/new_city.py` writes both files and
  `test_city_wiring.py` fails while they differ or a prefix has no country.
- **The entrypoint sits at the root of `data/`.** pytrilogy resolves a `call`
  target against the entry file's directory and then runs it from there too,
  so from `raw/` a relative entrypoint doubles the path.
  `test_cloud_jobs.py::test_call_entrypoints_sit_at_the_data_root` pins it.

Locally, from `data/`: `uv run website/publish_homepage.py --dry-run --output homepage.json`
builds and validates without uploading (it uploads only with
`GOOGLE_HMAC_KEY`/`GOOGLE_HMAC_SECRET` set and no `--dry-run`).

## Partitions and the `data_source` column

Every tree row carries `data_source`. The value list is `DATA_SOURCES` in
`shared/ingest.py`; display labels are in `src/src/data/dataSources.ts`;
`tests/test_data_sources.py` keeps the picklist, the preql enums and the
`complete where` clauses in agreement.

- The concept is a **per-city enum key** (`ussfo_source`, ...) declared in
  each city model and aliased to the physical `data_source` column, so every
  published parquet stores it as `data_source` and the app's model
  (`tree_info.preql`) binds that column directly. Never merge a source key
  into `data_source` in a city model.
- Each raw source claims `complete where city = 'X' and {code}_source = 'Y'`.
  A source claiming the whole city alone leaves no room for the others and
  they emit zero rows with no error.
- `complete where` asserts; `where` filters. Shared ingests that return every
  city (community, satellite) carry `where city = 'X'` after the file clause;
  Trilogy passes it to the script as `--filter`.
- A column any source can leave empty is marked `?` in every datasource that
  maps it, or the generated `=` join drops the null rows silently.
- `tree_id` is the grain. `enforce_tree_schema` refuses a repeated or null
  id. Drop unidentified rows in the ingest with a logged count; never
  synthesise an id from position.

### Sources

- **Municipal**: the city's portal, through `shared/platforms/`.
- **Community** (`COMMUNITY_{CODE}`): the reviewer publishes approved
  submissions to a public GCS export (`community/published_trees.ndjson`) and
  a manifest; `community_tree_info.py` and `community_update_time.py` read
  them. Freshness is one column per city, so an approval rebuilds that city
  alone. Photos are re-encoded and EXIF-stripped at the publish gate; private
  submission uploads are never made public. A missing export is zero rows,
  never an error.
- **OSM** (`OSM_{CODE}`, `OSM_DATA_SOURCES`): `shared/osm.py` extracts
  `natural=tree` nodes bounded by `CITY_TERRITORY`, publishes
  `staging/{code}_osm_staging.parquet`, and the city refresh reads only that
  object. The staging probe emits the object's publication time, so
  publishing a new extract is what makes the city stale. Extract jobs are
  thirty minutes apart and never concurrent: Overpass allows two slots per
  IP and answers over-budget with a 200 carrying an error remark.
  `circumference` without a unit above 10 is read as centimetres. A
  city-unique column goes in `OSM_EXTRA_NULL_COLUMNS` and the city's own
  staging model.
  **A country with many cities is one extract** (`OSM_COUNTRY_EXTRACTS`): one
  job reads Geofabrik's file of the country, gives each tree to the city whose
  territory holds it, and publishes `staging/{country}_osm_staging.parquet`,
  which each city reads `where city = '{CODE}'`. All its cities go stale
  together when it publishes. To move a country there: add it to the table,
  write its model and job, stage its first object (`osm_extract.py {COUNTRY}`),
  delete its cities' `[jobs.osm]` and staging models, run `sync_cities.py`.
- **Satellite** (`SATELLITE_{CODE}`, `SATELLITE_DATA_SOURCES`, opt-in by
  `satellite = true` in the city's manifest, as `PREDICTED_{CODE}` is by
  `predicted = true`; EXTENDING.md "Imagery partitions"): reviewed
  aerial-imagery detections published by the reviewer's `/satellite` page to
  `satellite/published_trees.ndjson`, read by `raw/satellite_tree_info.py`
  with one freshness column per city. The model's DBH estimate is never
  published as a measurement. A rejection is stored and never published.
- **Notable** (`NOTABLE_{CODE}`, `NOTABLE_DATA_SOURCES`): a register of a
  city's remarkable trees published apart from its inventory, Milan's
  *alberi monumentali* (`itmil/milan_monumental_trees.py`) and Tree Boston's
  Big Old Trees (`usbos/treeboston_big_old_trees.py`). It is the only source
  that fills `tree_name` (with `proper_names=True`) and `significance`. A
  register's coordinates are a map pin: of Milan's 13, three sit within 2 m
  of a *different* tree. So the ingest links each row to one inventory row,
  by genus, distance (30 m) and trunk size (within 30%), through
  `shared/notable.py`, reading the inventory through the municipal ingest's
  own `load_published()` so the id exists in the build. It emits that id as
  `linked_tree_id`. The partition re-binds `significance`,
  `significance_source` and `linked_tree_id`; the `tree_partition` template
  binds them to a literal null for every other partition, so no staged OSM
  file has to carry them. No `@source_kept` guard: a linked row is absorbed by
  design.

### Territory versus bounds

`CITY_BOUNDS` is the generous box a municipal row must fall in.
`CITY_TERRITORY` is the explicit, non-overlapping set of rectangles that
decides which city an unattributed tree (OSM node, community submission)
belongs to. `test_city_territory.py` checks every pair; a city that gains a
neighbour has to carve both. Municipal ingests keep using the box.

A town that interlocks with its neighbours is a polygon instead, and so is
every US city (the rule is in EXTENDING.md): its real
boundary is `boundaries/{code}.json`, its `CITY_TERRITORY` entry is that
polygon's envelope, and membership is the polygon (`shared/boundary.py`).
It is carved out of whichever rectangle city its envelope sits in. Boston
is a polygon too, so it and Cambridge, Somerville, Brookline, Belmont and
Watertown meet edge to edge, and ground in none of them (Lexington, the
harbour, the towns past the metro run) belongs to no city: the metro's predictions there stay staged,
unpublished, until the town gets a boundary file and becomes a city.
Three things follow where a polygon draws the line,
and only there:

- **Inventories are clipped to it** (`clip_to_polygon_territory`): a town's
  own rows outside its polygon are dropped, and so are the surrounding
  city's rows inside it. This is the border dedup (below).
- **An unattributed row goes to the town it stands in** whatever city it
  names (`territory_city`), within the family of cities carved from one
  another: every community, satellite and predicted row in those five towns
  was recorded as Boston's. The per-city community and satellite freshness
  columns move a family together for the same reason.
- **The OSM extract keeps the nodes inside the polygon** (`in_city_territory`
  in `shared/osm.py`); the model's read of the staged extract filters by the
  envelope only (`tools/sync_osm_territory.py`). No model carries a polygon.
  After adding or changing a boundary file, force the `osm-{code}` (or
  `osm-{country}`, once for all of them) and then
  the `source-{code}` job of the town and of every neighbour that gave up
  ground to it (`EXTENDING.md`, "Register the code").
- **A worker reads the polygons from one parquet per country**, not the files: the cloud
  bundle excludes `raw/boundaries/*` (a polygon is tens of kilobytes and the
  sync caps its body), and `tools/publish_boundaries.py --publish` uploads
  them under their content hash and names them in `shared/boundary.py`
  (`BOUNDARY_PARQUETS`, with the cities each holds). Every ingest and probe
  is its own process, so a read here is paid hundreds of times a day: which
  cities are polygons and whose envelopes meet is answered from the bundle,
  and a polygon is two ranged requests (the country's footer, then the city's
  own row group). Ask `has_boundary`, never `city_boundary(...) is None`, when
  the polygon itself is not wanted. `test_the_published_boundaries_are_the_files` fails
  until a new or edited file is published.

A prediction run and a LIDAR table cover ground, not a city, so neither is
read by a city: the world tiles stage predictions one file a tile, give each
row to the predicting city whose territory holds it, and look up the height
of every tree its inventory did not measure in the canopy tables over the tile (`CANOPY_STAGED_WITH` names the
table a carved town's ground is in). See `docs/WORLD_TILES.md`.

## Position correction (`raw/tree_position.preql`)

A tree whose coordinates fall inside an Overture building footprint or a
road's carriageway is moved to the nearest open ground before the cluster
merge, for cities that opt in. The reference is `docs/POSITION_CORRECTION.md`;
the shape:

- **The key is derived in the model.** `tree_position.preql` computes
  `snap_cell` (a fixed ~2 m lat/lon grid cell) from each raw row's own
  coordinates and joins the lookup on it, so no ingest and no partition
  carries the column. It needs pytrilogy 0.3.360 or later: earlier releases
  planned a lookup keyed on a derived concept against one source but not
  against a partitioned union, which is why the key was stamped by
  `enforce_tree_schema` until now. `shared/overture.py` keys the staging
  table from the same two constants (`SNAP_CELL_*` in `shared/ingest.py`)
  and `test_position_grid.py` pins that the two agree.
- **The lookup is a staging parquet, one row per blocked cell**
  (`staging/{code}_overture_snap.parquet`), built by the `overture-{code}`
  job from one DuckDB spatial query over Overture's S3 release
  (`shared/overture.py`). Its watermark is the Overture release date, so the
  weekly firing rebuilds only when a release lands; publishing marks the city
  stale through its `{slug}_overture_probe.py`.
- **The position policy is the city's.** A city with a lookup imports
  `tree_position` (which merges the corrected point into `latitude` and
  `longitude`); every other city merges `merged_latitude` and
  `merged_longitude` itself, one line each beside its dbh merge.
  `tree_dedup.preql` merges neither, because two merges into one concept
  conflict. `test_position_grid.py` checks every city has exactly one.
- **The city parquet keeps both.** `latitude`/`longitude` are the corrected
  point; `source_latitude`/`source_longitude` the survivor's own;
  `position_adjustment` (`building`, `road`, null) and `position_shift_m`
  say what happened. The rollup carries only the corrected point.
- **Rolling a city on**: `OVERTURE_SNAP_CITIES`, the staging model and job,
  the city-model wiring, then stage the table by hand
  (`uv run {code}/{slug}_overture_extract.py`) before the city's next
  refresh — the model reads the object by URL and a refresh before it exists
  fails on the read. No OSM re-extract is needed; the cell is derived from
  coordinates the staged object already carries.

## Deduplication (`raw/tree_dedup.preql`)

One shared cluster merge every city imports. Trilogy joins are equality
only, so the model derives a grid cell from lat/lon in four copies of a grid
staggered by half a cell; two points within half a cell share a cell in at
least one grid. Every row resolves to one canonical cluster id (municipal
first, then community, then satellite, then OSM), each attribute is picked
across the cluster by a value function (community first for photo and
person, most specific species name), and the survivor is the row whose
`tree_id` equals its cluster id. `merged_sources` and `merged_tree_ids`
record what it absorbed. The published target carries
`where tree_id = cluster_id and reported_missing = false`, so a parquet holds
exactly one row per tree, and none for a tree reported gone.

- The cell size is per city in `DEDUP_CELL_METRES`, rendered into the model
  by `tools/dedup_cells.py --write`. Calibrate with
  `tools/osm_dedup_validation.py --city CODE`, which reports the mutual
  nearest-neighbour rate per distance band and names the regime; flag a
  band only when it is clearly duplicate-dominated (above 60%), never on a
  coin flip. A missed duplicate double-renders a dot; a false flag hides a
  real tree.
- The merge cannot see a duplicate inside one source, because every
  municipal row is its own cluster. A portal feed that holds several
  inventories is resolved in its ingest (`usbos/cambridge_tree_info.py`).
  Once candidates are gated on species, mutual-NN stops separating
  duplicates from neighbours (distinct Cambridge trees score ~75% at every
  band to 15 m), so calibrate such a match against a distinct-tree control
  and read `d1/d2`.
- For the same reason two neighbouring cities' inventories are never merged
  with each other. Where the line between them is a polygon each inventory
  is clipped to its own side, so a tree both record publishes once (Boston
  and the five towns once in its model). Where one model still unions
  neighbouring councils (Melbourne) a rank-and-genus block in that model
  drops the later inventory's copy; `docs/BORDER_DEDUP.md` has both.
- Needs pytrilogy 0.3.348 or later for the target-side `where`.
- The cross-city rollup does not carry the dedup columns, and
  `tree_info.preql` derives nothing: it reads published parquets.
- A city that imports the file but skips the `where` gate still builds,
  with counts that are simply high; `test_every_city_prunes_absorbed_rows`
  catches it.
- A notable-register row never takes part in the grid. Its cluster is the
  inventory tree its ingest linked it to, else itself, and no tier anchors
  on it. Linked, it lends the cluster its `tree_name`, `significance` and
  `significance_source` (a grouped max, below an approved report) and
  nothing else. The ingest drops an unlinked row (`notable_table`), so none
  should reach the build; one that did would be a tree of its own, published
  through `@by_source`'s last arm, which it shares with a lone prediction: a
  rank-0 cluster is always exactly one row.
  `test_notable_reconciliation.py` runs Boston's build SQL over the cases.

### Approved tree reports

A tree report (`reviewer/modifications.ts`) corrects a tree already on the
map: its species, DBH or position, or that it is gone. The reviewer publishes
approved ones to `community/tree_modifications.ndjson`;
`raw/tree_modification_info.py` resolves them to one row per tree, the latest
report winning field by field, and the tree reported gone only when its latest
report says so (a later update restores it). A proposed species goes through
`sanitize_species` like every other source. A report can also clear the DBH
(`clearFields: ["dbhInches"]`, emitted as `dbh_unknown`): the recorded value is wrong
and nobody has a better one, so `@corrected_dbh` publishes none until a later
report gives a value. A blank DBH still means "keep the source's".

`tree_dedup.preql` declares the datasource once and merges its key
**partially** into `tree_id` (`merge modified_tree_id into ~tree_id`): a LEFT
join, so a tree with no report keeps its row and a report for another city's
tree adds none. The correction lands on the row the reporter saw, the
cluster survivor, through `@corrected_dbh`, `@corrected_latitude` and
`@corrected_longitude` (and `merged_species`), which a city that merges its own
value calls too (Boston's imputed DBH, the Overture-placed point). A reported
position is final and not snapped again (`position_adjustment = 'reported'`).
Every target stores `reported_missing` and gates on it. A target's `where`
runs on every read, so a new gate column has to reach every published parquet
first (`tools/published_columns.py <column>`), as this one did.
`community_update_time.py` folds the modifications manifest into each city's
community column, so an approval marks that city stale.
`tests/test_tree_modifications_applied.py` runs reports through the SF build's
own SQL.

### Source diameter floors

Every city uses `shared.ingest.enforce_tree_schema` for measurement hygiene.
An inventory with a documented DBH default or minimum can pass
`dbh_floor=DbhFloorPolicy(floor_inches=..., min_age_years=...)`. The shared
Arrow rule clears only that exact value on plantings at least the configured
age. Declare the value in canonical **inches**, after any source-unit conversion.
It preserves rows, planting dates, other diameters, and young or undated trees;
invalid planting dates are cleared before this rule runs. Streaming ingests
accumulate `aged_dbh_floor` in their cleanup summary.

San Francisco enables a 3-inch floor with a ten-year cutoff because its
replacement inventory clamped smaller archived values to 3. Other inventories
opt in with evidence of their own default: age alone does not make a small
measurement invalid, and a diameter-class midpoint is not automatically a
placeholder. Without a policy, no age-based diameter rejection occurs.

The resulting null DBH follows the existing shared prediction path:
`predicted_dbh_cm` from planting age supplies `crown_input_dbh_cm`, with
`crown_dbh_source='age'` when a fit is available. The estimate is not written
back as a measured DBH. Existing published files change only after their city
ingest and downstream predictions are rebuilt.

## Rebuilding

Staleness is decided by the freshness probes, which watch the source data,
so a model change does not rebuild anything on its own. Force a city with
`trilogy refresh raw/{code}/{slug}_tree_info.preql -f {slug}_tree_info`,
then republish the rollup with `trilogy cloud jobs run urban-tree-full
--wait`. For a new column every partition maps: fire the `osm-{country}` jobs, and
the `osm-{code}` jobs two at a time (the city model reads the staged OSM parquet by column), force
each city with San Francisco first (it heads the rollup's file list), then
run `urban-tree-full`. DuckDB's multi-file scan takes its schema from the
first file and raises on a later file that lacks a column.
Do all of this before merging the model change: a merge deploys, and every
city refresh then asks its old parquet for the new column. A cloud job
reports a brand-new asset as up to date, so force its first build. On a
failed job, the top of stderr can be pytrilogy's harmless "Could not remove
staged object" warning; the real error is the `Unexpected error in` line
below it.

### Publish guards

Every published parquet carries `assert` clauses that pytrilogy checks on the
staged file before it replaces the published one; `prior(...)` is the same
aggregate over the parquet being replaced. A failing build keeps the
published parquet and fails the run with each measured value in the error.
The functions are in `core.preql` (`staging_common.preql` has its own `kept`):

| Datasource | Guard |
|---|---|
| each city's tree target (template) | `@kept(tree_id, 0.75)`: the city's survivors |
| each city's tree target (its own) | `@source_kept(tree_id, {code}_source, '<label>', 0.75)` per municipal and OSM label |
| each city's landmark target (template) | `@kept(landmark_id, 0.75)` |
| each OSM staging target (template) | `@kept(tree_id, 0.75)`: a truncated Overpass answer |
| each city's predictions, browser projection (templates) | `@kept(tree_id, 0.75)` |
| `full_tree_info`, `full_landmark_info` | `@kept_by(<key>, city, 0.75)`: no city vanishes from a rollup |
| `tree_enrichment` | `@kept(species, 0.75)` |

They replace hardcoded floors (Bogotá's 1,000,000-row check after its portal
served 100 rows on 2026-10-13): a ratio needs no revising as a city grows.

- Community, satellite, prediction and notable labels are not guarded per
  source (a notable row linked to its tree is absorbed by design), and nothing is
  grouped `by data_source`: pytrilogy fails a group that is missing from the
  new build, and a city's few community or satellite trees can all be
  absorbed by its inventory in one rebuild.
- A first build, or one whose previous parquet lacks a column the guard reads,
  has no prior and passes with a warning.
- A drop known to be real (a portal migration, a territory carved away) is
  built once without the guard, in the cloud: a manual trigger of the job with
  `{"flags": {"skip-validation": ["<datasource>"]}}` in the run body (the API's
  `RUN_FLAGS` allowlist; a person's token, not a scoped one), the same as
  `trilogy refresh <file> --skip-validation <datasource>`. That build is the
  next one's prior. Until it runs, the city's job keeps failing and its parquet
  keeps its old rows.
- `refresh --dry-run` lists each stale asset's guards; `validate datasource`
  runs the prior-free ones against the published parquet.

Data versioning: `data_version` in `core.preql` and the two constants in
`src/src/workers/parquetUrls.ts` move together, only for a change that breaks
an existing reader.

## Tree-level predictions (`raw/tree_predictions.preql`, `raw/city_derived.preql`)

Publishes `{code}_tree_predictions_v{n}.parquet` for each city, built by its
`derived-{code}` job from its own parquet: one row per tree (an unreviewed
imagery detection, `PREDICTED_{code}`, only where it has a LIDAR height, and
none counts toward density; its crown reaches the map from the city's
parquet), with a
predicted crown width (a genus-level power law fitted on Tallo, committed as
`crown_width_coefficients.csv`, refit with `tools/crown_allometry_fit.py
--write --coverage`; past the largest stem a genus fit saw, the crown keeps
growing at its division fit's rate rather than clamping, since most genus fits
stop short of the map's veterans), a diameter predicted from planting age where the tree
has a date and no diameter, a predicted height (a genus-level power law
fitted on the map's own LIDAR-heighted trees; both predictions are capped at
1.5 times the species' typical mature maximum, `docs/TREE_HEIGHT.md`), the observed LIDAR
`height_m` carried beside it (read from the city's own parquet; a city with
no survey binds it to null), a stand-density covariate, and
a null placeholder for age. Each crown and diameter prediction records the
model level (genus, family, division, global) and sample size. The age and
height models are fitted on the whole rollup, at most weekly (the fits'
watermark is floored to its Monday, `prediction_inputs_probe.py`), by two
core jobs: `refresh-allometry-fits`
(`allometry_fits.preql`) publishes the age fits and the height fit's sample,
and `refresh-height-fits` (`height_fits.preql`) fits and trims the height
model on that sample. Each publishes a table with one row per genus and one
with one row per fallback class (`age_genus_fits_v{n}.parquet`,
`age_class_fits_v{n}.parquet`, `height_genus_fits_v{n}.parquet`,
`height_class_fits_v{n}.parquet`), which every city's predictions read; a
week's new fits rebuild every city. They are
separate builds because the height fit's band nests each refit round inside
the next, and over the tree rows that nesting made the SQL megabytes long;
over the sample each round reads stored columns. The crown
model is not urban-calibrated and not density-adjusted; both are left to
curation. The height model is one metro's street trees until a second LIDAR
city is added. The map reads the crown width and both heights from the
city's browser projection (below), where the pipeline has already folded
them in; recorded values take precedence.
Predictions stay outside the frontend Trilogy model bundle. See
`MAP_CROWNS.md` for rendering and limits.

## Leaf habit where a tree stands (`raw/foliage_defaults.preql`)

The map draws a deciduous tree bare in its winter. A binomial answers that
from the enrichment table's `is_evergreen`; a tree recorded only to its genus
(16.5k `Quercus` in Boston alone) or of a species whose habit is unknown does
not, and the answer depends on where it stands: Boston's identified oaks are
all deciduous, Naples, Florida's all live oaks. `refresh-foliage-defaults`
publishes, per 1-degree cell and genus, the share of the genus's identified
trees that are deciduous, falling back to the 5-degree region and then the
whole world when a level has fewer than 20 identified trees. About 13k rows
and 80 kB (November 2026). It reads the rollup and the enrichment table by
name and refreshes on the fits' weekly watermark.

The browser does not join it per tree. The worker builds a lookup once per
world (`FoliageLookup`, `src/src/lib/foliageSeason.ts`) keyed by the code of
the world's species ENUM, and the crown and dot reads return that code
(`enum_code`) and four bits of the tree's id hash instead of joining a
species table. Each tree's leaf code (its latitude row and its drop and
leaf-out ranks) comes from the lookup, and is read against the day's season
table (`seasonTable`), which the colour SQL also reads (`seasonCountsSql`). Until the file is published, a species keeps the
enrichment's own answer.

## The world's geo blocks (`world_tree_blocks.preql`, `world/publish_blocks.py`)

What the map draws from. `publish-world-blocks` reads every city's browser
projection (below) and writes the same rows cut along a different line: one
parquet per Web Mercator z12 tile, holding every tree in it whichever city
published it, plus one vocabulary file for the world and a manifest that
names them all. The map fetches the manifest and then the blocks under the
camera, so nothing it loads is a city. `SEAMLESS_WORLD.md` is the reference:
the layout, the manifest, why the files are named by content, the guards,
and how the worker reads them.

It is a `run` job with a `call`, like the homepage feed, because Trilogy
writes a target as one file (`TRILOGY_BUCKETED_OUTPUT_SPEC.md` is the ask).
Four things follow from that and are the script's job instead of the
planner's:

- **Ordering.** The script reads the projections by URL, and each city's
  `derived-{code}` job publishes its own on that city's cron, so the blocks
  take whatever is published, once a day after `publish-full` (`always`).
- **The guard.** A candidate under 75% of the live manifest's trees, or
  missing a published city, is refused; the live manifest keeps serving.
- **What to rebuild.** Only the blocks whose trees changed since the last run,
  by fingerprint; all of them when the script or DuckDB changed
  (`SEAMLESS_WORLD.md`, "A run rebuilds only what changed").
- **Clean-up.** Blocks no manifest names are deleted after three days.

A new city needs nothing here: it joins the world on the tick after its
projection is first published, and until then the map shows no trees for it.

## The browser projections (`raw/city_derived.preql`, `raw/ecoregion_browser.preql`)

Since the world's blocks (above) the map no longer loads these: they are the
block job's input and the file behind a bookmarked city's city-wide reads
(`trees_published`: a species count, a deep-linked tree). The assembled
fallback this section mentions, and the worker's use of the vocabulary file,
are gone with the city load.

Publishes `{code}_tree_browser_v{n}.parquet`, one per city: the rows and
columns the map's worker keeps resident, with the display name (the
enrichment table's first common name, else the source's name, else the
species), the growth form (`default` where enrichment has none) and the
predicted crown width resolved as columns. The worker used to assemble that
shape on every visit from the city parquet, the enrichment table and a
per-city predictions slice, and in DuckDB-wasm the joins' transients are
kept by the heap for the life of the tab (`MOBILE_LOAD_BUDGET.md`). Each
city's `derived-{code}` job builds its projection right after its
predictions, from its own parquet and the enrichment table, and takes the
sizes from the predictions file it just wrote (as their own `published_*`
concepts, through a partial key, so a tree with no predictions row keeps its
row and nothing is sized twice). `ecoregion_browser_v{n}.parquet`
is the same idea for the ecoregion dimension: the three columns the worker
reads, without the 5 MB geometry column. `test_browser_projection.py` runs
the model's SQL over fixtures and pins the wiring.

Each projection is written in Hilbert order over (latitude, longitude) in
row groups of 10,240, so a phone's window reads the few groups near the
camera. Beside it the same job writes `{code}_tree_vocab_v{n}.parquet`
(`city_tree_vocab`): `count(tree_id)` by (city, data_source, species,
cultivar, tree_name, display_name), a few thousand rows. The worker builds
the resident table's ENUM types from it, because a `SELECT DISTINCT` over
the projection reads most of the file in DuckDB-wasm, and trusts it only
when its counts sum to the projection's row count; otherwise it scans the
projection. Its watermark is the city's `max()` of the projection's, since
the per-tree column is null for a tree with no prediction row.

The job's last file, `{code}_tree_review_v{n}.parquet` (`city_tree_review`),
holds only the trees whose recorded values want a second look, and one
unflagged row (null `review_flag`) so that a city with none still publishes a
watermark. Today that is
`dbh_outlier`: a diameter of 30"+ that is over three times its species' mean
in the city (binomials with 30+ measured inventory trees; never an imagery
detection). The tree card reads it by tree id (`src/src/lib/treeReview.ts`)
and asks for a check-in until someone visits; a check-in there records the
flag for the Second Look badge. An approved correction clears a flag on the
next build, since the comparison runs on the published, corrected diameter.
A city can narrow its own file with a `where` on its datasource.

Planner facts the model relies on: `**` is the power operator and there is
no `exp`, `ln` or `cos`; DuckDB's `greatest()` skips nulls; the enrichment
source is `root partial` so the join is FULL rather than INNER; a genus in
one coefficient table keeps its row from the other. `test_tree_predictions.py`
runs the model's SQL over fixtures and checks the CSVs against the fit gate.

## Correcting a species by hand

`data/raw/enrichment/admin/server.py` is a localhost form over the
enrichment table, and `cli.py` beside it the same backend (`backend.py`) from
the command line (`show`, `search`, `set field=value`, `pending`, `publish`).
Edits are staged locally; **Publish** re-reads the live
parquet, patches the staged rows and every alias row of the taxon, uploads
and reads back to verify. An edited row carries today's `enriched_at`, which
keeps the daily job from overwriting it. Sentinel rows and alias rows are
read-only. Needs `gcloud auth application-default login`;
`tests/test_enrichment_admin.py` pins the invariants. See
`docs/SPECIES_ENRICHMENT.md`.


## City rankings and badges

Two jobs build the rankings in the core's tick, at most weekly like the fits.
`refresh-ranking-lookups` (`raw/tree_ranking_lookups.preql`) publishes, per
city, how common each species is and the rank of each trunk and canopy size.
`refresh-rankings` (`raw/tree_rankings.preql`) reads the rollup once and joins
them on. In one stage the planner held the whole rollup several times over,
which fills a worker's disk. The output is
`tree_rankings_v{data_version}.parquet`, ordered by city and tree ID. It holds
every published tree except the imagery detections whose species the model could
not name; of those it keeps only the ones that lead their city's canopy. It
stays outside the frontend Trilogy model bundle.

- Trunk and canopy ranks are descending within a city. Ties share rank 1 and all
  tied leaders qualify. Only positive finite DBH/crown widths count, and the
  allometric estimates do not. Crown widths are ranked to the decimetre. An
  imagery detection's crown width, read by the model, does compete: in about
  half the cities with any crown width, detections have the only ones.
- Species share uses identified trees in that city's mapped inventory as the
  denominator. Sentinels have no rarity tier and do not enter that denominator.
  Rare is ≤1%, unusual is >1–5%, common is >5%. These describe inventory
  frequency, not conservation status or complete citywide coverage.
- Missions are offered only when enough targets with coordinates exist. The
  client reads at most ten candidates per mission, links to an existing tree
  deep link, and prioritizes available palm missions in warm biomes.
- Check-ins snapshot `rarityTier`, `trunkRank` and `canopyRank`. City missions
  count distinct tree IDs; repeat visits do not earn the same city badge again.
  Points are summed once per earned badge. Old check-ins keep their old badge
  rules and cannot invent missing historical ranking facts. Legacy Rare Find
  retains its ≤10 trees rule; new snapshots use the percentage tier.
- Ranking lookup is best effort with a bounded wait on submission. If unavailable,
  the check-in still saves and existing badges count, but ranking missions cannot
  credit that visit. This initial implementation derives private points on the
  client; it is not a server-verified competitive leaderboard.

Rollout: apply the updated Firestore rules before shipping clients that attach
`ranking`; sync and run `refresh-rankings` to publish its first parquet. Until that
asset exists the mission panel shows a retryable unavailable state. The source
can be checked without publishing using
`trilogy refresh --dry-run raw/tree_rankings.preql` (exactly one output asset).
