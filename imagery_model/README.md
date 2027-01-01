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

## Local imagery reads

Bulk prediction reads the border of a block from the surrounding sheets.
With the usual 64 px margin, it requests 64 px strips and 64 x 64 px
corners on the original tile grid. When reading all bands of a warped
dataset could change the resampling, it crops the full tile instead.
The assembled four-band image occupies 10.6 MiB for a 3 x 3 block, down
from a 25 MiB backing array. Downloaded tiles still enter the disk cache
at full size.

A sheet is opened for each read and closed after it. Keeping up to four
readers open per thread fetched blocks faster on their own but halved a
whole run's speed: over the same 3,600 Amsterdam tiles on 2025 PDOK imagery
(2026-12-31, two passes in opposite orders), 109 and 97 seconds with the
readers kept against 55 and 54 without, on about twice the CPU time and
5 GB of memory instead of 2. Time a whole `predict` run before changing how
imagery is read.

Two passes over the same 64 blocks of 2025 Dutch PDOK imagery reduced
elapsed time per block from 345 to 226 ms and from 386 to 227 ms. Each
pass used six concurrent fetches, eight read threads and four groups of
16 consecutive blocks, alternating which version ran first. Timings are
the total fetch time divided by the block count on a busy workstation.
All pixels, coverage fractions and source manifests matched. Inference
and output writes were excluded, and the readers were still kept open.

### Sharing borders between local blocks

Local prefetch keeps up to 64 MiB of read-only strips across all workers.
Each tile at the edge of a block contributes the sides that another block
can request. A corner can come from either adjoining strip. Reuse requires
the same source ids and paths in mosaic order, CRS, exact tile origin,
pixel grid and band order. A miss follows the normal read path. The cache
is cleared at the end of the run and never stores remote sources.

The prototype compared six groups of consecutive blocks from the Dutch
2025 PDOK plan against #434. Each group started with an empty border cache.
The comparison alternated which version ran first, with six concurrent
fetches and eight read threads. Times are elapsed milliseconds per block.

| Sample | #434 | Shared borders | Border reads avoided |
| --- | ---: | ---: | ---: |
| Four groups of 16 blocks | 244 | 208 | 273 of 1,024 |
| Two groups of 32 blocks | 367 | 292 | 293 of 1,024 |

All 128 input images, coverage fractions, source manifests and city
assignments matched. Workstation load varied across groups. The combined
fetch stage used 12% less CPU time and 18% less elapsed time. These timings
exclude model inference and output writes.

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

The center head scores every cell. The sparse graph gathers 1,024 candidate
patches per window, including near ties. Genus, species, trunk diameter and
crown width share these patches. The block decoder resolves peaks across
window seams before looking up their sizes and rankings. A full 3 x 3 tile block
normalizes each source pixel once and shares it across overlapping windows.
When some windows can be skipped, only the needed windows are normalized.

If all 1,024 slots in any window score at or above the score floor, the batch
runs again densely. If a retained peak lacks a classification, the whole block
runs again densely. Both retries are logged to stderr. Compared with dense
inference, sizes and class confidences can round differently, and nearly
tied classes can change order. The first run after upgrading exports a
new `sparse-v2` graph because the size maps now use the candidate layout.

On Windows, every `bulk_predict` step opts itself out of power throttling.
Windows 11 can otherwise confine a run with no visible window to the
efficiency cores, where decoding imagery holds up the GPU. A country-wide run
on an i5-13400F and RX 6800 XT went from 3-5 to 13-15 tiles/s.

### Fused Swin attention on Windows

For the four-band Swin-Small run checkpoint, you can also replace window
attention in all 24 transformer blocks with a DirectX 12 compute shader.
`--swin-attention DIR` implies sparse classification and keeps FP32 weights
and arithmetic. It uses the same geometry requirements as the sparse flag.
Dense inference remains the default.

In 64-bit PowerShell from `imagery_model`, build once with Visual Studio 2022
C++ tools and the Windows SDK, then run against a fresh copy of the plan.

```powershell
./native/swin/build.ps1
uv run --locked --group imagery --group train --group directml python -m tree_predictions.bulk_predict predict `
    --out artifacts/bulk/nl-swin --year 2025 --device dml --swin-attention artifacts/swin --swin-native-blocks
