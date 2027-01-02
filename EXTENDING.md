# Extending the Tree Map: Adding a New City

The runbook. Each step is the rule and the check. The pipeline reference is
`docs/DATA_PIPELINE.md`; landmarks are `docs/LANDMARKS.md`; species handling
is `docs/SPECIES_ENRICHMENT.md`.

## The quick path

```bash
# 1. Find the portal's tree layer. For any ArcGIS Hub site, this is one command:
cd data/raw && uv run shared/platforms/arcgis.py opendata-geospatialdenver.hub.arcgis.com

# 2. Look up the ecoregion at the city centroid (RESOLVE ECO_ID):
curl -sG "https://services.arcgis.com/P3ePLMYs2RVChkJx/arcgis/rest/services/Resolve_Ecoregions/FeatureServer/0/query" \
  --data-urlencode "geometry=-104.9903,39.7392" --data-urlencode "geometryType=esriGeometryPoint" \
  --data-urlencode "inSR=4326" --data-urlencode "spatialRel=esriSpatialRelIntersects" \
  --data-urlencode "outFields=ECO_ID,ECO_NAME" --data-urlencode "returnGeometry=false" --data-urlencode "f=json"

# 3. Scaffold every registry edit and every boilerplate file:
cd data/raw && uv run tools/new_city.py \
    --code USDEN --name Denver --slug denver \
    --center 39.7392,-104.9903 \
    --bounds 39.45,39.95,-105.65,-104.55 \
    --source-label DENVER_OPENDATA \
    --ecoregion 402 --usda-zone 6 \
    --city-cron "0 40 15 * * SUN,WED" --osm-cron "0 30 2 * * SAT"
```

`--dry-run` lists the files first. The scaffolder is idempotent and stages
everything in memory, so a failure leaves the tree untouched.

**It edits no shared file.** It writes the city's manifest,
`data/raw/{code}/city.toml`, and runs `tools/sync_cities.py`, which generates
every shared registry from all the manifests (see "The city manifest" below).
Everything later in this guide that names a registry (`CITY_TERRITORY`,
`DEDUP_CELL_METRES`, a cloud job, an attribution row) is a key in that file.

**Then the four things it does not do**, each needing a measurement or a look at the portal:

1. **Fill in `{slug}_tree_info.py` and `{slug}_update_time.py`** (steps 4 and 5).
2. **Find a landmark source** and write `{slug}_landmarks.py` plus its probe: a call to
   `../landmarks_probe.py` where the register is on a platform it reads, a
   `{slug}_landmarks_probe.py` of its own only where none fits (Landmarks below).
3. **Bootstrap the OSM staging object**: `uv run osm_extract.py {CODE}`, or the
   country (`NL`, `LU`) where it is staged whole (`OSM_COUNTRY_EXTRACTS`).
   The extract raises on an empty answer, because an over-budget Overpass
   answers 200 with no elements. A town nobody has mapped trees in really is
   empty: confirm it with a control box (a mapped neighbour) in the same
   query, then list the city in `OSM_UNMAPPED_CITIES` (`shared/osm.py`) and
   re-run, which stages an empty object. Stoughton is the instance.
4. **Calibrate the dedup cell size**: `uv run tools/osm_dedup_validation.py --city {CODE}`,
   then set `dedup_cell_metres` (and why, in `dedup_note`) in the manifest and
   run `uv run tools/sync_cities.py`.
   Never copy one. Before the first cloud build pass `--osm-parquet` and
   `--inventory-parquet` to calibrate against local files. A city with no OSM
   rows cannot be calibrated; keep the default and say so in its comment.

Then the checks:

```bash
cd data/raw && uv run --no-project --with pytest --with pyarrow --with "pytrilogy>=0.3.554" --with "duckdb>=2" --with requests python -m pytest tests -q
cd data && trilogy refresh --dry-run raw/{code}/{slug}_tree_info.preql
cd data && trilogy refresh --dry-run osm_staging/{code}_osm_staging.preql
```

`test_city_wiring.py` walks every registry a city must appear in and names
anything missing. Each dry run must report **exactly one** asset; more means
an import reaches too far.

Run `trilogy` at the same floor as the tests (`uv run --no-project --with
"pytrilogy[cli]>=0.3.419" --with "duckdb>=2" --with pyarrow --with requests
trilogy ...`, plus `--with tzdata` on Windows), not whatever an old virtualenv has on `PATH`: 0.3.401 answers
a dry run of a never-built city with "No stale assets found", which reads
like a pass.

## City codes

Five uppercase letters: ISO 3166-1 alpha-2 country plus a three-letter city
abbreviation (`USSFO`, `USNYC`, `FRPAR`, `CAVAN`, `GRSAN`). Prefer a readable
abbreviation over the IATA code, since the code appears in URLs. Parquets use
the lowercase code: `frpar_tree_info_v{n}.parquet`.

## The shape you are adding to

Each city is an independent pipeline of three jobs in `data/trilogy.toml`:
`osm-{code}` (weekly Overpass extract to a staging parquet; one `osm-{country}`
for all of the Netherlands or Luxembourg), `city-{code}`
(the refresh: portal plus community plus staged OSM, deduplicated, published
as `trees/{code}_tree_info_v{n}.parquet`) and `landmarks-{code}` (no cron
when the source is a curated CSV). A daily core reads only published
parquets and never a portal. The browser reads the parquets with DuckDB-WASM
and never touches raw data.

