# FP32 window attention on DirectX 12

This benchmark replaces the attention core in all 24 Swin-Small blocks with
[a compute shader](attention.hlsl). It uses the same weights and sparse prediction
heads as the standard DirectML run. It has no effect on bulk prediction defaults
and writes no prediction partitions.

Each workgroup handles one 7x7 window and one head. The 64 threads load keys
and values into shared memory. Then 49 threads each evaluate one query,
including relative position bias, the shifted-window boundary mask, softmax
and the weighted sum. The attention matrix stays local to the shader. The
[partitioner](partition.py) splits the exported graph after each QKV projection
and resumes before the output projection. The [runner](runner.cpp) shares one
D3D12 queue with the 25 DirectML sessions and reuses GPU buffers between them.

## Reproduce

Use 64-bit Windows, Visual Studio 2022 with the C++ tools and a Windows 10
SDK with DXC and DirectML headers. The benchmark was tested with SDK
10.0.22000.0, Python 3.13 and the locked onnxruntime-directml 1.24.4. It uses
adapter 0 and the English Windows GPU engine performance counters. From
`imagery_model` in PowerShell, set `$plan` to a local 2025 PDOK bulk plan
with a v7 Swin-Small run checkpoint, explicit imagery source, 64 px margin
and complete 3x3 blocks.

```powershell
./experiments/swin/build.ps1
uv run --locked --group imagery --group train --group directml python experiments/swin/benchmark.py `
    --artifacts artifacts --plan $plan --year 2025 --work artifacts/swin --blocks 11 --repeat 2
```

The build downloads six pinned ONNX Runtime headers from Microsoft and
checks their SHA-256 digests. Pass `-Headers` to use a directory with those
headers already present. The work directory holds the DLL, compiled shader,
model partitions and `swin-results.json`. Use a separate work directory per
experiment. Run one benchmark at a time and use trusted local model files.

The benchmark reads the imagery once, warms each mode three times, and runs
the same in-memory blocks through the normal production decoder. It reverses
mode and block order on alternate passes. Each block has two batches of eight
512 px windows. Each pair in `inference_ms` is elapsed time followed by GPU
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
| Standard sparse | 252.2 | 351.4 | 778.0 |
| Fixed batch of eight, one CPU inference thread | 245.2 | 306.5 | 690.2 |
| Fixed batch with custom attention | 180.6 | 232.1 | 540.4 |

All three modes returned 11,183 trees at a score floor of 0.1. In both passes
the shader moved one tree by one output cell (0.6 m). Its score was about
0.217246 in both modes. Its genus and first species stayed the same, crown
diameter changed from 6.757 to 6.825 m and trunk diameter from 12.97 to
12.54 inches. The 11,182 exact position matches had identical genus and
top-five species IDs, with no crossings of the 0.13 publication threshold.

The standalone shader run occupied about 7 GiB of dedicated GPU memory.
Keeping all three models loaded at once reached the 16 GiB adapter limit and
reversed the performance result. The benchmark releases each mode before
loading the next. The prototype only handles full batches on this specific
export layout. It stops on a dense retry and skips partial blocks. Validate
memory use, partial batches and peak changes on broader imagery before
considering production use.
