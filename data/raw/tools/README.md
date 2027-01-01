# Workstation tools

Scripts a person runs by hand. Nothing here is named in a `file` clause or
imported by a runtime script, so the whole directory is excluded from the
workspace bundle `trilogy cloud sync` ships (`[cloud] exclude` in
`data/trilogy.toml`, kept honest by
`tests/test_cloud_jobs.py::test_excluded_files_are_not_reachable`).

Run them from `data/raw`, which is what each one's paths and `uv run`
invocation assume:

| tool | what it does |
|------|--------------|
| `new_city.py` | writes the mechanical registry edits a new city needs, from one spec. `--dry-run` first. See `EXTENDING.md`. |
| `fetch_boundary.py` | downloads a city's boundary (Census TIGER in the US, an OpenStreetMap administrative relation elsewhere) into `boundaries/{code}.json` and prints its `CITY_TERRITORY` envelope. The file makes the town's territory a polygon; see "Register the code" in `EXTENDING.md`. |
| `sync_osm_territory.py` | writes each city's territory (rectangles; a polygon town's envelope) into its model's OSM `where`. Run after editing `CITY_TERRITORY` or adding a boundary. |
| `publish_boundaries.py` | uploads `boundaries/*.json` as one content-hashed parquet per country, a row group per city, and names them in `shared/boundary.py`; a worker reads its own city's row group, never the files. Only countries that changed are uploaded. Run with `--publish` after adding or editing a boundary. |
| `osm_dedup_validation.py` | measures a city's mutual-nearest-neighbour rate per distance band, which is what its `DEDUP_CELL_METRES` row is calibrated from. Never copy a cell size from another city. |
| `sync_app_models.py` | writes `tree_info.preql`, the app's tree model the resolver plans dashboards and chat against: one root partial datasource per city's published parquet, from that city's published target, plus the rollup. No city build model, merge or watermark. `new_city.py` runs it; `--check` is what `test_app_models.py` asserts. |
| `sync_canopy.py` | writes the LIDAR staging models (`canopy_staging/lidar/`, `{code}_lidar_segment_staging.preql`, `{code}_canopy_staging.preql`) and their hand-fired jobs from the registries in `shared/canopy.py`. Run after adding a survey or an owner; `test_tree_height.py` fails while it would write anything. See `docs/TREE_HEIGHT.md`. |
| `dedup_cells.py` | renders `DEDUP_CELL_METRES` into `tree_dedup.preql` as an inline `VALUES` table. `--check` is what `test_dedup_cells.py` asserts. |
| `stage_bengaluru_census.py` | stages a hand-downloaded release of Bengaluru's tree census (`staging/inblr_census_staging.parquet`), the only copy its ingest reads, because data.opencity.in shows scripts a browser challenge. Reports without `--publish`. |
| `stage_pune_census.py` | the same for Pune's 2019 census: a folder of its 17 hand-downloaded CSV parts to `staging/inpnq_census_staging.parquet`. `--trees` writes the ingest's output for `species_audit.py` and `osm_dedup_validation.py`. |
| `species_audit.py` | finds published names within two edits of each other and adjudicates each pair against Kew's WCVP (the published `wcvp_names` parquet, or `--wcvp wcvp.zip`). `--map` emits entries for `SPECIES_SYNONYMS` / `SPECIES_MISSPELLINGS`. Never curate those by eye. |
| `portal_cadence.py` | records every freshness probe's watermark in `portal_cadence.json` and derives each portal's real publishing interval, compared against the cron in `trilogy.toml`. |
| `crown_allometry_fit.py` | refits the genus-level crown-width model on Tallo and rewrites `crown_width_coefficients.csv`, whose division and global rows are the model's fallbacks. The age and height models are fitted on every build, by `allometry_fits.preql` and `height_fits.preql`. |
| `published_columns.py` | lists the cities whose published tree parquet does not carry a column yet. A target may gate on a new stored column only when this reports all of them (a target's `where` runs on every read). |
| `fairfax_source_bundle.py` | builds the Fairfax County source bundle the imagery pilot reads (`docs/FAIRFAX_TREE_DATA_HANDOFF.md`): the county boundary, and Arlington / Falls Church through their USARC / USFCH ingests plus Alexandria's notable trees as calibration, with raw snapshots, a manifest and `source-audit.md`. `--out` must be a new directory. |

The enrichment table's two hand tools are not here -- they live beside the
package they edit, as `enrichment/admin/` (the form `server.py` and the
command line `cli.py` over one `backend.py`) and
`enrichment/backfill.py` -- and they are excluded from the bundle for the
same reason.
