// One workgroup handles one window and one attention head. Input rows are
// either [window, 49] or [batch, side, side] with GRID. Each row contains
// [3, heads, 32], with each group of four channels folded into a float4.
RWStructuredBuffer<float4> qkv : register(u0);
RWStructuredBuffer<float4> dst : register(u1);
StructuredBuffer<float> bias : register(t0);
cbuffer Shape : register(b0) {
    uint heads;
    uint grid;
    uint shifted;
};
groupshared float4 keys[392];
groupshared float4 values[392];

#ifdef GRID
// Undo the cyclic shift while addressing each window. Projecting only the
// real grid skips padding work, but padded keys still enter the softmax.
uint sourceRow(uint w, uint token) {
    uint side = 384 / heads;
    uint shift = shifted * 3;
    uint x = ((w % grid) * 7 + token % 7 + shift) % (grid * 7);
    uint y = ((w / grid % grid) * 7 + token / 7 + shift) % (grid * 7);
    if (x >= side || y >= side)
        return 0xffffffffu;
    return (w / (grid * grid) * side + y) * side + x;
}
float4 padding(uint offset) {
    uint start = heads * 49 * 49 + offset * 4;
    return float4(bias[start], bias[start + 1], bias[start + 2], bias[start + 3]);
}
#endif

[numthreads(64,1,1)]
void attention(uint3 group : SV_GroupID, uint tid : SV_GroupIndex)
{
    uint w = group.x;
    uint h = group.y;
    uint stride = heads * 8;
    for (uint i = tid; i < 392; i += 64) {
#ifdef GRID
        uint src = sourceRow(w, i / 8);
        if (src == 0xffffffffu) {
            keys[i] = padding(h * 8 + i % 8);
            values[i] = padding(stride + h * 8 + i % 8);
            continue;
        }
#else
        uint src = w * 49 + i / 8;
#endif
        uint pos = (src * 3 + 1) * stride + h * 8 + i % 8;
        keys[i] = qkv[pos];
        values[i] = qkv[pos+stride];
    }
    GroupMemoryBarrierWithGroupSync();
    if (tid >= 49) return;

    // Swin shifts by three cells. Only the last window along each axis
    // straddles a wrap, separating local indices 0..3 from 4..6.
    bool splitX = shifted && w % grid == grid - 1;
    bool splitY = shifted && (w / grid) % grid == grid - 1;
#ifdef GRID
    uint row = sourceRow(w, tid);
    if (row == 0xffffffffu) return;
#else
    uint row = w*49 + tid;
#endif
    float4 query[8];
    [unroll] for (uint k=0;k<8;k++)
        query[k] = qkv[row*3*stride+h*8+k] * 0.1767766952966369f;
    float scores[49];
    float peak = -3.402823e38f;
    [unroll] for (uint t=0;t<49;t++) {
        float score = 0;
        [unroll] for (uint k=0;k<8;k++)
            score += dot(query[k],keys[t*8+k]);
        score += bias[(h*49+tid)*49+t];
        bool acrossX = splitX && ((tid%7 < 4) != (t%7 < 4));
        bool acrossY = splitY && ((tid/7 < 4) != (t/7 < 4));
        if (acrossX || acrossY) score -= 100.0f;
        scores[t] = score;
        peak = max(peak,score);
    }
    float sum = 0;
    float4 result[8];
    [unroll] for (uint k=0;k<8;k++) result[k] = 0;
    [unroll] for (uint t=0;t<49;t++) {
        float a = exp(scores[t]-peak);
        sum += a;
        [unroll] for (uint k=0;k<8;k++)
            result[k] += values[t*8+k]*a;
    }
    [unroll] for (uint k=0;k<8;k++)
        dst[row*stride+h*8+k] = result[k]/sum;
}
