# Aerial coverage

Where we have trees read from aerial imagery, and what imagery: one dataset
for the website's globe and for anyone asking what a predicted tree was seen
on.

    gs://trilogy_public_models/duckdb/imagery/aerial_coverage_v1.parquet
    gs://trilogy_public_models/arborary/website/v1/aerial_coverage.geojson

The `publish-aerial-coverage` job (`world/publish_aerial_coverage.py`) checks
daily at 07:30 UTC and writes both only when an input moved (see Freshness). The GeoJSON holds the same rows as the parquet, each
drawn as a box.

## A row

One row per **label status, model run and imagery version**:

| column | meaning |
|---|---|
| `label_status` | `predicted`: a bulk run, unreviewed (the `PREDICTED_{code}` trees); `reviewed`: a detection a person accepted (`SATELLITE_{code}`) |
| `run_id`, `model_code` | the model that drew the trees; `model_code` is the four hex digits every prediction id of the run carries (`pred-{model_code}{imagery}-...`) |
| `model_release_sha256` | the immutable release, for runs made from one |
| `cities` | the city whose run it was (a run covers ground: the trees publish in whichever city holds them) |
| `imagery_version` | `{provider}{year}-{digest of the scene ids}`, the key on every staged row |
| `provider`, `imagery_year` | who the scenes are from: `naip` (USDA NAIP, public domain), `pdok` (Beeldmateriaal Nederland, CC BY 4.0) or a hand-replaced scene's own (`dcgis`: DC GIS Ortho 2023, 8 cm, CC BY 4.0, where NAIP 2023 was white fill and in the May 2023 splice; `run_inventory.KNOWN_SOURCES`), joined with `+` when a mosaic mixes them; and the version's year |
| `acquisition_start`, `acquisition_end` | the flight dates of the scenes |
| `source_item_ids` | the scenes: NAIP quarter-quads (`md_m_3807708_se_18_030_20230901_...`) or PDOK sheets (`2025_102000_490000`) |
| `source_resolution_cm_min`, `_max` | the photography's own ground sample distance; a mosaic across a state line can mix two (Maryland's 30 cm and Virginia's 60 cm around DC) |
| `model_resolution_cm` | the grid the model read it at (every run so far: 30 cm, resampled bilinearly) |
| `attribution`, `licence` | what a map showing the imagery owes |
| `trees` | staged predictions (before an inventory tree absorbs any) or reviewed detections |
| `plan_tiles` | the run's 153.6 m plan tiles predicted on this mosaic |
| `west`, `south`, `east`, `north` | the box of those plan tiles; `bounds_source = 'imagery_tiles'` |
| `detection_*` | the box of the trees themselves |
| `run_names` | the run directories (`imagery_model/artifacts/bulk/...`) that predicted on it |

A mosaic is the set of scenes one plan tile was read from, so a row is a few
kilometres across at most: the globe sees the patchwork of flights, not one
box per city.

## Where it comes from

The staged rows carry the key, but an imagery version is a digest and cannot
be read back into scenes. So **a run publishes its own inventory first**:

1. `bulk_predict predict` keeps each tile's mosaic sources in its tile record
   (`imagery.sources`: scene id and flight date).
2. `bulk_predict upload` writes `<out>/imagery_inventory.parquet`
   (`run_inventory.py`: one row per `(run_id, imagery_version)` of the plan
   tiles `assemble` covered) and copies it to
   `staging/imagery_inventory/{run directory}.parquet` **before** the run's
   world tiles. A staged row is never published without the scenes behind it.
3. The job lists `staging/` and joins the inventories to the staged tiles and
   the reviewer's satellite export on `(run_id, imagery_version)`. When run
   directories share a key (a county predicted in batches) they fold into one
   row. An inventory whose run no staged row names any more is not coverage:
   a later run replaced that ground.

A key no inventory names still publishes, with what the version itself says
(provider, year), its trees' box (`bounds_source = 'detections'`) and no
scenes. The job logs how many such keys there are.

## Inventorying a run made before inventories existed

Tile records written before this change hold only the version. Use
`inventory --recover` to find the scenes again: from the window cache's
mosaic manifests (`artifacts/point-tiles/`) when they are on the machine,
else by searching the catalog over one of the version's tiles (NAIP on the
Planetary Computer, or the run's local PDOK catalog) for the set of scenes
whose digest is the version's:

    uv run --group imagery --group train python -m tree_predictions.bulk_predict \
      inventory --out artifacts/bulk/usbal-v3 --recover --upload

A version neither source finds is refused, or left out with
`--allow-missing`. A run predicted against a private artifacts root (DC's
May 2023 splice, `artifacts-splice-uswas-may2023`) finds its scenes in that
root's cache: pass it as `--artifacts`. A PDOK run needs its `catalog.json` (`pdok_sheets`) on the
machine.

## Freshness

The inputs move only when someone runs `bulk_predict upload` (tiles,
inventories) or the reviewer publishes (the export). Before reading a row,
the job lists all of them and hashes their pinned names and generations,
plus `OUTPUT_VERSION`, into an **inputs key**. The parquet keeps the
key in its footer metadata (`inputs_key`, readable with DuckDB's
`parquet_kv_metadata`), and the GeoJSON keeps it as a top-level
`inputs_key`. When both live files carry the candidate's key, the run stops
after the listings. A re-uploaded tile, a new or withdrawn run, a new reviewed
detection gives a new key and a rebuild. The publisher's code is not in the
key, so a refactor that publishes the same rows republishes nothing. A change
that alters the rows bumps `OUTPUT_VERSION` in the same commit, or is followed
by one run with `--rebuild`.

The parquet is uploaded before the GeoJSON. If a run fails between the two,
the GeoJSON keeps the old key, so the next run rebuilds both.

## Guards

The job refuses:

- a candidate with no rows;
- a row with no provider or year, or with an inverted box;
- a candidate holding under three quarters of the live file's trees. Pass
  `--force` when a run was withdrawn on purpose.

Both uploads are conditional on the generation the run read.