Rules that hold while wiring:

- **A city model's imports decide its job's bundle.** Import `tree_common`,
  `community_tree_info` and `tree_dedup` only (plus `tree_position` for a
  city with an Overture lookup, `docs/POSITION_CORRECTION.md`); never another
  city or the cross-city merge.
- **`data_source` is a per-city enum key**, and every raw source claims
  `complete where city = 'X' and {code}_source = 'Y'`. A source claiming the
  whole city alone silently drops the other partitions' rows.
- **`complete where` asserts; `where` filters.** The shared community and
  satellite ingests return every city, so each such partition also carries
  `where city = 'X'` after its file clause.
- **Staged parquets live in GCS, never in git.** Their watermark is the
  object's publication time.

## Step by step

### 1. Understand the source

Check `docs/REJECTED_SOURCES.md` first: it lists the leads already turned
down (licence, unofficial copies, territory) and why. When you drop a lead,
add it there.

You need a stable unique id, a scientific-name species field, WGS84
coordinates, and a diameter or a proxy (circumference in cm converts as
`dbh_in = circ_cm / (pi * 2.54)`). Missing fields are fine as null.

**The id is the grain; verify it before committing to it.** It is also the key
a community check-in is recorded against, so what matters most is that it
survives the publisher's next reload. Preference:

1. A publisher-guaranteed per-feature id (`GLOBALID` on ArcGIS).
2. The source's own asset id, once checked unique and non-null over the whole
   layer. Never a field that merely sounds like an id.
