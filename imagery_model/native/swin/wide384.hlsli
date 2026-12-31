// Swin-S stage 3. Both widening projections have 384 input channels,
// 4096 rows per four-window batch and no partial output tiles.
// Reuse each 16-by-64 strip of weights across 128 rows instead of 64.
// A thread owns eight rows in two groups of four and eight columns.
#if QKV
static const uint columns = 1152;
#else
static const uint columns = 1536;
#endif
groupshared float aa[16][136];
groupshared float4 bb[16][16];

uint tileRow(uint start, uint lane, uint r) {
    return start + (r / 4) * 64 + lane * 4 + r % 4;
}

[numthreads(8, 16, 1)]
void proj(uint3 group : SV_GroupID, uint3 lane : SV_GroupThreadID, uint tid : SV_GroupIndex) {
    uint m0 = group.y * 128;
    uint n0 = group.x * 16;
    float4 sums[8][2];
    [unroll] for (uint r = 0; r < 8; ++r)
        [unroll] for (uint c = 0; c < 2; ++c)
            sums[r][c] = 0;
    [loop] for (uint i = 0; i < 384; i += 16) {
        [unroll] for (uint j = 0; j < 4; ++j) {
            uint p = tid + 128 * j;
            float4 av = x[(m0 + p / 4) * (384 / 4) + i / 4 + p % 4];
            [unroll] for (uint t = 0; t < 4; ++t)
                aa[(p % 4) * 4 + t][p / 4] = av[t];
        }
        [unroll] for (uint j = 0; j < 2; ++j) {
            uint p = tid + 128 * j;
            bb[p / 16][p % 16] = weights[(i + p / 16) * (columns / 4) + n0 + p % 16];
        }
        GroupMemoryBarrierWithGroupSync();
        [unroll] for (uint k = 0; k < 16; ++k) {
            [unroll] for (uint c = 0; c < 2; ++c) {
                float4 bv = bb[k][lane.x + c * 8];
                [unroll] for (uint r = 0; r < 8; ++r)
                    sums[r][c] = mad(aa[k][tileRow(0, lane.y, r)], bv, sums[r][c]);
            }
        }
        GroupMemoryBarrierWithGroupSync();
    }
    [unroll] for (uint c = 0; c < 2; ++c) {
        uint col = n0 + lane.x + c * 8;
        float4 vb = bias[col];
        [unroll] for (uint r = 0; r < 8; ++r) {
            uint addr = tileRow(m0, lane.y, r) * (columns / 4) + col;
#if QKV
            dst[addr] = sums[r][c] + vb;
#else
            dst[addr] = gelu(sums[r][c] + vb);
#endif
        }
    }
}
