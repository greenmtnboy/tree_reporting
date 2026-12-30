# Aerial tree predictions

This project runs point and bulk inference with selected tree checkpoints and exports tile bundles for the [satellite reviewer](../reviewer/README.md). The model architecture, decoder, training recipes, and annotation studio are maintained in [arborary-world/models](https://github.com/arborary-world/models).

From this directory, run `uv sync --locked --group imagery --group train` using a GitHub identity with read access to the models repository. The runtime revision is pinned in `pyproject.toml` and `uv.lock`. When adopting a new runtime, update the revision, run `uv lock`, and run the prediction tests. Select a model independently by its immutable release ID.

- Point prediction: `uv run --group imagery --group train python -m tree_predictions.point_predict --help`.
- Regional coverage, prediction and assembly: `uv run --group imagery --group train python -m tree_predictions.bulk_predict --help`. See [prediction masks](prediction_masks/README.md) and the [city runbook](../EXTENDING.md).
- A run's tile records are parquet parts under `<out>/tiles` (`tree_predictions/tile_store.py`): query them with DuckDB as `<out>/tiles/*.detections.parquet`. A run started before parts holds one JSON per tile, which every step still reads; `bulk_predict compact --out <out> --delete` rewrites it ~30x smaller.
- Run imagery inventory (the scenes, flight dates and resolutions behind each `imagery_version`; `upload` writes and publishes it before the tiles, `--recover` rebuilds one for a run predicted before inventories): `uv run --group imagery --group train python -m tree_predictions.bulk_predict inventory --help`. See [aerial coverage](../docs/AERIAL_COVERAGE.md).
- Dutch orthophoto sheets (PDOK Luchtfoto, CC BY 4.0) as a local imagery catalog for `bulk_predict plan --imagery`: `uv run --group imagery python -m tree_predictions.pdok_sheets --help`.
- Reviewer bundle export: `uv run --group imagery python -m tree_predictions.tile_bundle_export --help`.
- Tests: `uv run --group imagery --group train python -m pytest tests`.

The public prediction CI exercises the last public runtime when a private repository credential is unavailable. Set the Actions secret `MODELS_READ_TOKEN` to a read-only token for `arborary-world/models` to test the pinned version in reporting CI.

The existing `urban_tree_ml` module paths for all three commands are also supported. Keep existing checkpoints, evaluation outputs, and bulk prediction sets under `imagery_model/artifacts/`. Start the training curator from the models checkout using the same artifact directory.

## Experimental sparse classification

For a bulk plan made with a run checkpoint and the default 64 px margin, add
`--sparse-classification` to `predict`. Use a separate output directory with a
copy of the same `plan.json` to compare against a dense run. Completed tiles
are skipped on resume, so switching the flag midway would mix the two modes.

```sh
uv run --group imagery --group train --group directml python -m tree_predictions.bulk_predict predict \
  --out artifacts/bulk/nl-sparse --year 2025 --device dml --sparse-classification
```

This prototype supports DirectML run checkpoints with 512 px chips, stride 2
and a 5-cell peak kernel. Releases use their own decoder. Dense prediction
remains the default. The first sparse run exports a separate FP32 ONNX graph.

Centers, crowns and trunk diameters still use every cell. The sparse graph
classifies 1,024 candidate positions per window, including near ties.
The normal block decoder resolves peaks across window seams. If the candidate
list fills above the score floor, the batch runs again densely. If a retained
peak lacks a classification, the whole block runs again densely. Both retries
are logged to stderr. Class confidences can round differently in the output
Parquet, and nearly tied classes can change order.

## Install and select a release

The models project publishes a manifest and inference weights to the private GCS registry. From this directory, use Google application default credentials with read access to the archive, then run:

```sh
uv run --group imagery urban-tree-release fetch "$RELEASE" --cache artifacts/releases
uv run --group imagery --group train python -m tree_predictions.point_predict --release "$RELEASE" --point 39.2904,-76.6122 --out artifacts/point-result
```

Bulk `plan` accepts the same `--release` option. On each prediction worker, fetch the release before running `predict` on the plan. The plan pins the SHA-256 of the manifest, which includes the weights digest. A worker refuses to resume with a different manifest. An installed release also appears in the satellite reviewer's model list for point predictions. Exporting historical evaluation cohorts still requires those evaluation outputs.

Existing `--run` commands keep their historical city configuration when the complete run is available, and use the installed release on a release-only host. Each release carries the canonical validation operating threshold. The explicit `--release` option requires an installed release. The default checkpoint selection policy is unchanged. Model promotion and the operating threshold remain decisions for reporting.

The [inference contract](https://github.com/arborary-world/models/blob/main/imagery_model/MODEL_RELEASES.md) defines pixel coordinates, units, band order and taxonomy fields.
