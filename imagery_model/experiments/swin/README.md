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

## Experimental feed-forward shaders

Add `--mlp` to the benchmark command above to compare the attention runner
against attention plus [two FP32 projections](../../native/swin/mlp.hlsl).
Rebuild the native library first. For a bulk run, use
`--swin-attention artifacts/swin --swin-mlp`. This adds the feed-forward
shaders to the attention runner. Both modes share the same fallback and
partial-batch handling.

The experiment cuts a second boundary in each of the 24 Swin blocks, after
the second layer normalization. This increases the DirectML session count
from 25 to 49. The expansion shader combines the matrix product, bias and
GELU activation. The contraction shader combines the second matrix product,
bias and residual addition. Both work on 64 × 64 output tiles, including a
guard for the last 32 channels in the 96-channel stage. The runner uploads
the original weights once and keeps the intermediate activations on the GPU.

The activation uses a polynomial approximation to the log of the normal
tail. It keeps FP32 arithmetic and can change the rounding of near-ties.
The partitioner checks the exported erf-based GELU and weight shapes before
enabling the replacement. As with the attention experiment, inspect the
decoded differences in `swin-results.json` alongside the timings.

### Amsterdam results

RX 6800 XT and the same v7 checkpoint as above. Each comparison ran twice
in opposite orders with three warmup batches per mode. The 99-tile sample
overlaps the larger sample. Other processes were active on the workstation,
including a CPU test run during the larger comparison. These are means for
in-memory prediction, excluding startup, imagery reads and Parquet writes.

| Tiles | Mode | Batches | GPU ms / batch | Elapsed ms / batch | Elapsed ms / block |
| ---: | --- | ---: | ---: | ---: | ---: |
| 99 | Attention | 44 | 188.9 | 205.9 | 499.5 |
| 99 | Attention + MLP | 44 | 171.9 | 190.2 | 474.9 |
| 324 | Attention | 144 | 188.5 | 212.8 | 525.0 |
| 324 | Attention + MLP | 144 | 174.7 | 201.5 | 517.3 |

On 324 tiles, the GPU reduction was consistent across passes (187.0 to
172.8 ms and 190.0 to 176.6 ms). Block time including CPU work was much
less conclusive (496.1 to 496.0 ms and 554.0 to 538.5 ms). A production
decision needs a dedicated bulk run that includes initialization and I/O.

Each mode found 33,927 trees per pass. The same near-tied center described
above moved back to the standard sparse cell when the MLP shaders ran.
Its genus and first species stayed the same. The other 33,926 positions
matched exactly, with identical genus and top-five species IDs. Maximum
absolute changes at those positions were 0.00000227 in center score,
0.000029 m in crown diameter and 0.000057 inches in trunk diameter.
No tree crossed the 0.13 publication threshold.

The bulk CLI wrote 33,927 trees per mode on these 324 tiles, with 29,041
at or above the threshold. A separate 21-tile partial-block test gave
1,780 detections per mode at identical positions. Timings included
initialization, local imagery and Parquet writes. Under severe workstation
memory pressure the first pair took 108.2 s with MLP and 30.8 s with
attention alone. With the order reversed after memory pressure eased,
attention alone took 41.9 s and adding MLP took 40.7 s. Use a longer
isolated run to estimate countrywide savings.

## Unpadded attention projections

Rebuild the native library and add `--grid-attention` to the original
benchmark command. The comparison uses the MLP shaders in both modes.
For bulk prediction, add `--swin-grid-attention` to a command that uses
`--swin-attention DIR`. The bulk CLI allows either choice of MLP backend.
The grid flag requires the new runner and `grid.dxil`. Existing commands
keep their original projection layout.

Swin divides the feature map into 7 × 7 windows. In the 18-block stage,
padding expands 32 × 32 features to 35 × 35. The final stage expands
16 × 16 to 21 × 21. Each query, key, value and output projection operates
independently on each cell. The grid shader path runs these matrix products
directly on the original grid, removing the packing, cyclic shift and
cropping operations from the graph.

The shader maps window indices back to grid coordinates, preserving the
shifted attention mask. Padded queries would be cropped, so their outputs
can be skipped. A padded key or value still contributes to attention. Its
input is zero, so its projection equals the learned bias, which the shader
reads from the end of the relative-position bias buffer.

