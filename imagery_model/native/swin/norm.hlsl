// Each 32-thread group normalizes one token. The runner requires waves
// of at least 32 lanes. Keep the row local for both reductions.
RWStructuredBuffer<float> x : register(u0);
RWStructuredBuffer<float> dst : register(u1);
StructuredBuffer<float> scale : register(t0);
StructuredBuffer<float> bias : register(t1);

[numthreads(32, 1, 1)]
void normalizeRow(uint3 group : SV_GroupID, uint tid : SV_GroupIndex) {
    uint side = 12288 / WIDTH;
    uint start = (group.y * side * side + group.x) * WIDTH;
    float values[WIDTH / 32];
    float sum = 0;
    [unroll] for (uint i = 0; i < WIDTH / 32; ++i) {
        values[i] = x[start + i * 32 + tid];
        sum += values[i];
    }
    float mean = WaveActiveSum(sum) / WIDTH;
    float squares = 0;
    [unroll] for (uint i = 0; i < WIDTH / 32; ++i) {
        values[i] -= mean;
        squares = mad(values[i], values[i], squares);
    }
    float inv = rsqrt(WaveActiveSum(squares) / WIDTH + 1e-5f);
    [unroll] for (uint i = 0; i < WIDTH / 32; ++i) {
        uint c = i * 32 + tid;
        dst[start + c] = mad(values[i] * inv, scale[c], bias[c]);
    }
}
