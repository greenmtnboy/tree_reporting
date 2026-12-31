// FP32 GELU via the negative normal tail. For z in [0,8], fit
// log2(Phi(-z)) + z*z/(2*ln(2)) at 10,000 equally spaced points with
// least squares weights Phi(-z) + 0.00004. Fold -1/(2*ln(2)) into z^2.
// The correction beyond eight standard deviations is below 6e-15.
float4 gelu(float4 v) {
    float4 z = min(abs(v), 8.0f);
    float4 p = -1.4382681347972202e-8f;
    p = mad(z, p, 5.060547021450346e-7f);
    p = mad(z, p, -7.42789138188892e-6f);
    p = mad(z, p, 5.748702649226189e-5f);
    p = mad(z, p, -2.20332094935968e-4f);
    p = mad(z, p, -1.1135098297237111e-4f);
    p = mad(z, p, 0.007070933889063539f);
    p = mad(z, p, -0.05251926855518167f);
    p = mad(z, p, -0.45919597801511664f);
    p = mad(z, p, -1.1511073867691102f);
    p = mad(z, p, -0.999999910119103f);
    return max(v, 0.0f) - z*exp2(p);
}

RWStructuredBuffer<float4> x : register(u0);
RWStructuredBuffer<float4> dst : register(u1);
RWStructuredBuffer<float4> skipInput : register(u2);
StructuredBuffer<float4> weights : register(t0);
StructuredBuffer<float4> bias : register(t1);

#if FUSED96
#include "fused96.hlsli"
#elif WIDE384
#include "wide384.hlsli"
#else
cbuffer Params : register(b0) { uint K; uint N; }

// One group computes a 64x64 tile. Each thread accumulates eight rows
// and four adjacent channels, with padded shared memory for the transpose.
groupshared float aa[16][72];
groupshared float4 bb[16][16];

[numthreads(16, 8, 1)]
void proj(uint3 group : SV_GroupID, uint3 lane : SV_GroupThreadID, uint tid : SV_GroupIndex) {
    uint m0 = group.y * 64;
    uint n0 = group.x * 16;
    float4 sums[8];
    [unroll] for (uint r = 0; r < 8; r++)
        sums[r] = 0;
    for (uint i = 0; i < K; i += 16) {
        [unroll] for (uint j = 0; j < 2; j++) {
            uint p = tid + 128 * j;
            float4 av = x[(m0 + p / 4) * (K / 4) + i / 4 + p % 4];
            [unroll] for (uint t = 0; t < 4; t++)
                aa[(p % 4) * 4 + t][p / 4] = av[t];
            // The 96-channel projection ends with a half tile.
            uint col = n0 + p % 16;
            float4 w = 0;
            if (col < N / 4)
                w = weights[(i + p / 16) * (N / 4) + col];
            bb[p / 16][p % 16] = w;
        }
        GroupMemoryBarrierWithGroupSync();
        [unroll] for (uint k = 0; k < 16; k++) {
            float4 bv = bb[k][lane.x];
            [unroll] for (uint r = 0; r < 8; r++)
                sums[r] = mad(aa[k][lane.y + r * 8], bv, sums[r]);
        }
        GroupMemoryBarrierWithGroupSync();
    }
    uint col = n0 + lane.x;
    if (col >= N / 4)
        return;
    float4 vb = bias[col];
    [unroll] for (uint r = 0; r < 8; r++) {
        uint addr = (m0 + lane.y + r * 8) * (N / 4) + col;
#if QKV
        dst[addr] = sums[r] + vb;
#elif EXPAND
        dst[addr] = gelu(sums[r] + vb);
#else
        dst[addr] = sums[r] + vb + skipInput[addr];
#endif
    }
}
#endif