On the RX 6800 XT with the same Amsterdam imagery, the 99-tile run took
172.3 GPU ms per eight windows with MLP and 152.6 ms with the grid change.
The 324-tile run averaged 170.9 and 151.7 GPU ms respectively, an 11.2%
reduction across 144 batches per mode. Reversing the order gave similar
GPU times in both passes. Elapsed times varied substantially under other
workloads, particularly in the last baseline pass. This comparison measures
in-memory inference and does not estimate full bulk throughput.

All 33,927 positions, genus IDs, top-five species IDs and publication
decisions matched on each 324-tile pass. Maximum absolute differences were
below 0.00000036 for scores, 0.00001 m for crown diameter and 0.000022
inches for trunk diameter.

The three-worker bulk CLI on those 324 tiles returned 33,927 trees per
mode, 29,041 at or above 0.13. Sixteen rows had score or confidence
rounding differences of 0.0001. With MLP enabled, the grid run took
52.7 s and the original layout took 33.8 s. In reverse order the original
layout took 68.9 s and the grid run took 35.7 s. These timings include
startup, local imagery and Parquet writes on a shared machine. They do
not establish an end-to-end speedup.

Without fused MLP, a 21-tile partial-block comparison matched all 1,780
positions and species rankings. One second-choice confidence differed by
0.0001 and no tree crossed the publication threshold.

## Native Swin stages

Rebuild the library and add `--native-blocks` to the benchmark command.
This compares the combination of grid attention and fused MLP against
the same model with all 24 transformer blocks running as native compute
shaders. For bulk prediction, rebuild the library and pass
`--swin-attention artifacts/swin --swin-native-blocks`. This enables both
grid attention and fused MLPs. To compare against the previous combination,
replace `--swin-native-blocks` with `--swin-grid-attention --swin-mlp`.

The original combination uses two ONNX Runtime sessions per block plus
one for the prediction heads. The native runner records four D3D12 command
lists, one per stage at 128, 64, 32 and 16 cells per side. Only five
DirectML sessions remain. They handle the image stem, three changes of
resolution and the prediction heads. The final session still receives all
four feature maps and the high-resolution detail map. All sessions and
shader lists share one queue.

Each block applies two row-wise FP32 layer normalizations, a QKV projection,
grid attention, the output projection with residual and the two MLP
projections. The normalization shader uses a 32-thread group per row and
requires hardware supporting wave operations with a minimum of 32 lanes.
Summing across lanes can change rounding. The comparison uses the normal
decoder and reports changes in positions, rankings, sizes and publication
decisions. No extra inference pass is used to settle ties.

### Native stage benchmark

RX 6800 XT, v7, 324 Amsterdam tiles. Two passes in opposite orders,
144 measured batches per mode. Times are arithmetic means in milliseconds.

| Mode | GPU per eight windows | Elapsed per eight windows | Elapsed per 3x3 block |
| --- | ---: | ---: | ---: |
| Grid attention and fused MLP | 147.95 | 314.32 | 1067.47 |
| Four native stages | 101.07 | 199.95 | 755.74 |

GPU time fell 31.7% across the two passes (149.21 to 101.94 ms and
146.69 to 100.21 ms). Elapsed block time fell 29.2% including preparation,
stitching and decoding. The workstation was heavily loaded, so elapsed
time is indicative. The benchmark excludes initialization, imagery reads,
Parquet writes and assembly.

Both passes matched all 33,927 positions, genus IDs, top-five species IDs
and publication decisions. The maximum absolute changes across matched
trees were 0.00000328 in center score, 0.00000245 in classification
confidence, 0.000022 m in crown diameter and 0.000037 inches in trunk
diameter. These comparisons cover one checkpoint and one local sample.

The three-worker bulk CLI produced 33,927 detections on the same 324
tiles, with 29,041 at or above 0.13. Compared with the saved grid and MLP
run, 130 rows differed after rounding. Score and confidence changes were
at most 0.0001, and one crown width changed by 0.01 m. No position,
species ranking or threshold decision changed.

### CPU replay for sparse prediction

We compared the host code from #432 with two changes. The decoder keeps
rankings packed until it knows which peaks survived across seams. A complete
block also normalizes the source image once, then copies overlapping windows
into a reusable batch buffer. The partial case requested two opposite corner
tiles and kept the original per-window normalization.