3. **No stable id: the rounded coordinate**, rendered rather than hashed so a
   row traces back to its source feature by eye:
   `{prefix}-{lon:.7f}_{lat:.7f}` (7 dp, ~1 cm, below any real re-survey and
   insensitive to a float writer's last digit). Position alone, never folded
   with an attribute: a re-survey re-measures DBH, which would re-key every
   re-measured tree. Where several rows share a coordinate the id cannot tell
   them apart, so every row at that point is dropped with a logged count;
   only where they are identical (same species and size: one tree recorded
   twice) is one kept. Use the helpers in `shared/ingest.py`, never an
   f-string: `coordinate_tree_id(prefix, lon, lat)` for the id (and
   `coordinate_key` for the rounded position), then
   `drop_stacked_coordinates(table, label=..., identical=(...))` on the
   transformed table; `tests/test_coordinate_ids.py` lists the cities on
   them. Used by Philadelphia (`objectid` is a row number
   within one year's layer), Tokyo and Longueuil (no id column at all), and
   Spokane, Houston, Kelowna and Portland's street layer (`OBJECTID` 1..N
   with no gaps: a layer reloaded whole).

`OBJECTID` is a row number, not an id: an ArcGIS layer reassigns it whenever
it is truncated and reloaded, and dense 1..N values are the sign of a layer
that is. Use it to tell apart the rows a real id repeats (Baltimore,
Charlotte, Columbus), or alone only where the layer is shown to be edited in
place -- gaps left by deletions, a versioned geodatabase -- since there a
moved tree keeps its OBJECTID but would change a coordinate id. Naples is
the one city keyed that way. Before moving an existing city's id, check
Firestore `checkins`/`treeCheckinStats` and the published community,
satellite and modification feeds for ids under its prefix: a new id
orphans them.

`enforce_tree_schema` refuses a repeated or null `tree_id`; drop unidentified
rows in the ingest with a logged count.

**Read a coded field's domain before deciding what a column holds**
(`coded_value_domain(layer, field)`). A column that looks like common names
or size classes may map every code to the binomial or to published bands.

### 2-3. Register the code

The scaffolder does this, in the manifest: the code (the `city` enum in
`core.preql`), `municipal_sources` (`MUNICIPAL_DATA_SOURCES`), `bounds`
(`CITY_BOUNDS`, the generous sanity box) and `territory` (`CITY_TERRITORY`,
the non-overlapping rectangles that decide which city an OSM node or
community submission belongs to; a string between two boxes is a comment
line). **If the city has a neighbour on the map, carve both territories
along the real boundary**, in both manifests; the scaffolder writes the
envelope, and `test_city_territory.py` fails on an overlap.

**A town that interlocks with its neighbours is a polygon, not a staircase.**
Where a river separates two cities a few rectangles follow it. Where towns
meet street by street (Cambridge and Somerville, Brookline inside Boston) a
staircase fine enough is hundreds of boxes, slower than the polygon and
still metres wrong: on Boston's 2.98M published rows a bbox-prefiltered
`ST_Contains` took 21-465 ms against 1.8-31 s for the staircase.

**Every US city is a polygon**, one alone on the map included. Its envelope takes in the
suburbs, and every OSM node and submission there was published as the
city's (the audit that moved 49 US cities: Portland's box held 15,034 OSM
trees outside the city limits, Denver's 155k). A city whose own inventory reaches past its line takes
the polygon anyway, and the clip below drops those rows: Denver's Mountain
Parks (5,864 trees, 1.9%), Bismarck's General Sibley Park (2,957, 12%), what
Trees Atlanta plants in Decatur and Dunwoody (18,290, 18%), San Francisco's
predictions in Marin and San Mateo counties (179,143). A town that should
keep them becomes a city of its own, or the county does where much of the
ground is in no incorporated place, as around San Francisco, DC and
Baltimore; `--minus CODE` cuts a city already on the map out of its county
(San Mateo County, `--minus USSMQ`). Measure first, so the pull request can
say what goes: the share of the published inventory outside the polygon, and
how far outside. An inventory a county keeps takes the county's line
(`--county`: East Baton Rouge Parish, Pinellas, Sarasota). So:

```bash
cd data/raw && uv run tools/fetch_boundary.py --code USCAM --state 25 --name Cambridge
cd data/raw && uv run tools/fetch_boundary.py --code USSEA --at -122.3321,47.6062
```

The first reads TIGER's county subdivisions, the New England town; the
second the consolidated city or incorporated place containing the city's
`cityConfig.json` centre, everywhere else. Neighbours must come from the
same layer (a place and a county subdivision can overlap). Either writes
`boundaries/{code}.json` (US Census TIGER, public domain) and prints the
territory: the polygon's envelope, one rectangle, for the manifest's
`territory`; widen `bounds` if it does not hold it.

Outside the US the line is an OpenStreetMap administrative relation (ODbL):

```bash
cd data/raw && uv run tools/fetch_boundary.py --code DECGN --osm-relation 62578
cd data/raw && uv run tools/fetch_boundary.py --code DEHAM --osm-relation 62782 --within 53.39,53.74,9.7,10.33
```

Pick the relation that is the inventory's ground, which is not always the
municipality: most French inventories are kept by the métropole
(`boundary=local_authority`, e.g. Bordeaux Métropole 905682), and Lyon's by
the Métropole de Lyon. Measure the published inventory against both lines
and take the one that holds it. `--within` drops far exclaves nobody
inventories (Hamburg's Neuwerk, San Francisco's Farallon Islands). The Dutch cities use the Kadaster's
national line from PDOK (CC BY 4.0) instead. The file is the whole registration
(`shared/boundary.py`):

- the town's territory is the polygon inside that envelope;
- any rectangle city the envelope reaches into gives up that ground
  (`carved_out_of`), with nothing to declare on its side;
- both inventories are clipped to the line on the way in
  (`clip_to_polygon_territory`, inside `validate_coordinates`), so a border
  tree two towns record publishes once, from the town it stands in;
- the town's OSM extract keeps only the nodes inside the polygon, and
  `tools/sync_osm_territory.py` writes the envelope into its model's OSM
  `where` (no model carries a polygon);
- **publish it**: `uv run tools/publish_boundaries.py --publish` uploads each
  country's boundary files as one parquet named by their hash and writes the
  names into `shared/boundary.py`. The files never reach a worker (the cloud bundle
  excludes them), so an unpublished boundary is a town the cloud does not
  know; `test_the_published_boundaries_are_the_files` catches it.

A town outside the US needs its own boundary source; write the same
one-feature file and say where it came from in its properties.

**Move its neighbours to boundaries too.** When a city becomes a polygon,
every city on the map that borders it becomes one in the same pull request,
from the same layer. A rectangle left beside a polygon still claims ground
that belongs to no city or to the next town to be added.

**After the merge, re-extract every city that gave up ground.** A staged OSM
extract keeps the territory it was cut with until its weekly run, and the
model filters it by rectangle only, so until then both cities publish the
same trees. Uijeongbu, added inside Seoul's rectangle, put 41 OSM ids in the
rollup twice (2026-12-27), and `validate-core` failed on them. Once the sync
has deployed the boundary, for each neighbour that was cut or moved, one after
the other:

```bash
trilogy cloud jobs run urban-tree-osm-{code} --force {code}_osm_staging --wait
trilogy cloud jobs run urban-tree-source-{code} --force {slug}_tree_source --wait
```

In a country staged whole the first line is run once, for the country:
`urban-tree-osm-nl --force nl_osm_staging`.

A city that gives up more than a quarter of its OSM trees is refused by its
own guards (Antwerp's rectangle held 6,816 and its boundary holds 1,219):
measure the drop first, then add `--skip-validation` with the same datasource
name to both commands. The daily tile, city and core ticks carry it from there.

**Add the town a rectangle was covering for.** Where a rectangle published a
neighbour's OSM trees, moving it to its line takes them off the map unless the
neighbour is a city. One with no inventory can be OSM only (`municipal_sources
= []`, `data_freshness = "none"`): Antwerp's twelve and Seoul's five were
added for that, each having 50 or more trees in the old rectangle. A Flemish
town's landmarks are `shared/onroerend_erfgoed.py`.

### 4. The freshness probe (mandatory)

`{slug}_update_time.py` emits one row with the portal's last-modified time via
`emit_freshness("{CODE}", fetch_modified_at)`, fetching with
`get_json_with_retry` or the platform module's watermark helper. Without it
the city re-downloads on every tick.

- Availability problems degrade, never raise: the helpers classify a non-JSON
  200, a provider error envelope and a timeout as `UpstreamUnavailable`, and
  `emit_freshness` then emits the epoch, so the city sits out one tick.
- A schema change must raise (`RuntimeError`), or the city freezes silently.
- One `auto {code}_data_updated_through` per city in `tree_common.preql`. A
  city with several sub-sources coalesces them with `greatest()` into that one
  property, and only that property goes in `freshness by`.
- Check the portal's maintenance window before choosing a tick.

### 5. The fetch script

`{slug}_tree_info.py` downloads, maps to the canonical schema (`tree_id`,
`city`, `species`, `cultivar`, `plant_date` as `date32`, `latitude`,
`longitude`, `diameter_at_breast_height` in inches, and `crown_width_m` in
metres if the portal records a crown spread -- few do; the schema emits it as
null otherwise), calls
`enforce_tree_schema(table, city=..., data_source="{LABEL}_OPENDATA",
columns={...})` last, and returns the table from a function it serves with
`raise SystemExit(run(tree_info))` (`from trilogy.io import run`). Never write
the stream with `emit_arrow` or by hand: `run` is what gives a traced refresh
the script's own time, rows and error, and what honours the `--filter`,
`--limit` and `--columns` Trilogy pushes down. The fetch goes inside the
function, not before it, or the trace shows the script's time as start-up.
`test_script_datasources.py` holds every script datasource to this.

A portal's common-name column is not mapped: common names come from the
enrichment table. `tree_name` is a tree's own proper name ("The Senator"),
and only a portal that really publishes those emits it, passing
`proper_names=True` to `enforce_tree_schema`; without that flag the column is
published as null (docs/NAMED_TREES_AND_CROWN_POSITION.md). A city's register
of remarkable trees is never mapped into its inventory ingest; see
[Notable registers](#notable-registers-optional) below.

- **Use the platform module**: `shared/platforms/arcgis.py`, `socrata.py`,
  `ckan.py`, `wfs.py`. They own paging, watermarks and geometry handling
  (page size from `maxRecordCount`, termination on `exceededTransferLimit`,
  the string `"NaN"` for a missing geometry). OpenDataSoft has no module.
  Write a shared module (platform or common-name table) when the third
  city needs it, not the first.
- **A Dutch register uses `shared/dutch.py`**: names with their cultivars,
  planting seasons, trunk-diameter classes, and ids that fall back to the
  position where a number is missing or repeated. The city's script holds only
  its layer, its columns and which rows are not trees (`nloss/` is the
  shortest; `nldev/` uses the fallback). `TrunkReader` takes a class column
  that mixes metres and centimetres, `planted_at_age` a tree's age. One
  register shared by two councils is a shared module (`shared/bar_trees.py`,
  `shared/woerden_trees.py`).
- **Types are enforced, not inferred.** `enforce_tree_schema` casts every
  canonical column and raises on a lossy cast. An all-null `plant_date` is
  still `date32`.
- **`species` is the scientific name only.** Strip a `:: common name`
  suffix; concatenate genus and epithet; leave a quoted cultivar in (the
  schema moves it to `cultivar`). A portal that publishes common names gets a
  `shared/species/{language}.py` table (English, Japanese, Spanish,
  Chinese, Czech, Korean, Hebrew and Dutch exist); curate it against POWO, never derive it from the
  enrichment parquet.
- **Null a portal's stamped default planting date** in the ingest
  (`PLACEHOLDER_PLANT_DATE`). `enforce_tree_schema` already nulls dates
  before 1500 or in the future, and diameters that are zero, negative,
  over 200 inches, or wider than the species' trunk ceiling
  (`GENUS_DBH_MAX_INCHES` in `shared/diameters.py`). That ceiling is not a
  substitute for nulling a portal's "not measured" code in the ingest: a
  placeholder under it (99 on an oak) is published as a measurement.
- **A multi-stem tree publishes its combined diameter**, sqrt of the sum of
  the stems' squares. A portal with a stem count, a single/multiple flag or
  listed stems reads it into `stem_count` (`shared.diameters.stem_count`)
  and binds `stem_count: ?raw_stem_count,` in its partition; check its
  within-species curve first, since some portals record the sum of the stems
  or the largest one. Method and per-source readings: `docs/MULTI_STEM.md`.
- **A coded numeric field needs a parse-failure guard**: count the strings
  you could not read and refuse to publish above 1% of rows.
- Rows describing an empty site (`Vacant`, `Stump`, a planting site) are
  dropped by the shared rule; `Unknown` and `Dead` are trees and stay. That
  rule reads `species`, so a portal that records site status in a column of
  its own (Cambridge's `sitetype`) drops those rows in its ingest.

### 6. The city model

`{slug}_tree_info.preql`: the probe datasource, the `{code}_source` enum
(`{LABEL}_OPENDATA`, `COMMUNITY_{CODE}`, `OSM_{CODE}`), one root partial
datasource per partition, the staged-OSM partition, `import ..tree_dedup;`,
the dbh and position merges (`merge merged_dbh into
diameter_at_breast_height;`, `merge merged_latitude into latitude;`, `merge
merged_longitude into longitude;`), and the published target. The scaffolder
writes this file; verify the dry run's SQL contains a `UNION ALL` and
references `community_tree_info.py`. A new city starts without the Overture
position correction; opting in is a separate step
(`docs/POSITION_CORRECTION.md`).

The shapes are templates in `tree_dedup.preql`, so the city file holds only
what is its own:

- Each partition `extends tree_partition`, which maps the shared `raw_*`
  concepts (never the canonical ones; the dedup merge derives those). The
  city adds `data_source: {code}_source`, its `complete where` and its file,
  and re-binds any column its source names differently (`dbh: ?raw_dbh`) or
  leaves empty (`species: ?raw_species`). A child cannot drop a column, so a
  source without one emits it null.
- The target `extends published_tree_info`, which brings the canonical
  columns, the prune (`where tree_id = cluster_id and reported_missing =
  false`) and the publish guard `@kept(tree_id, 0.75)`. The city adds
  `data_source`, its watermark, `complete where city = '{CODE}'`, the file,
  `freshness by`, and one `assert @source_kept(tree_id, {code}_source,
  '{LABEL}', 0.75)` per municipal and OSM label
  (`test_every_city_refuses_a_collapsed_build`). Any extra `where` is ANDed
  onto the prune.

`test_data_sources.py` parses the model to check these, so a column moved
between the template and the city is judged by what Trilogy composes, not by
the text.

**Mark any column a source can leave empty `?`** in every datasource that
maps it; an unmarked column joins with `=` and drops null rows without an
error. Compare each partition's row count against the source before calling
a rebuild good.

### 7-8. Cross-city registration and the OSM model

`tree_info.preql`, the app's tree model, is generated; never edit it or
import a city model into it. `tools/sync_app_models.py` writes one
`root partial datasource` per city over that city's published parquet, read
from the city's published target: the same `complete where`, the template's
columns plus the city's extras (`borough`, `height_m`), and `?` wherever the
target marks a column nullable. It has no merge, no watermark and no
`freshness by`, because the resolver parses the whole bundle on every
dashboard and chat request and the parquet already holds what the city
model derives. `new_city.py` runs it; rerun
`uv run tools/sync_app_models.py` after any change to what a city publishes
(a new column, a nullability change), and `--check` is what
`test_app_models.py` asserts. It stops if the target lacks a template column,
so a new city's target must publish every column of
`app_city_trees`. The frontend needs no edit: `ALL_MODEL_SOURCES` in
`src/src/trilogyModels.ts` bundles `tree_info` and `landmark_info`, never a
city file, and `test_browser_bundle.py` keeps it that way. `full_tree_publish.preql` gets one line in its file list
(`test_rollup_reads_every_city`). `osm_staging/{code}_osm_staging.preql` is
the thin per-city extract model over the shared `osm_rows.py`, selected by
`where city = '{CODE}'` (a city of a country staged whole has none).
`OSM_DATA_SOURCES` and the dedup grid come from the
manifest (`dedup_cell_metres`: start at 10, then measure); the sync writes
both. A city-unique column (`borough`) must
be declared on the OSM partition too (`OSM_EXTRA_NULL_COLUMNS`).

### 9. Schedule it

Three `[[cloud.job]]` entries in `data/trilogy.toml`, generated from the
manifest's `[jobs.city]`, `[jobs.osm]` and `[jobs.landmarks]` (schedule,
timeout, memory, and a `*_note` above any of them). Nothing errors when one
is missing; `test_cloud_jobs.py` is the check.

- Write the day of week as a name (`SUN,WED`). The parser numbers days 1-7
  from Sunday, so a numeric day fires a day early, silently.
- Start in the twice-weekly tier (the day after the city's OSM extract and
  mid-week). Measure with `tools/portal_cadence.py --record --city {CODE}`
  over a few weeks and move to daily only if the portal moves daily. Twice
  weekly is the floor regardless, because approvals and the weekly OSM
  extract also make the parquet stale.
- No `[jobs.osm]` in a country staged whole. Elsewhere pick an OSM minute nothing else uses; extracts are thirty minutes apart
  and never concurrent (`test_osm_extract_jobs_never_fire_together`).
  Overpass answers an over-budget request with a 200 that looks like a city
  with no trees.

### 10-11. Frontend and attribution

`src/src/cityConfig.json` gets `"USDEN": { "name": "Denver", "center":
[lon, lat] }` from the manifest's `name` and `center` (longitude first;
`test_city_is_in_the_frontend_config` catches a swap). That entry adds the
city to the picker, the worker's parquet URL, the chat's model glob and the
`pnpm test:queries` sweep. Attribution is the manifest's `[[tree_sources]]`
and `[[landmark_sources]]` (`src/src/data/sourceCatalog.ts`; OSM data is
ODbL: credit OpenStreetMap contributors) and `[labels]`
(`src/src/data/dataSources.ts`); `README.md`'s source tables are still
written by hand.

## The city manifest

`data/raw/{code}/city.toml` holds every fact about a city that a shared file
used to carry: `tools/city_manifest.py` lists the keys, and any `*_note` key
is a comment the generator writes above the entry (the reasoning behind a
territory cut or a dedup cell lives there now). `tools/sync_cities.py`
writes, from all of them:

- `shared/city_registry.py`, which `shared/ingest.py` and `shared/osm.py`
  re-export (`MUNICIPAL_DATA_SOURCES`, `OSM_DATA_SOURCES`, `CITY_BOUNDS`,
  `CITY_TERRITORY`, `DEDUP_CELL_METRES`, `OSM_CITY_NAMES`, and the opt-in
  imagery registries `SATELLITE_DATA_SOURCES`, `PREDICTED_DATA_SOURCES`);
- the regions between `>>> sync_cities:` and `<<< sync_cities:` markers in
  `core.preql`, `city_ecoregion.preql`, `tree_common.preql`,
  `satellite_tree_info.preql`,
  `community_tree_info.preql`, `landmark_common.preql`, the two rollups,
  `trilogy.toml`, `dataSources.ts`, `sourceCatalog.ts` and
  `dashboardContextSource.ts`, plus both city configs whole;
- then it runs the generators that read those (`sync_osm_territory`,
  `dedup_cells`, `sync_city_derived`, `sync_app_models`).

Never edit a marked region: edit the manifest and rerun the sync.
`test_sync_cities.py` fails while anything is stale. The manifests stay out
of the cloud bundle (`exclude` in `trilogy.toml`); jobs read only the
generated files.

**Two branches that each add cities meet only in generated files**, and
regenerating is the merge: after `git merge` (or a rebase stop) reports
conflicts in them, run

```bash
cd data/raw && uv run tools/sync_cities.py --resolve
```

which takes the current side of every conflict inside a generated region
(merge or diff3 style) and then rewrites the regions from the manifests,
which hold both branches' cities. A conflict anywhere else (a manifest both
branches changed, a hand-edited schedule or prose outside the regions, a
hunk across a region's markers) is a real one: `--resolve` lists it and
writes nothing until it is merged by hand.

## Splitting a metro into its towns

A model that unions several municipalities' inventories (Melbourne's councils,
Adelaide's, Edmonton's with St. Albert) dates from when the map browsed one
city file at a time. The map reads world blocks now (`docs/SEAMLESS_WORLD.md`),
so each municipality is its own city. Boston's split (Cambridge, Somerville,
Brookline, Belmont, Watertown) is the worked example; per town:

