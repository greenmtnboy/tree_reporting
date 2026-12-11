# Local submission reviewer

This localhost-only service lists pending Firestore submissions and uses the
Firebase Admin SDK to approve or reject them.

## Run

Authenticate Application Default Credentials once:

```powershell
gcloud auth application-default login
gcloud auth application-default set-quota-project sf-tree-reporting-prod
```

Then:

```powershell
cd reviewer
pnpm install
pnpm dev
```

Open <http://127.0.0.1:4174>. The server binds only to localhost. Set
`GOOGLE_CLOUD_PROJECT`, `FIREBASE_STORAGE_BUCKET`, `PUBLISHED_BUCKET`, or
`REVIEWER_PORT` to override the defaults.

The reviewer requires a Firestore composite index on `status` ascending and
`submittedAt` ascending, and write access to the public
`sf-tree-reporting-published` bucket. Terraform manages both.

## What approval does

Approving is the single gate between a private upload and public data. It:

1. **Re-encodes each photo** through `sharp` and writes it to the public
   `sf-tree-reporting-published` bucket under `community/photos/`. The client
   already strips EXIF via a canvas re-encode, but the storage rules only check
   `contentType`, so anything speaking the Storage API can upload a JPEG with
   intact GPS tags. Re-encoding here means a published photo carries no EXIF,
   IPTC, or XMP regardless of how it was uploaded.
2. **Creates the `publishedTrees` record** and marks the submission `published`,
   in one transaction.
3. **Rewrites the public export** — `community/published_trees.ndjson` (the rows
   the data pipeline reads) and `community/manifest.json` (the freshness
   timestamp).

Rejected and pending submissions never leave the private `submissions` bucket,
which has `public_access_prevention = "enforced"`.

Submissions whose `city` is not one of the supported city codes are rejected at
approval rather than silently dropped later by the ingest.

`POST /api/republish` rebuilds the export from Firestore without approving
anything — use it for the first run, or if an approval committed but the export
write failed.

## Tree photos (`/photos`)

A check-in photo is private unless the visitor ticks **Submit as a photo of
this tree** in the check-in dialog, which records `photoReview: 'pending'` on
the check-in (the rules allow no other value from the client, and only a
`photoPath` in that user's own `checkins/{uid}/` folder). The check-in counts
immediately; only the photo waits. Publishing checks the folder again, so a
check-in can never make the reviewer publish someone else's upload.

The public counter, `treeCheckinStats/{treeKey}`, moves by one per person per
tree per 20 hours: the rules only accept a bump written alongside a new
check-in and that user's `treeCheckinMarkers/{uid}_{treeKey}` marker, which
cannot move again inside the window. It holds a count and nothing about when.

There is no unpublish route yet: taking a published photo down means removing
its URL from `treePhotos/{treeKey}` and deleting the object in the public
bucket by hand.

`/photos` lists pending ones. **Publish** re-encodes the photo through `sharp`
exactly as submission photos are (no EXIF, IPTC or XMP), writes it to
`community/tree_photos/{tree}/{checkin}.jpg` in the public bucket, and in one
transaction prepends its URL to `treePhotos/{treeKey}` (newest first, the last
12 kept, plus a running count) and marks the check-in `published`. The tree
card reads `treePhotos` directly, like the check-in counter, so this works for
every source's trees with no pipeline change. **Reject** marks it `rejected`;
the file stays private. Report photos are never published.

## Tree reports (`/modifications`)

The mobile check-in dialog lets someone standing within 50 m of a mapped tree
say one of two things about it besides "I'm here": **the tree is gone**
(removed, a stump, or never there), or **suggest a fix** (a dragged-pin
position and/or a corrected species or DBH, and/or a notable tree's name, why
it is notable and a source). Each is a `treeModifications`
document tied to the existing tree id, `pending` until reviewed, rate-limited
the same way submissions are (`modificationRateLimits`). Photos go to the
private `modifications/{uid}/` prefix and are reviewer evidence only; they are
never published.

`/modifications` lists the pending queue with the mapped position, the
proposed one (and the distance between them), and old versus new values.
**Approve** runs `assertModificationPublishable` (known city, proposed
position inside it, an update that changes something), copies the change into
`publishedTreeModifications`, and rewrites the public
`community/tree_modifications.ndjson` plus
`community/tree_modifications_manifest.json` (`latestPublishedAtByCity`, as
for approved trees). Export rows carry only the change: tree id, city, kind,
reason, and the proposed latitude/longitude/species/DBH and
`treeName`/`significance`/`significanceSource`, with null meaning "keep the
source value", plus `clearFields`, the fields to publish blank (a cleared
field never carries a value). A tree can have several approved rows; a consumer
takes the last non-null value per field, and a later `missing` wins.
`POST /api/modifications/republish` rebuilds the export.