Median milliseconds per block with one prediction worker, excluding GPU
execution, imagery reads and Parquet writes.

| Requested tiles | Torch threads | #432 | Packed rankings only | Final |
| --- | ---: | ---: | ---: | ---: |
| 9 | 1 | 121.67 | 90.63 | 64.14 |
| 9 | 3 | 172.36 | 124.06 | 82.00 |
| 2 | 3 | 77.81 | 50.86 | 53.97 |

The test cycled three four-band Amsterdam crops for input preparation and
replayed ten saved eight-window DirectML outputs in place of inference.
These repeated samples measure CPU work only. Two warmups checked normalized
inputs for exact equality. The timed comparisons randomized execution order
over 20 complete or eight partial blocks per configuration. Every replay
matched the #432 detection records exactly before rounding, including order.

The machine was busy. With three threads, the middle half of full-block
times spanned 125-771 ms on #432 and 49-457 ms with both changes. With one
thread those ranges were 114-132 and 58-68 ms. Bulk workers can overlap
CPU work with GPU execution, so a live run is needed to measure tiles/s.

## Sparse trunk and crown predictions

The v7 size heads use the same 3 × 3 neighborhoods as genus and species.
In `sparse-v2`, each head reads the same 1,024 patches from one gather.
The center head still scores the full grid. Only its scores are needed
for peak selection across seams. A saturated batch still returns dense
maps, which the decoder indexes by position in the original window.

In the exported v7 graph, each size head previously ran a 128-channel
3 × 3 convolution and a single-output 1 × 1 convolution on 200 × 200
positions before cropping. Changing both to 32 × 32 candidate outputs
removes 11.50 billion multiply-accumulates per 512 px window on the
sparse path. Both heads retain the exact exported FP32 weights and biases.

### Amsterdam results

We compared main at `81302739` with this change using the RX 6800 XT,
the v7 checkpoint above, the same native Swin blocks and one Torch thread.
For the in-memory comparison we warmed each graph for three batches,
then ran 11 complete blocks (99 tiles) twice in opposite orders.
The 44 measured eight-window batches per mode included no dense retries.

| Size heads | GPU ms / batch, pass 1 | GPU ms / batch, pass 2 | Mean elapsed ms / block |
| --- | ---: | ---: | ---: |
| Dense | 104.95 | 107.89 | 334.0 |
| Sparse | 98.27 | 99.23 | 309.5 |

Mean GPU time fell 7.2%. Elapsed time includes window preparation,
stitching and decoding. All 11,183 detections had identical positions,
scores, genus and species rankings, confidences and threshold decisions.
Maximum absolute differences were below 0.000018 m for crown diameter
and 0.000035 inches for trunk diameter.

For the bulk comparison, use fresh copies of the same plan for each run
and a cached ONNX export of each revision. Both revisions use
`--swin-attention artifacts/swin --swin-native-blocks` with
`--workers 4 --prefetch 6 --threads 1`. The 324-tile comparison includes
startup, local imagery reads, prediction and Parquet writes.

| Size heads | First pair, sparse first | Second pair, dense first | Mean |
| --- | ---: | ---: | ---: |
| Dense | 33.84 s | 39.37 s | 36.60 s |
| Sparse | 34.60 s | 31.56 s | 33.08 s |

The machine was shared and the faster mode changed between pairs.
The 9.6% lower mean elapsed time is indicative. A dedicated longer run
would give a better estimate of countrywide savings.

Both modes wrote 33,927 detections, with the same 29,041 at or above
0.13. Three saved crown widths differed by 0.01 m after rounding.
All other saved fields matched. Each mode repeated its own results
exactly. The 21-tile partial-block comparison matched all 1,780 rows.
Trunk diameter is compared before export because these bulk Parquet
files omit it.

## Specializing the 384-channel projections

Rebuild with `./native/swin/build.ps1`. In native-block mode the 18 Swin
blocks at 32 × 32 now use [128 × 64 tiles](../../native/swin/wide384.hlsli)
for the 384 → 1152 QKV projection and the 384 → 1536 MLP expansion.
Each group reuses a strip of weights across twice as many rows, with
eight rows and eight columns of accumulators per thread. The inner
dimension still advances in groups of 16 in the original FP32 order.
The other stages, attention output and MLP contraction use the existing
64 × 64 kernel. No ONNX export or CLI changes are required for prediction.