1. **Scaffold it** with `new_city.py`, passing the town's existing
   `--source-label` unchanged: a `data_source` value and a tree id never
   change in a split, so check-ins and links survive.
2. **`git mv` its ingest and probe** out of the metro's directory over the
   scaffolder's stubs and change the city code they pass to
   `validate_coordinates`, `enforce_tree_schema` and `emit_freshness`. A
   source with no date of its own, which used to publish when a sibling moved,
   needs a probe now (Belmont's emits the inventory's date and lets the weekly
   OSM extract re-read the portal).
3. **Fetch its boundary** (above) and set its manifest's `territory` envelope.
4. **Carry over every class of row the metro published there.** Rows with no
   municipal attribution were recorded under the metro's code, and the shared
   ingests re-home them within a carved family (`territory_city`), but only
   into a city that has the partition: in the town's manifest set
   `satellite = true` and `predicted = true` if the metro has them (the world
   tiles then give it the metro run's predictions on its ground); where the
   metro's LIDAR table covers it, add it to `CANOPY_STAGED_WITH`.
   `tests/test_split_towns.py` holds Boston's towns to this.
5. **Take the town out of the metro's model**: its partition, probe, enum
   value, `@source_kept` line, and any border-dedup block (the clip replaces
   it; `docs/BORDER_DEDUP.md`).
6. `tools/sync_cities.py` (it runs the territory and derived syncs), the
   tests, and a dry run of each model.

**A county whose one inventory covers its towns** (Pinellas, Sarasota, East
Baton Rouge) splits the same way, except that a town has no inventory of its
own to move: it reads its share of the county's.  The county ingest's
`tree_info(city_code, city)` takes the city being built, reads only the
features inside that city's envelope (`territory_envelope` in
`shared/platforms/arcgis.py`) and `validate_coordinates` clips them to the line.
The layer is read from a staged copy, never the server: one `register-{name}`
job reads it whole (`shared/county_layers.py`, `register_staging/portals.py`;
docs/LANDMARKS.md, "Shared registers"), and a new county does the same;
the town's `{slug}_tree_info.py` and `{slug}_update_time.py` call the county's
with the town's code.  Ids and the source label stay the county's, so the label
is the municipal source of every city in that family
(`test_data_source_labels_are_globally_unique`).  A town with no row in the
inventory is community-only.

