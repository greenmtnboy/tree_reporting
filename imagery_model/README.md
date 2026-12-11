# Aerial tree predictions

This project runs point and bulk inference with selected tree checkpoints and exports tile bundles for the [satellite reviewer](../reviewer/README.md). The model architecture, decoder, training recipes, and annotation studio are maintained in [arborary-world/models](https://github.com/arborary-world/models).

From this directory, run `uv sync --locked --group imagery --group train` using a GitHub identity with read access to the models repository. The runtime revision is pinned in `pyproject.toml` and `uv.lock`. When adopting a new runtime, update the revision, run `uv lock`, and run the prediction tests. The checkpoint used for inference is selected independently via the run ID.

- Point prediction: `uv run --group imagery --group train python -m tree_predictions.point_predict --help`.
- Regional coverage, prediction and assembly: `uv run --group imagery --group train python -m tree_predictions.bulk_predict --help`. See [prediction masks](prediction_masks/README.md) and the [city runbook](../EXTENDING.md).
- Reviewer bundle export: `uv run --group imagery python -m tree_predictions.tile_bundle_export --help`.
- Tests: `uv run --group imagery --group train python -m pytest tests`.

The public prediction CI exercises the last public runtime when a private repository credential is unavailable. Set the Actions secret `MODELS_READ_TOKEN` to a read-only token for `arborary-world/models` to test the pinned version in reporting CI.

The existing `urban_tree_ml` module paths for all three commands are also supported. Keep existing checkpoints, evaluation outputs, and bulk prediction sets under `imagery_model/artifacts/`. Start the training curator from the models checkout using the same artifact directory.