A build directory missing either `qkv384.dxil` or `expand384.dxil` uses
the generic kernels for both. To compare with the same DLL, copy just the
DLL and original shaders into a fresh control directory. Use the same
v7 plan and artifacts as in the benchmark above.

```powershell
$control = New-Item -ItemType Directory -Path artifacts/swin-control
Get-ChildItem artifacts/swin -File |
    Where-Object { $_.Extension -in '.dll', '.dxil' -and $_.Name -notin 'qkv384.dxil', 'expand384.dxil' } |
    Copy-Item -Destination $control.FullName
uv run --locked --group imagery --group train --group directml python experiments/swin/benchmark.py `
    --artifacts artifacts --plan $plan --year 2025 --blocks 36 --repeat 2 `
    --work artifacts/swin --compare-native $control.FullName
```

### Amsterdam measurements

We tested candidate kernels against the original shaders on the RX 6800 XT.
On 4096-row synthetic inputs, median GPU time over seven rounds of 96
dispatches fell from 0.253 to 0.233 ms for QKV and from 0.340 to 0.327 ms
for expansion. Specializing all four projections with the same tile shape
gave no overall improvement in the initial 99-tile check.

For the 324-tile comparison, an experimental runner alternated three sets
of command lists within one loaded model, using all six orders equally.
Each mode processed 36 complete blocks in memory. The comparison excludes
imagery reads, startup, output formatting, and Parquet writes.

| Stage 3 projections | GPU ms / eight windows | Elapsed ms / block |
| --- | ---: | ---: |
| Original | 100.05 | 258.87 |
| Larger QKV and expansion tiles | 98.10 | 252.82 |
| Larger tiles plus prefetching for both residual projections | 97.97 | 252.22 |

The two-projection version used 1.95% less GPU time. The extra shaders for
the residual projections saved only another 0.13 ms per batch in this run.
We kept the two simpler changes. The build script produced identical
bytecode for the two selected shaders.
All nine output arrays and all 33,927 detections matched across the three
modes. The rebuilt bulk CLI matched the saved #438 Parquet rows exactly
on 324 tiles and on a separate 21-tile partial-block sample.

The separate-build comparison above ran twice, with the second pass
reversing both mode and block order. The control used the same DLL with
the two new shader files omitted. Both passes matched all decoded fields
checked by the benchmark.

| GPU ms per eight windows | Generic | Specialized |
| --- | ---: | ---: |
| Generic first | 98.23 | 97.35 |
| Specialized first | 97.57 | 98.18 |

Across 144 batches per mode this was a 0.13% reduction in GPU time.
Elapsed time per block rose from 249.33 to 255.19 ms in this comparison.

To reduce sensitivity to changes in GPU load, we repeated the 36-block
test twice with both command lists in one runner. Each block ran both
ways, alternating which mode went first and reversing the block sequence
for the second pass. Both passes lowered GPU time by 1.3% (101.79 to
100.46 ms and 102.99 to 101.65 ms per eight windows). The specialized
path used less GPU time in 55 of 72 pairs. Mean elapsed block time fell
from 276.28 to 273.09 ms. Every raw array and decoded record matched.
The machine was shared. These results suggest a small GPU saving and
leave the effect on complete Netherlands runs uncertain.

## Fusing the first-stage feed-forward layers

In native-block mode, the two 96-channel blocks now use
[one shader](../../native/swin/fused96.hlsli) for expansion, GELU,
contraction and the residual addition. Rebuild with
`./native/swin/build.ps1`. The existing weights, ONNX export and prediction
arguments work unchanged. If `fused96.dxil` is missing, the runner uses
the original pair of projections. Other stages retain their own kernels.

One workgroup handles 32 spatial rows and all 96 output channels. The
192 threads each accumulate four channels for four rows. They expand
96 hidden channels at a time, apply the existing FP32 GELU, then share
those values through a 96 × 33 array in group memory. Each of the four
iterations adds to the same output accumulators in the original channel
order. This also eliminates the unused half tile from the contraction.

At four windows per dispatch, the intermediate tensor used to contain
4 × 128 × 128 × 384 FP32 values. Fusion removes one reusable 96 MiB
buffer. Across both first-stage blocks it avoids writing and reading
384 MiB of logical intermediate data per four windows. Cache behavior
determines the actual change in memory traffic.