```

`--swin-native-blocks` runs all 24 transformer blocks in four native stages.
It includes grid attention and fused MLPs automatically. Rebuild the library
to include the QKV and normalization shaders and to prepare the next
four windows while the GPU processes the first four. Older DLLs keep
the original input timing. The GPU must support wave
operations with at least 32 lanes. Unsupported hardware falls back to
standard sparse DirectML.

To compare individual optimizations, omit `--swin-native-blocks`.

Add `--swin-mlp` alongside `--swin-attention DIR` to fuse the two feed-forward
projections in each block. This uses the original FP32 weights with an
approximation to GELU. Rebuild to include both MLP shaders. Omit
`--swin-mlp` to keep the feed-forward layers in DirectML.

Add `--swin-grid-attention` to skip matrix multiplications on the padding
around 7x7 attention windows. Rebuild with `./native/swin/build.ps1`
to include `grid.dxil`. The flag works with or without `--swin-mlp`. To
run both optimizations, use
`--swin-attention artifacts/swin --swin-mlp --swin-grid-attention`. Omit the grid flag to
restore the original window layout.

Only pass a trusted build directory. It contains executable code. Rebuild
after changes to the native runner or shader. This path uses the locked
onnxruntime-directml 1.24.4. Missing builds, unsupported plans and incompatible
graph layouts fail at startup. A low GPU memory budget or native execution
failure triggers a logged switch to standard sparse DirectML for the rest
of the invocation. The same plan can resume without the flag.

Different FP32 summation orders can change a close peak or class ranking.
The decoder uses the same thresholds and tie rules throughout. No extra
pass runs for close scores. For comparisons, keep results in separate
directories. See [benchmark results and memory requirements](experiments/swin/README.md).

### Profiling a bulk run

Add `--profile` to the `predict` command above. It prints one line starting
with `predict profile ` followed by JSON on stderr. No per-tile traces or
extra files are written. Use fresh copies of the same plan for comparisons.

| Field | Scope |
| --- | --- |
| `tiles`, `elapsed_s`, `tiles_per_s` | New records by status and successful tiles per second over the predict command, including model setup, cleanup and optional sync. A resumed run excludes previously finished tiles. |
| `loop_s`, `loop_tiles_per_s`, `loop_cpu_s` | Prediction loop through the last Parquet write. CPU seconds sum all process threads and can exceed elapsed time. |
| `gpu_3d_s`, `gpu_3d_pct` | Running time of the busiest Windows 3D engine for this process over the loop, in seconds and as a percentage of loop time. Other processes, copy engines and separate compute engines are excluded. |
| `min_local_headroom_mib` | Smallest remaining DXGI local memory budget sampled before native dispatches. Rebuild the DLL to report it. The runner requires 512 MiB of headroom at dispatch. |
| `onnx_calls` | Serialized ONNX calls including retries. One call can issue multiple native dispatches. |

`stage_s` contains elapsed seconds summed over workers. Stages overlap
and some enclose others. Only observed stages appear.

- `prefetch` measures imagery reads on the fetch pool. `image_wait`
  measures time workers spent waiting for those results.
- `records` includes input preparation, inference, stitching, decoding,
  record construction and any synchronous reads. It includes failed attempts.
- Within `records`, `model_wait` measures time workers spent acquiring the
  ONNX lock. `model` measures the time holding it, including transfers.
  `model_gap` sums the gaps from one lock release to the next acquisition,
  excluding startup and the tail after the last call.
- `write` measures Parquet part writes including the final flush.

A long `model_wait` and short `model_gap` mean workers are already queued
for inference. With long gaps, check `image_wait` before moving more work
to the GPU. Gaps describe the host submission path. The engine counter
measures scheduled time and cannot tell how much shader capacity is free.
Missing GPU readings are `null`, including when no 3D activity was detected.
Compare overall tiles per second and saved outputs to judge a change.

## Install and select a release

The models project publishes a manifest and inference weights to the private GCS registry. From this directory, use Google application default credentials with read access to the archive, then run:

```sh
uv run --group imagery urban-tree-release fetch "$RELEASE" --cache artifacts/releases
uv run --group imagery --group train python -m tree_predictions.point_predict --release "$RELEASE" --point 39.2904,-76.6122 --out artifacts/point-result
```

Bulk `plan` accepts the same `--release` option. On each prediction worker, fetch the release before running `predict` on the plan. The plan pins the SHA-256 of the manifest, which includes the weights digest. A worker refuses to resume with a different manifest. An installed release also appears in the satellite reviewer's model list for point predictions. Exporting historical evaluation cohorts still requires those evaluation outputs.

Existing `--run` commands keep their historical city configuration when the complete run is available, and use the installed release on a release-only host. Each release carries the canonical validation operating threshold. The explicit `--release` option requires an installed release. The default checkpoint selection policy is unchanged. Model promotion and the operating threshold remain decisions for reporting.

The [inference contract](https://github.com/arborary-world/models/blob/main/imagery_model/MODEL_RELEASES.md) defines pixel coordinates, units, band order and taxonomy fields.