Rollout, in this order, because the metro's published parquet still holds the
towns' trees until it rebuilds:

1. Before merge: bootstrap each town's OSM staging object and publish its
   tree and landmark parquets (below). Nothing reads them yet.
2. Merge, Cloud Sync, then at once force the metro's OSM extract and its city
   target with `--skip-validation`: it sheds the towns' rows, which trips
   `@kept` and the OSM `@source_kept` (that is what those guards are for).
3. The core chain by hand: `urban-tree-full`, validate, the browser
   projections, world blocks, rollups, rankings, website.

Between 2's merge and its rebuild the rollup holds the towns' trees under
both codes; keep that window short.

## Community-only cities

A city with no municipal inventory has an empty `municipal_sources` list in
its manifest (and `data_freshness = "none"`), no municipal script or probe, and a published watermark over the
community and OSM columns only. A city with **exactly one** partition must
also pin that enum value on the published target's `complete where`, because
a lone partial source is never a union candidate. Start from
`grsan/santorini_tree_info.preql`.

## Landmarks (mandatory)

Every city needs `{slug}_landmarks.preql` even if it yields zero rows;
`landmark_common.preql` gets the freshness property. `landmark_info.preql`,
which the app and chat import as `landmark`, reads the published union
(`full_landmark_info`) and names no city, so a new city needs no edit there:
its landmarks reach the app once the weekly `publish-landmarks` job has run. Schema: `landmark_id` (prefixed), `city`, `name`, `geometry_raw`
(WKT), `latitude`, `longitude`; city-specific extras are declared in
`landmark_common.preql`. The raw datasource `extends landmark_partition` and
the target `extends published_landmark_info` (both in `landmark_common.preql`,
the target with its publish guard), so a city lists only its extras.