To compare against #440, keep the two specialized 384-channel shaders
in both builds. From `imagery_model`, use a fresh control directory and
the v7 plan described above.

```powershell
$control = New-Item -ItemType Directory -Path artifacts/swin-split96
Get-ChildItem artifacts/swin -File |
    Where-Object { $_.Extension -in '.dll', '.dxil' -and $_.Name -ne 'fused96.dxil' } |
    Copy-Item -Destination $control.FullName
uv run --locked --group imagery --group train --group directml python experiments/swin/benchmark.py `
    --artifacts artifacts --plan $plan --year 2025 --blocks 36 --repeat 2 `
    --work artifacts/swin --compare-native $control.FullName
```

### Amsterdam measurements

On the RX 6800 XT, we first timed the two projections inside a native
model run with D3D12 timestamps. In a 20-batch comparison, the median
time per first-stage MLP was 0.928 ms with the original kernels, 0.959 ms
with a separate 96-column contraction and 0.599 ms with fusion.

We then ran 36 blocks (324 tiles) twice, alternating the order of the two
command lists within the same model, reversing the block sequence for
the second pass. Both modes processed 144 eight-window batches each.
The elapsed block measurement includes decoding and excludes model
startup, imagery reads and Parquet output.

| Paired measurement | Original | Fused |
| --- | ---: | ---: |
| Median first-stage MLP per four windows | 0.916 ms | 0.599 ms |
| Mean model GPU time per eight windows | 92.02 ms | 91.56 ms |
| Mean elapsed time per block | 325.61 ms | 324.36 ms |

All nine raw output arrays and all 33,927 decoded detections matched
exactly on both passes. The GPU savings for the full model were 0.75%
and 0.24% respectively. The elapsed time changed in opposite directions
between passes on the shared workstation.

The separate control directory above exercises the rebuilt DLL with the
original two dispatches. In two passes with the order reversed, mean GPU
time fell from 91.73 to 89.88 ms per eight windows. Mean elapsed time
rose from 386.44 to 404.89 ms per block, with opposite results in the
two passes. These tests establish a reduction in first-stage GPU work.
They do not establish a speedup for a complete prediction job.

The rebuilt CLI matched the previously saved Parquet rows exactly on all
324 tiles, including 29,041 detections at or above 0.13, and on 21 partial
tiles with 1,780 detections. The other compiled shaders were unchanged.

### Bulk runs with the sheet reader fix

Both builds included #440 and #442. We built the native runner from
`79a4c54f` and again with fusion. All shared DXIL files were byte-identical.
On the same RX 6800 XT, we ran the bulk CLI in four fresh processes and
output directories. Each used the cached v7 ONNX export and the same
1,800 Amsterdam tiles spanning 54 local PDOK 2025 sheets. We sampled
200 complete 3 × 3 blocks at even intervals in plan order, with a
64-pixel context margin.

Prediction time covers process startup through exit, including imagery
reads and Parquet writes, with `--device dml --swin-native-blocks`,
the corresponding `--swin-attention` directory and
`--workers 4 --prefetch 6 --threads 1`. After all predictions finished,
we timed each `assemble --threshold 0.13` separately using the same
local copy of the enrichment table. Totals sum the two commands and
exclude planning, model export and publication.

| Run order | Build | Predict | Assemble | Total | Peak handles |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Main | 72.86 s | 19.10 s | 91.96 s | 453 |
| 2 | Fused | 73.35 s | 15.70 s | 89.05 s | 455 |
| 3 | Fused | 84.38 s | 14.99 s | 99.36 s | 453 |
| 4 | Main | 108.10 s | 12.46 s | 120.57 s | 450 |

The first pair differed by 0.49 s in prediction. Under heavier workstation
load in the reverse pair, CPU utilization reached 100% during the final
main run. The difference between runs of the same build exceeded the
first-pair gap. These results do not establish a wall-clock speedup
for a countrywide job.

Process handles sampled roughly twice per second peaked at 450–455
per run, with no sustained growth. These counts include all process
handles. The local imagery regression test separately verifies that
prefetch closes each raster it opens.

