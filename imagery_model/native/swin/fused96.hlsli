// Stage 1 only. A group owns all 96 outputs for 32 rows. Each lane
// accumulates four adjacent channels for four rows in the usual FP32 order.
// The extra shared column keeps successive channels in different banks.
groupshared float tile[96][33];

[numthreads(24, 8, 1)]
void proj(uint3 group : SV_GroupID, uint3 lane : SV_GroupThreadID) {
    uint start = group.y * 32;
    float4 inputs[4], outputs[4];
    [unroll] for (uint r = 0; r < 4; ++r) {
        inputs[r] = x[(start + (lane.y + r * 8)) * 24 + lane.x];
        outputs[r] = 0;
    }

    // The two packed matrices and biases share a buffer, in order:
    // W1 [96,384], b1 [384], W2 [384,96], b2 [96]. Offsets count float4s.
    const uint w2 = 96 * 96 + 96;
    const uint b2 = 96 + 384 * 24;  // relative to b1

    // Produce 96 hidden channels per iteration, then immediately reduce
    // them into the output accumulators. Reuse the same tile for both inputs.
    [loop] for (uint h = 0; h < 96; h += 24) {
        float4 hidden[4];
        [unroll] for (uint r = 0; r < 4; ++r) {
            hidden[r] = 0;
            [unroll] for (uint j = 0; j < 4; ++j)
                tile[lane.x * 4 + j][lane.y + r * 8] = inputs[r][j];
        }
        GroupMemoryBarrierWithGroupSync();
        [loop] for (uint i = 0; i < 96; i += 24) {
            [unroll] for (uint k = 0; k < 24; ++k) {
                float4 w = weights[(i + k) * 96 + h + lane.x];
                [unroll] for (uint r = 0; r < 4; ++r)
                    hidden[r] = mad(tile[i + k][lane.y + r * 8], w, hidden[r]);
            }
        }
        GroupMemoryBarrierWithGroupSync();
        [unroll] for (uint r = 0; r < 4; ++r) {
            float4 v = gelu(hidden[r] + bias[h + lane.x]);
            [unroll] for (uint j = 0; j < 4; ++j)
                tile[lane.x * 4 + j][lane.y + r * 8] = v[j];
        }
        GroupMemoryBarrierWithGroupSync();
        [loop] for (uint i = 0; i < 96; i += 24) {
            [unroll] for (uint k = 0; k < 24; ++k) {
                float4 w = weights[w2 + (h * 4 + i + k) * 24 + lane.x];
                [unroll] for (uint r = 0; r < 4; ++r)
                    outputs[r] = mad(tile[i + k][lane.y + r * 8], w, outputs[r]);
            }
        }
        GroupMemoryBarrierWithGroupSync();
    }
    [unroll] for (uint r = 0; r < 4; ++r) {
        uint addr = (start + (lane.y + r * 8)) * 24 + lane.x;
        dst[addr] = outputs[r] + bias[b2 + lane.x] + skipInput[addr];
    }
}