**Notable trees** (docs/NAMED_TREES_AND_CROWN_POSITION.md). A proposed name
(≤ 60 characters), blurb (≤ 500) and source (≤ 300, a link or a register's
name; a link must be http or https) show in editable boxes on the report's
card. **Approve** publishes what the boxes hold, so fix a typo or trim a blurb
before approving; a box left blank drops that field from the change rather
than clearing the tree's. A source alone is refused: it needs a name or a blurb
to attribute. Free text from the public reaches the map only this way.

**Name a tree directly**, above the queue, publishes a notable change with no
report behind it (`POST /api/modifications/author`): name a register monument
the ingest could not link, or clear a name, blurb or source a tree shows. Only
the reviewer can clear one; the rules let a report propose text, never remove
it. Use the tree id the map shows. A report keys on the published id, so a
re-cluster that changes a tree's surviving id orphans it.

`data/raw/tree_modification_info.py` reads the export into each city's build
(`tree_dedup.preql`, "Approved corrections"), and the manifest's
`latestPublishedAtByCity` makes the reported city stale, so an approval reaches
the map on that city's next build, then its `derived-{code}` job and the world
blocks. A name or blurb makes the tree notable: it glows, and its card shows
the text.

## Satellite review (`/satellite`)

The second page reviews the imagery model's detections on NAIP aerial tiles
and publishes the accepted ones through a path of their own, shaped like the
photo one. It reads **tile bundles** from `SATELLITE_TILE_DIR` (default:
`reviewer/fixtures/tiles`, which holds one real SF tile and one Boston tile so
the page works on a fresh clone). Bundles are written by the exporter in the
modeling package:

```powershell
cd imagery_model
uv run --group imagery python -m urban_tree_ml.tile_bundle_export `
  --run sf-boston-naip-curation-v5-retrain --cohort validation `
  --chips r000020_c000066 --out ../reviewer/tiles
$env:SATELLITE_TILE_DIR = "$PWD/../reviewer/tiles"; cd ../reviewer; pnpm dev
```

The directory is read recursively, so export each tile set to its own
subdirectory (`--out ../reviewer/tiles/sf-gaps-30cm-v2`) and point one
reviewer at the parent. The page opens on the cities with tiles
(`/satellite#tiles`). `#city/USNYC` lists one city's tiles grouped by set, and
`#tile/<tileId>` opens a tile; all three work as links.