Every run completed all 1,800 tiles without skips or errors. All tile
records, all 118,929 saved detections and the coverage manifests matched
exactly. Assembly retained 99,110 detections at 0.13 and removed two
seam duplicates. All four staged Parquet files were byte-identical
(99,108 trees each).

## Preparing two native batches in one call

A complete block supplies eight windows to the model twice. With
`--swin-native-blocks`, each group of eight crosses into the DLL once.
The GPU still processes four windows at a time. While the first backbone
is running, the CPU binds the next four windows to the input session,
before submitting the first prediction heads. The two
dispatches share the same command queue and reuse the same buffers.

The DLL writes the two sets of predictions to successive rows of each
worker-owned output array. A failed dispatch or non-finite result
discards both halves and retries all eight windows through standard
DirectML. Each dispatch still checks the GPU budget. Other window counts
and older DLLs use the existing path.

### Measurements on the RX 6800 XT

In an instrumented build of #446, binding inputs took 1.96 s over
400 eight-window calls on 1,800 Amsterdam tiles. Another 1.70 s elapsed
inside the model lock outside the native calls. The last DirectML session
waits for preceding GPU work, so its elapsed time includes the backbone.

We alternated the implementations in one warmed model over 48 eight-window
inputs from Amsterdam. All nine output arrays matched exactly. Times are
means per eight windows. The difference between elapsed time and process
3D engine time includes host work and scheduling delays.

| Implementation | Elapsed | GPU engine | Difference |
| --- | ---: | ---: | ---: |
| Two calls | 99.89 ms | 94.31 ms | 5.58 ms |
| One call, original input timing | 99.36 ms | 93.98 ms | 5.37 ms |
| One call, early second input | 99.08 ms | 95.04 ms | 4.04 ms |

We repeated the 1,800-tile, 54-sheet Amsterdam test above in fresh CLI
processes with `--profile`, alternating which build ran first. The control
used the #446 DLL, which calls the original single-batch export. All
compiled shaders were byte-identical. Each process used four workers,
six prefetched blocks, one model thread and the cached v7 export.

| Run | Build | Prediction loop | Predict process | Separate assembly |
| ---: | --- | ---: | ---: | ---: |
| 1 | #446 | 47.37 s | 55.86 s | 8.14 s |
| 2 | Paired | 42.46 s | 54.17 s | 3.70 s |
| 3 | Paired | 43.14 s | 51.64 s | 3.69 s |
| 4 | #446 | 45.16 s | 53.01 s | 3.87 s |

Mean loop time fell from 46.26 to 42.80 s (7.5%). Including Python and
model startup and process exit, prediction fell from 54.43 to 52.91 s
(2.8%). Minimum local memory headroom was 13.3 GiB in every run.
The first assembly was unusually slow. The change only affects prediction.
Two pairs on a shared machine give a limited estimate of countrywide savings.

All tile records, 118,929 detections and coverage manifests matched
exactly. Assembly at 0.13 yielded four byte-identical Parquet files
containing 99,108 trees each. Comparing the new DLL's two entry points
on 22 eight-window inputs reproduced all nine raw arrays exactly.

## Reading back two native batches together

With `--swin-native-blocks`, the first eight-window call uses the
original CPU readback path to validate the actual shapes of the exported
maps. Subsequent pairs use GPU output tensors and two recorded copies
into consecutive regions of a reusable readback buffer. The DirectML
queue always copies the first batch before reusing its output tensors.

The CPU waits for the first backbone's recorded command lists to finish
before replaying them. This lets it submit the second batch while the
first prediction heads and copy are running. After the second copy, the
CPU maps the buffer once and fills each worker's arrays in window order.
Single and padded batches retain their original path. The native benchmark
reverses the warmup input and checks every map against two four-window
calls before timing.

### Choosing a queue on the RX 6800 XT

An instrumented build rotated three implementations through the same
120 trials of eight windows each, reversing the order every three trials.
All nine output maps matched in every trial.

| Readback | Mean per call | Median paired change from original |
| --- | ---: | ---: |
| Original | 113.22 ms | 0.00 ms |
| Packed on the DirectML queue | 108.71 ms | -0.69 ms |
| Packed with a separate queue for the first copy | 108.82 ms | -0.72 ms |

Slow outliers affected the means. The separate queue beat the existing
queue in 64 of 120 trials, with no clear advantage overall. Keeping the
copies on the DirectML queue avoids cross-queue synchronization.