Source preference: an official designation registry; a heritage dataset on
the trees' own portal; Overpass, **staged** and never fetched at refresh
time; a web directory geocoded with Nominatim into a committed CSV, published
by an uncronned `landmarks-{code}` job (`landmark_staging/`). Prefer the last
pattern for any curated CSV.

A US city can always fall back to the National Register of Historic Places:
`shared/nrhp.py` reads the NPS layers within `CITY_BOUNDS` and keeps the
listings whose `City` is the city. A city with no register of its own is a
`landmarks()` returning `national_register_table("{CODE}", "{City}", "{prefix}")`,
served with `raise SystemExit(run(landmarks))`, and
its probe is `file \`../landmarks_probe.py#nrhp\`('{CODE}')` (Belmont's pair is the model); a
city with a register of its own adds `national_register(...)` beside it
(Columbus).

**Build a new city's landmark parquet from its own preql** and check the row count against the script's output:

```bash
cd data && trilogy refresh raw/{code}/{slug}_landmarks.preql -f {slug}_landmark_info
```

## Imagery partitions (optional)

A city gets two kinds of imagery tree once the tree-detection model is
pointed at it: `SATELLITE_{code}`, detections a person accepted in the
reviewer, a partition of its own model; and `PREDICTED_{code}`, a bulk run's
detections published unreviewed, which the world tiles add
(`docs/WORLD_TILES.md`: the weakest source, dropped where any of the city's
trees shares a dedup cell with one). Wire both before the first run, so a
confirmation in the reviewer has somewhere to publish.

1. **Manifest**: `satellite = true` and `predicted = true`. `predicted` is what
   lets a tile give the city the predictions on its ground; a carved town sets
   it like any city.
2. **Model**, copying `uswas/washingtondc_tree_info.preql`: `import
   ..satellite_tree_info;`, the `SATELLITE_` enum value (never a `PREDICTED_` one:
   no source of the model claims it), the
   `{lc}_satellite_update_time` probe and its term in the published
   watermark's `greatest()`, and the satellite partition with its
   `where city = '{code}'`. The model reads no prediction.
3. `tools/sync_cities.py`, then the tests: `test_satellite_wiring.py`,
   `test_predicted_wiring.py` and `test_world_tiles.py` name whatever is
   missing.

The run itself (`imagery_model`, `urban_tree_ml.bulk_predict`):

4. **Plan** over the city's real ground, not its territory box:
   `plan --city {code} --boundary boundaries/{lc}.json --fill`, then drop the
   tiles that do not touch land (the Boston towns run clipped 32% away to
   water). The plan records the run and checkpoint, so plan with the model
   you will predict with.
5. **Pin the NAIP year** the model was tuned on (`--year`); without it a tile
   not yet cached takes the newest year, and a model can be much worse on an
   imagery cohort it never saw (v25 on Boston's 2025 flight).
   Outside the US there is no NAIP: download the national orthophoto sheets
   once and plan on them (`tree_predictions.pdok_sheets --area AREA --out DIR`
   for the Netherlands' PDOK Luchtfoto, then `plan --imagery DIR/catalog.json`).
   The plan's grid is then the sheets' CRS (RD New), its ids carry `p25`, and
   the sheets are read in place rather than copied into the window cache.
6. **Predict** in time-boxed batches on one machine (`--device dml` on the AMD
   GPU), retry the errors, then **assemble at that checkpoint's best-F2
   threshold for the city** from its evaluation, never the last run's cutoff.
7. **Upload** into the world tiles (freeze the reviewer first; `upload
   --dry-run` writes them under `<out>/world-tiles` and lists the counts in
   `world-tiles.json`), then force the touched `tile-` jobs, the `city-` jobs
   of the cities in them, their `derived-` jobs, and the world blocks.

## Notable registers (optional)

Some cities publish a register of remarkable trees apart from their
inventory: monumental, heritage, champion or "big old trees" lists. A register
is where a tree's proper name (`tree_name`) and why it matters
(`significance`, `significance_source`) come from, and those trees glow on the
map. It is worth a look while surveying the portal, but a city ships without
one; Milan (`itmil/milan_monumental_trees.py`, a national register) and Boston
(`usbos/treeboston_big_old_trees.py`, a volunteer sheet) are the two patterns.

A tree on Wikipedia's list of individual trees needs nothing here: the world
tiles name it, or add it, in any city (docs/WORLD_TILES.md, "Notable trees").

**A city's register is metadata, not a source of trees.** Its points are map pins,
not a survey: three of Milan's 13 sit within 2 m of a *different* tree. So:

- **Link, never grid-match.** The ingest links each row to one inventory row
  through `shared/notable.py` (same genus, within 30 m, trunk within 30% when
  both are measured), reading the inventory through the municipal ingest's own
  reader so the linked id exists in the build. It emits that id as
  `linked_tree_id`; `tree_dedup` puts the row in that tree's cluster and
  nowhere else.
- **An unlinked row is dropped** (`notable_table`). A monument the inventory
  does not hold, or holds too far away to trust, is not added at the
  register's point. A person who has identified the tree can pin it in the
  ingest (Milan's `REVIEWED_LINKS`), or name it from the reviewer's *Name a
  tree directly* form with no code change.
- **A register is the only ingest that fills `tree_name`** (an approved
  report is the other path), with `proper_names=True` on
  `enforce_tree_schema`. A register with no names (Boston's) still lends
  `significance`. Quote the source's own words and link the tree's page.

Wiring:

1. `{slug}_{register}.py` in the city directory, emitting `data_source =
   "NOTABLE_{CODE}"`.
2. `NOTABLE_DATA_SOURCES` in `shared/ingest.py`: `"{code}": "NOTABLE_{CODE}"`.
3. The enum value in `{code}_source`, and a `root partial datasource ...
   extends tree_partition` that re-binds `significance: ?raw_significance`,
   `significance_source: ?raw_significance_source` and `linked_tree_id:
   ?raw_linked_tree_id`, with `complete where ... = 'NOTABLE_{CODE}'`. No
   `@source_kept` guard and no freshness probe unless the register has one;
   copy the Milan or Boston block.
4. Run the offline tests: `test_notable_ingest.py` checks every register's
   label and links, `test_data_sources.py` the partition.
5. Check the licence. A register with none stated (Boston's sheet) needs the
   user's say-so before it publishes.

A register on an existing city is a new source: after merge and Cloud Sync,
force the city's target (docs/DATA_PIPELINE.md, "Rebuilding"), then the world
blocks, and check the city's `notable` file in the manifest with a
cache-busted read.

## Species rules an ingest must respect

- `species` is the join key into one city-agnostic enrichment table, so it
  must be the accepted binomial. `sanitize_species` (inside
  `enforce_tree_schema`) truncates to species rank, folds `SPECIES_SYNONYMS`
  and `SPECIES_MISSPELLINGS`, emits ASCII `x` for a hybrid, and turns
  non-taxa into sentinels (`Unknown`, `Palm`, `Shrub`, `Cactus`, `Dead`),
  never null.
- Never curate the synonym or misspelling maps by eye or by tree count:
  `tools/species_audit.py` checks every near pair against Kew's WCVP. A name merely
  misapplied in the trade is not a synonym. Audit a new city **before** its
  first publish: write the ingest's stream to a local parquet and pass it with
  `--parquet`, so its spellings are paired against every published city's.
- A sentinel or a chimera (a real genus welded to another species' epithet)
  is never enriched; the exclusion and purge lists derive from
  `SPECIES_SENTINELS` and `CHIMERA_SPECIES`.
- The enrichment job runs daily from `main`, so a change to the shape of
  the published table is not done until it merges.

## Data versioning

`data_version` in `data/raw/core.preql` and `TREE_DATA_VERSION` /
`LANDMARK_DATA_VERSION` in `src/src/workers/parquetUrls.ts` move together.
Bump only for a change that breaks an existing reader (a type change, a
removed column). Additive columns stay on the current version, because a bump
re-materialises every parquet, including the LLM-backed enrichment table.
Refresh before you deploy either way.

## After adding a city

```bash
cd data/raw && uv run --no-project --with pytest --with pyarrow --with "pytrilogy>=0.3.554" --with "duckdb>=2" --with requests python -m pytest tests -q
cd data/raw && uv run tools/sync_app_models.py --check                          # tree_info.preql reads the new city
cd data && trilogy refresh --dry-run raw/{code}/{slug}_tree_info.preql        # one asset
cd data && trilogy refresh --dry-run osm_staging/{code}_osm_staging.preql     # one asset
cd data/raw && uv run tree_enrichment_probe.py                                # lists species needing enrichment
```

To build the city in the cloud before the PR merges, push it as a throwaway
job rather than syncing the branch. The worker executes the bundle as a
directory, so exclude every other city and every root model the city does
not import. Keep `raw/enrichment/` apart from its tests: `shared/ingest.py`
imports `enrichment._common_name_style`, and without it an ingest fails with
`No module named 'enrichment'`. On Windows write `--exclude=pattern`, since
click expands a bare glob into file names:

```bash
trilogy cloud --org trilogy-data jobs push --source data --config adhoc.toml \
    --name adhoc-city-{code} --operation refresh --memory-mb 2048 \
    --secret-env GOOGLE_HMAC_KEY --secret-env GOOGLE_HMAC_SECRET \
    --exclude "raw/tests/*" --exclude "raw/enrichment/tests/*" --exclude "raw/tools/*" \
    --exclude "osm_staging/*" --exclude "landmark_staging/*" \
    --exclude "raw/{every other city}/*" \
    --exclude raw/tree_info.preql --exclude raw/landmark_info.preql
trilogy cloud --org trilogy-data jobs run adhoc-city-{code} --wait --logs
trilogy cloud --org trilogy-data jobs delete adhoc-city-{code}
```

**Publish a new city's tree and landmark parquets before the PR merges.**
`full_tree_publish.preql` and `full_landmark_publish.preql` list every city's
file, and a listed file that does not exist fails the whole rollup, not just
the new city. A local build writes straight to the bucket:

```bash
cd data && trilogy refresh raw/{code}/{slug}_tree_info.preql
cd data && trilogy refresh raw/{code}/{slug}_landmarks.preql -f {slug}_landmark_info
```

Then the city's predictions and browser projection, which read the parquet
the first command published (`city_derived.preql`; its `derived-{code}` job
runs after the city job on the same cron):

```bash
cd data && trilogy refresh raw/{code}/{slug}_tree_derived.preql
```

`tools/sync_city_derived.py` writes that file (its probe is the shared
`raw/derived_probe.py`, called with the city's code), the job and its
[dependencies] entry; `new_city.py` runs it.

A new column does not make a parquet stale. Force each city with
`trilogy refresh raw/{code}/{slug}_tree_info.preql -f {slug}_tree_info`, San
Francisco first (it heads the rollup's file list), then run
`urban-tree-full`. A just-added city stays broken in a deploy until its first
refresh has published; `parquetSchema.test.ts` treats the 404 as a pass, so
a green build does not prove the parquet exists.
