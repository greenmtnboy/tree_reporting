# Prediction masks

Ground the imagery no longer shows: a site cleared or built on since the flight
the predictions were made from. `bulk_predict assemble` and `upload` drop every
staged row inside a mask polygon, whichever run or city it came from, so a
rerun or a new model never brings those rows back. Predictions are staged by
world tile (`docs/WORLD_TILES.md`); for a mask added after a tile was
published, mask that tile's staged file as it stands:

```bash
uv run --group imagery python -m urban_tree_ml.bulk_predict mask --city USWAS --out artifacts/bulk/mask-z11_585_783 \
  --staged https://storage.googleapis.com/trilogy_job_data_us_east1/duckdb/staging/z11_585_783_predicted_staging.parquet
gcloud storage cp artifacts/bulk/mask-z11_585_783/uswas_predicted_staging.parquet \
  gs://trilogy_job_data_us_east1/duckdb/staging/z11_585_783_predicted_staging.parquet
```

Then force that `tile-` job, the `city-` and `derived-` jobs of the cities in
it, and `publish-world-blocks`. The blocks are content-addressed, so only the
cells under the mask change.

Write one GeoJSON file per mask, as a Polygon or MultiPolygon feature. Each
feature's `properties` hold:

| Property | |
|---|---|
| `city` | The city it was drawn for. A mask is ground: it applies to every staged row inside it, whatever this says. |
| `name` | Short label; it appears in `mask.json`. |
| `reason` | Why the ground differs from the imagery. Required. |
| `source` | Where the geometry came from (an OSM way and version, a portal layer). Required. |
| `license` | The geometry's licence, when one applies. |
| `added` | The date the mask was added. |

A mask is for ground that has changed. A model that sees trees where there are
none is a different problem, for the reviewer or the next training round.