### Full prediction and assembly

We repeated the 1,800-tile Amsterdam test in four fresh processes using
the same v7 export, compiled shaders, worker settings and `--profile` as
above. The control used the native runner from #449.

| Run | Build | Model | Prediction loop | Predict process | Separate assembly |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Control | 46.68 s | 56.93 s | 105.63 s | 17.12 s |
| 2 | Packed | 48.95 s | 52.26 s | 68.54 s | 6.51 s |
| 3 | Packed | 50.38 s | 54.62 s | 67.99 s | 6.63 s |
| 4 | Control | 72.17 s | 77.71 s | 112.07 s | 18.27 s |

The first packed run spent longer in the model despite finishing the
loop sooner. Image waits, startup and even the unchanged assembly step
varied substantially. Local GPU memory headroom changed from 6.6 GiB
in the first two runs to 13.3 GiB in the last two. These runs verify
the full pipeline but give no reliable estimate of countrywide savings.

Each run completed 400 eight-window calls with no fallback or skipped
tiles. All tile records, 118,929 detections and coverage manifests
matched exactly. Assembly at 0.13 produced four byte-identical Parquet
files containing 99,108 trees each.

## Avoiding feature copies in the native prediction heads

The final DirectML partition builds the feature pyramid and predicts the
centers, dimensions and classes. The v7 export crops feature maps one
axis at a time. When both slices use distinct axes, unit strides and a
private intermediate, the native partitioner now combines them into one
ONNX Slice. Other users of an intermediate keep their original data.

The sparse heads only read selected pixels. For a 200 x 200 feature map,
the original path cropped to 196 x 196, flattened the result, and gathered
patches. The new path builds a lookup of 38,416 pixel offsets into the
original map at partition time. It translates the patch indices before
expanding them across 128 channels. This avoids materializing a 75 MiB
crop per four windows. The center map and the candidate selection rules
are unchanged. The private partition is regenerated on startup, so the
DLL, shaders and cached ONNX export can all be reused.

### Comparing the options on the RX 6800 XT

An instrumented build based on #459 rotated five implementations over
40 matched trials of eight windows each. D3D12 timestamps measured the
second four-window dispatch. All nine raw outputs matched exactly.
The table gives the median paired change across the 18 stage-three
blocks. The last column includes QKV, attention output, expansion and
contraction.

| Change | Expansion + contraction | All four projections |
| --- | ---: | ---: |
| 16-channel strips | +0.436 ms | +0.402 ms |
| 64-channel strips | +0.414 ms | +0.410 ms |
| Transposed hidden features | -0.103 ms | -0.106 ms |
| Weights packed in 64-column tiles | +0.685 ms | +0.846 ms |

Transposing sped up contraction but made expansion slower. The combined
saving was small compared with the cost of the last DirectML partition.
On this busy workstation, median GPU intervals were 1.89 ms for the input
stage, 1.55, 1.52 and 2.70 ms for patch merging, and 121.18 ms for the
prediction partition. These intervals include scheduling delays. The
prediction time was unusually high compared with earlier runs.

In a separate screen with the production DLL, median elapsed time on ten
warm calls fell from 310.74 ms per eight windows to 295.63 ms with the
combined slices alone and 231.36 ms with the pixel lookup as well.
Repeating the control gave 371.97 ms. Changing convolution padding or
combining the four sparse convolutions changed some FP32 values, so
both experiments were dropped.

### Checking the final graph

We ran only the last partition with fixed synthetic GPU inputs. Each
build ran twice, reversing the order for the second comparison. We
discarded four warmups per run. The medians below cover 48 timed calls
per build. The smaller batch tests used the same graph operations with
a different input batch dimension. They measure the heads in isolation.

| Windows | Original 3D engine time | Optimized 3D engine time |
| ---: | ---: | ---: |
| 1 | 2.71 ms | 2.39 ms |
| 2 | 70.29 ms | 51.11 ms |
| 4 | 141.39 ms | 88.83 ms |

The workstation was sharing the GPU with other applications. The
disproportionate cost of the larger batch makes extrapolation to an
idle GPU unreliable.

