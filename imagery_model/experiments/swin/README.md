# FP32 window attention on DirectX 12

The optional bulk prediction backend replaces the attention core in all 24 Swin-Small blocks with
[a compute shader](../../native/swin/attention.hlsl). It uses the same weights and sparse prediction
heads as the standard DirectML run. The benchmark reads imagery without
writing prediction partitions. The bulk command writes its usual Parquet output.

Each workgroup handles one 7x7 window and one head. The 64 threads load keys
and values into shared memory. Then 49 threads each evaluate one query,
including relative position bias, the shifted-window boundary mask, softmax
and the weighted sum. The attention matrix stays local to the shader. The
[partitioner](../../src/tree_predictions/swin_partition.py) splits the exported graph after each QKV projection
and resumes before the output projection. The [runner](../../native/swin/runner.cpp) shares one
D3D12 queue with the 25 DirectML sessions and reuses GPU buffers between them.

## Reproduce

Use 64-bit Windows, Visual Studio 2022 with the C++ tools and a Windows 10
SDK with DXC and DirectML headers. The benchmark was tested with SDK
10.0.22000.0, Python 3.13 and the locked onnxruntime-directml 1.24.4. It uses
adapter 0 for the benchmark and the English Windows GPU engine performance counters. From
`imagery_model` in PowerShell, set `$plan` to a local 2025 PDOK bulk plan
with a v7 Swin-Small run checkpoint, explicit imagery source, 64 px margin
and complete 3x3 blocks.

```powershell
./native/swin/build.ps1
uv run --locked --group imagery --group train --group directml python experiments/swin/benchmark.py `
    --artifacts artifacts --plan $plan --year 2025 --work artifacts/swin --blocks 11 --repeat 2
```

The build downloads six pinned ONNX Runtime headers from Microsoft and
checks their SHA-256 digests. Pass `-Headers` to use a directory with those
headers already present. The work directory holds the DLL, compiled shader,
exported graph and `swin-results.json`. Use a separate work directory per
experiment. Run one benchmark at a time and use trusted local model files.

The 25 partitions are temporary and private to each process.
The benchmark reads the imagery once, warms each mode three times, and runs
the same in-memory blocks through the normal production decoder. It reverses
mode and block order on alternate passes. Each block has two batches of eight
512 px windows. The shader handles four at a time, including the padded
tail of a partial block in bulk prediction. The benchmark selects only
complete blocks and fails on a dense retry to keep the three workloads
comparable. Each pair in `inference_ms` is elapsed time followed by GPU
engine running time in milliseconds. `elapsed_ms` includes window preparation,
model execution, stitching and decoding. It excludes loading imagery, model
startup, Parquet output and assembly. `diff` compares decoded trees by tile
and output position. It reports unmatched trees separately and compares the
remaining trees for changes in scores, sizes, rankings and threshold decisions.

## Amsterdam benchmark

RX 6800 XT, v7 checkpoint digest prefix `7ebbc3e7d1fe`, 99 PDOK tiles, two
passes and 44 measured batches per mode. Times are arithmetic means. A
separate GPU workload was active, so elapsed times are indicative.

| Mode | GPU ms per batch | Elapsed ms per batch | Elapsed ms per 3x3 block |
| --- | ---: | ---: | ---: |
| Standard sparse | 248.2 | 344.9 | 789.2 |
| Fixed batch of eight, one CPU inference thread | 243.2 | 308.2 | 712.8 |
| Two four-window shader calls | 188.1 | 251.6 | 603.7 |

All three modes returned 11,183 trees at a score floor of 0.1. In both passes
the shader moved one tree by one output cell (0.6 m). Its score was about
0.217246 in both modes. Its genus and first species stayed the same, crown
diameter changed from 6.757 to 6.825 m and trunk diameter from 12.97 to
12.54 inches. The 11,182 exact position matches had identical genus and
top-five species IDs, with no crossings of the 0.13 publication threshold.

## Production behavior

The four-window configuration used about 3.8 GiB of dedicated GPU memory
on this adapter. The original eight-window design used about 7 GiB.
The native runner checks the adapter's DXGI process budget at startup
(6 GiB headroom) and before each dispatch (512 MiB headroom). This is
a pressure check. It does not reserve memory. A shared device may slow
down under other workloads. Avoid multiple prediction processes per GPU.

The production path shares one native runner across workers. The backend
lock covers the dispatch and copying results out of reusable buffers.
Skipped windows stay skipped. A final group of one to three windows is
zero-padded and the extra rows are discarded before the sparse decoder.
Native errors or non-finite outputs release the runner and trigger standard
sparse inference for the entire affected batch. The existing dense fallback
still handles an overflowing candidate list or a missing classification.
For a direct rollback, omit `--swin-attention DIR` and use
`--sparse-classification`.

On the 99-tile comparison, a cold invocation of the bulk CLI took 19.6 s
with the shader and 18.8 s with standard sparse inference, including startup.
A separate 21-tile partial-block check produced identical positions and
species rankings for all 2,057 detections. Timings depend on the number of
blocks over which model setup is amortized.


## Bulk CLI comparison

We also ran the production command on 324 Amsterdam tiles from the same
local PDOK imagery, with three workers. Each invocation included loading
the checkpoint, opening sessions, reading imagery and writing Parquet.
Both modes used a previously exported ONNX graph. The first pair ran
standard sparse first, then the shader. The second pair reversed the order.

| Mode | First pair | Second pair | Mean |
| --- | ---: | ---: | ---: |
| Standard sparse | 41.6 s | 34.6 s | 38.1 s |
| Swin attention | 24.8 s | 33.7 s | 29.2 s |

The GPU was shared. These timings do not establish a countrywide speedup.
Each mode repeated its own results exactly after sorting. Both modes wrote
33,927 detections, including 29,041 at or above the 0.13 threshold. The
same single tree moved. Across the 33,926 positions in common, all genus
and top-five species rankings matched. 127 rows differed in rounding,
with score and confidence differences of at most 0.0001 and two crown
diameters differing by 0.01 m.

At the shifted center, standard sparse inference scored neighboring cells
0.217245847 and 0.217245921. The shader scored both 0.217245877. The
normal decoder resolved the tie by picking the other cell. The published
score rounds to 0.2172 in either case.