**Model**, above every satellite view, picks a training run from
`imagery_model/artifacts/runs` (complete runs, newest first). The run lives
in the page URL, `/satellite?run=<runId>#city/USBOS`, so a link opens the
same model and two tabs can review two runs; a URL without one gets
`SATELLITE_RUN`, else the newest complete run at startup. A tile id names a
place, imagery and chip, not a run, so two runs exported over the same chips
give two sets holding the same tile ids: every tile request carries the run,
and that run's bundle is the one a tile opens (the newest file otherwise, with
a banner offering to predict the spot with the selected run). **Only this
model's tiles** (on by default) hides the other runs' tiles from the list and
the map. Decisions and the "reviewed" mark belong to the run they were made
on (a v2 accept never attaches to a v12 detection that shares its cell id; it
draws as a reviewed detection from elsewhere instead). **Export a cohort**
under the picker runs `tile_bundle_export` on one of the selected run's
evaluation cohorts into a new set, one export at a time, with progress on the
page. Runs over the same NAIP items share one mosaic, but each names its own
VRT and the workstation usually has only the first run's, so the server
passes `--raster` with a local mosaic over the run's items at its resolution
(or, for a config that lists no items, one cut from the same base mosaic).
A cohort that reads a single NAIP GeoTIFF (NYC's) is refused by the exporter,
whose imagery version needs a mosaic manifest; point-predict those instead.

**Map** (`#map`, or `#map/USNYC`) lays every tile of a city over
OpenStreetMap: a thumbnail of the chip on its exact footprint (the tile is
square in UTM, so it sits slightly rotated), outlined white when untouched,
yellow once it has decisions and green when marked reviewed. Click a tile to
open it (overlapping tiles offer a list); click open ground to fetch NAIP and
predict there. In a tile, clicking a detection or any point opens an
inset of its surroundings at 2× (3×, 4×) the main zoom, which follows WASD
nudges and swaps corners rather than cover the point; <kbd>I</kbd> toggles it.
The map remembers its position for the tab, so returning from
a tile lands where you left. MapLibre loads from jsdelivr and the base map
from tile.openstreetmap.org, so the map view needs network access.

`--min-score 0.1` exports candidates below the run's threshold too, so the
page's confidence slider has something to reveal, and `--threshold` sets where
the slider starts (the run's `confidence_threshold` otherwise).

**Predict at** on the tile list fetches the newest NAIP imagery around any
latitude/longitude, runs the model on it and adds the tile to the list
(`imagery_model/src/tree_predictions/point_predict.py`, about 20 s, one at a
time) with the selected run, writing to a `points-<run>` set. Tiles sit on a
half-tile grid, so nearby points reuse a tile, and they carry current trees
from every city whose envelope they meet. `SATELLITE_THRESHOLD` and
`SATELLITE_MIN_SCORE` (default 0.1) set the slider start and candidate floor
for both point tiles and the export form. `IMAGERY_MODEL_DIR` points at the
checkout whose `artifacts/` holds the runs (a worktree has none). Point tiles ignore the training splits:
publishing from one inside a sealed test block leaks into that block's
evaluation.

**Correcting a satellite tree.** A tree this reviewer published (`sat-…`)
is corrected in place, never stacked. Two satellite rows in one cluster merge
field by field with `max()` in `data/raw/tree_dedup.preql`, so a second row
is not a reliable correction, and its latitude and longitude can come from
different rows. So linking a detection to a satellite tree ("Same tree")
records the link privately and publishes nothing. **Correct** on that tree in
the side panel edits its stored species, measured DBH, traced crown and, for
a crown-centre row, its position (at most 25 m; a linked-trunk row stays on
its trunk). The tree keeps its id; the record gains a revision, `correctedAt`
and a short history, and the public export is rewritten. The publish queue
lists rows already **stacked** on a satellite tree: **Fold** moves what a
person entered onto the target and withdraws the stacked row, and **Withdraw**
only removes it (the record is kept, marked `withdrawnAt`). The manifest's
`latestPublishedAtByCity` advances on a correction or a withdrawal as well as
a publish, so the city's refresh picks either up.

A bundle is the `TilePredictionBundleV1` contract from
`docs/PREDICTION_CURATION_HANDOFF.md`: the chip as a PNG, the tile's affine and
CRS, the run's above-threshold detections with stable ids
(`{chip}:{output_x}:{output_y}`), and the published inventory trees the tile
covers, each with the crown width `tree_predictions_v2.parquet` gives it.
The exporter never emits sealed test-split chips or ground truth.

What the page shows, and what each decision means:

- **Detections** are pink dots at the model's crown centre with a dashed ring
  for the model's own crown-width head (`modelCrownWidthM`). A run without a
  crown head falls back to the DBH-derived estimate (the Tallo genus fit in
  `data/raw/crown_width_coefficients.csv`, applied as `tree_predictions.preql`
  applies it), and the panel shows both. A published tree records the model's
  width as `predictedCrownWidthM`, with `crownWidthMethod` saying which it
  was. **Inventory trees** are blue diamonds at the trunk with a solid ring for
  their published crown prediction. **Reviewed detections from other tiles**
  are orange triangles, so a tree accepted on an overlapping tile is not
  accepted twice. No ring is a measured canopy, and the legend says so.
- **Accept** (Enter) records a new tree at the crown centre (nudge it with WASD or the arrow
  keys; the trunk position of an inventory tree is never moved). The species
  is whatever the reviewer left in the box -- the model's label counts as
  confirmed only because a person kept it, and `speciesSource` records which.
  A measured DBH can be typed; the model's estimate is stored separately and
  the ingest never publishes it as a measurement.
- **Duplicate of** links the detection to an inventory tree within 5 m of it
  (`DUPLICATE_RADIUS_M`; farther trees are not offered, and <kbd>E</kbd> links
  the nearest of them).
- **Crown (human)**: with a detection selected, <kbd>R</kbd> then a click on
  the crown's edge sets the crown radius to that distance from the crown
  centre (a solid green ring; <kbd>Esc</kbd> cancels, **clear** removes it).
  It is stored as `humanCrownWidthM` beside the model's width, exported, and
  preferred by the ingest for `crown_width_m` over the model's crown head,
  since a person traced it on the image. It
  publishes *at that tree's coordinates*, so the shared cluster merge in
  `data/raw/tree_dedup.preql` is guaranteed to absorb it: the municipal values
  win, the satellite species or DBH fills only what the inventory left empty,
  and the satellite id survives in `merged_tree_ids`.
- **Not a tree** and **Uncertain** are statements about this image. They are
  stored, shown, and never published; nothing a reviewer does here can delete
  or edit a canonical tree.
- **Tile reviewed** is coverage for this image and prediction layer, keyed by
  imagery version and run id, independent of the per-detection decisions.

Decisions are private Firestore documents (`satelliteObservations`, keyed by
tile, run and prediction, with a revision for stale-edit conflicts).
**Publish** -- per tile from the tile view, or per observation from the queue
-- creates the `satelliteTrees` record in a transaction and rewrites the public
export `satellite/published_trees.ndjson` plus `satellite/manifest.json`,
whose `latestPublishedAtByCity` is what `data/raw/satellite_update_time.py`
reads so that a publish in one city rebuilds that city's Parquet alone. The
export carries no notes and no actor. `POST /api/satellite/republish` rebuilds
it from Firestore.

`pnpm test` runs the pure logic (bundle contract, observation shaping, export
shape) against the committed fixtures; `pnpm typecheck` covers both pages.

### Freezing confirmed bulk predictions

Bulk predictions (`pred-…`, the `PREDICTED_{code}` partition) are replaced
whole by each model run, ids included. A check-in on a predicted tree, or an
update report about one, confirms that the tree is there, so before a new run
is uploaded `POST /api/satellite/freeze-confirmed` copies every confirmed
prediction into `satelliteTrees` (`reviewer/frozenPredictions.ts`):

- The frozen tree is a satellite tree with `origin: 'bulk-confirmed'`, the card's
  position and name, and its own id (`sat-` + sha1 of the prediction id; the
  prediction keeps its row until the upload, and `tree_id` keys the merge). It
  absorbs whatever later runs predict at the same spot, and it can be corrected
  or withdrawn like any other satellite tree.
- Its check-in counter and published photos move to the new id, and a photo
  approved later follows it there.
- A prediction within 5 m of a published satellite tree is not frozen a second
  time. Its counter moves to that tree, and a withdrawn record keeps the sweep
  idempotent. A tree the reviewer withdrew is never frozen again.
- A "missing" report does not confirm a tree. Machines never freeze one: an
  automated review is regenerable and belongs in the staged parquet.

`GET` on the same path shows what a sweep would do. `bulk_predict upload`
(imagery_model) calls the sweep and refuses to upload when the reviewer is not
running.

## Data refresh

Approval does not trigger a rebuild. The normal scheduled `trilogy refresh raw`
run reads the public export through `data/raw/community_tree_info.py`. Each city
model declares a `complete where city = 'X' and {code}_source = 'COMMUNITY_X'`
partition over that shared ingest, which Trilogy unions with the municipal
source(s) into the city's usual versioned Parquet.

`community_update_time.py` reads `manifest.json` as a freshness input, so a new
approval makes the affected materialization stale on the next scheduled run.
The manifest carries `latestPublishedAtByCity`, and each city's model probes
only its own entry, so approving a tree in Boston rebuilds Boston's Parquet
alone rather than all fourteen.

Trees without an identified species are emitted as `Unknown` because `species`
is a non-null key in the canonical model.

The pipeline reads a **public GCS object rather than Firestore** on purpose:
`firestore.googleapis.com` enforces IAM, not security rules, so a public
`allow read` rule still returns 403 to the unauthenticated pipeline. See
`EXTENDING.md` for the full rationale.