The full CLI comparison used the same #459 DLL, shaders, v7 model and
1,800 Amsterdam tiles as above. The only difference was the Python
partitioner. Each job ran 400 eight-window calls with four workers, six
prefetched blocks and one model thread.

| Build | Model | Prediction loop | Predict process | Assembly |
| --- | ---: | ---: | ---: | ---: |
| #459 | 168.05 s | 169.91 s | 181.62 s | 13.72 s |
| Combined crops and direct gather | 115.38 s | 118.07 s | 128.30 s | 5.19 s |

This was one pair in control-first order. The 30.5% shorter prediction
loop belongs to this loaded system. Even the unchanged assembly step
varied substantially. All tiles completed without fallback, and all
118,929 detections, tile records and coverage matched. Assembly at
0.13 produced byte-identical Parquet files containing 99,108 trees.
The final graph also matched all nine raw maps on 31 separate checks,
including padded, single, paired and reversed inputs.

A separate whole-model experiment rebuilt the DLL and graph for one
window per dispatch. With the crop optimization enabled in both builds,
median elapsed times for eight windows in memory were 287.46 and 273.92 ms
at batch four, and 173.52 and 178.05 ms at batch one. Each run timed ten
inputs after warmup. Smaller batches changed some FP32 outputs by up to
1.42e-5 and were only tested under load. The production batch stays at four.

## Choosing a native dispatch size under GPU load

With `--swin-native-blocks`, pass `--swin-batch-size 2` or
`--swin-batch-size 1` to `bulk_predict predict` to reduce the number of
windows processed together by the GPU. Four remains the default.
The older DLL still supports four. Rebuild with `./native/swin/build.ps1`
before selecting one or two. No model re-export is needed.

The decoder still supplies eight windows for a full call. The runner
issues one, two or four pairs of dispatches, writing each pair into its
own output rows. A failure in any pair retries the whole request through
standard sparse DirectML. All sizes use FP32. The choice of batch can
change rounding, peak selection and rankings. Use a consistent batch
size across a run when comparing results.

To compare on a particular GPU, use the local plan and model described
above. The second pass reverses the model order and the input blocks.
The benchmark checks paired output against single dispatches at each
size before comparing decoded detections to the four-window baseline.

```powershell
uv run --locked --group imagery --group train --group directml python experiments/swin/benchmark.py `
    --artifacts artifacts --plan $plan --year 2025 --work artifacts/swin `
    --compare-batches --blocks 11 --repeat 2
```

### Full Amsterdam jobs on the RX 6800 XT

Each size ran in a fresh CLI process with the same 1,800 tiles, v7 model,
four workers, six prefetched blocks and one model thread. All 400 calls
per job used native blocks. The four-window control used #462. The
smaller batches used the rebuilt DLL. The GPU was shared with other
applications. These results describe one pass in the order shown.
A machine with more free GPU memory may favor a larger batch.

| Windows | Model | Prediction loop | Tiles/s | Predict process | Assembly |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 4 | 125.72 s | 127.70 s | 14.10 | 137.52 s | 5.01 s |
| 2 | 63.95 s | 67.16 s | 26.80 | 77.83 s | 4.47 s |
| 1 | 76.06 s | 78.65 s | 22.89 | 90.73 s | 4.80 s |

All three runs saved 118,929 detections. At both smaller sizes one
0.1135 detection shifted by one output cell, below the 0.13 assembly
threshold. At batch one, two lower-ranked species also swapped places
in one detection. Coverage and all 99,108 assembled tree IDs, coordinates,
species and genera matched across the three runs.

Compared with four, two windows changed 136 assembled rows and one
window changed 172. The largest absolute differences were 0.0001 in
score or confidence and 0.01 m in crown width. Nine crowns changed
at batch two and six at batch one.

In a separate in-memory check, the rebuilt four-window runner matched
all nine raw outputs from #462 on 22 eight-window inputs. We timed the
same inputs in both orders (4, 2, 1 then 1, 2, 4), dropping one warmup
for each size in each pass. Median elapsed time per eight windows was
296.45 ms at four, 131.33 ms at two and 154.94 ms at one.

Compare sparse results by pixel index before interpreting raw numeric
differences. One of 180,224 candidate locations changed at two windows,
and 859 common locations changed slot. The largest center logit delta
was 2.87e-6 at two and 1.34e-5 at one. A change in slot order can put
unrelated trees at the same array offset.
