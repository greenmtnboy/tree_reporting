#define NOMINMAX
#define ORT_API_MANUAL_INIT
#include <array>
#include <cmath>
#include <dml_provider_factory.h>
#include <dxgi1_4.h>
#include <filesystem>
#include <fstream>
#include <map>
#include <memory>
#include <mutex>
#include <onnxruntime_cxx_api.h>
#include <stdexcept>
#include <utility>
#include <windows.h>
#include <wrl/client.h>

using Microsoft::WRL::ComPtr;
using Path = std::filesystem::path;
using Shape = std::vector<int64_t>;
using Bytes = std::vector<char>;

static void check(HRESULT hr) {
    if (FAILED(hr))
        throw std::runtime_error("D3D12 failure " + std::to_string(hr));
}

static Bytes read(const Path &path) {
    std::ifstream f(path, std::ios::binary);
    if (!f)
        throw std::runtime_error("Cannot open " + path.string());
    Bytes data(std::filesystem::file_size(path));
    if (!f.read(data.data(), data.size()))
        throw std::runtime_error("Cannot read " + path.string());
    return data;
}

// All sessions and shaders submit to a single queue. Only the original inputs
// and final prediction maps cross the device boundary during inference.
struct Runner {
    Ort::Env env{ORT_LOGGING_LEVEL_ERROR, "swin"};
    Ort::SessionOptions options;
    const OrtDmlApi *dml = nullptr;
    ComPtr<ID3D12CommandQueue> queue;
    ComPtr<ID3D12Device> device;
    ComPtr<ID3D12RootSignature> root;
    ComPtr<ID3D12PipelineState> pipeline;
    bool gridAttention = false;
    ComPtr<ID3D12CommandAllocator> commands;
    std::vector<ComPtr<ID3D12GraphicsCommandList>> lists;
    ComPtr<ID3D12PipelineState> expand, contract, qkvProjection;
    ComPtr<ID3D12PipelineState> qkv384, expand384, fused96;
    std::array<ComPtr<ID3D12PipelineState>, 4> norms;
    std::array<ComPtr<ID3D12Resource>, 24> weights;
    std::array<ComPtr<ID3D12Resource>, 24> biases;
    std::vector<Ort::Session> sessions;
    Ort::Allocator alloc{nullptr};
    std::map<std::string, Ort::Value> buffers;
    std::vector<Ort::IoBinding> bindings;
    Ort::MemoryInfo cpu = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
    Ort::AllocatorWithDefaultOptions names;
    std::string image;
    ComPtr<IDXGIAdapter3> adapter;
    const int batch;

    // Reuse the existing DXGI samples. Exclude setup from the dispatch minimum.
    UINT64 minHeadroom = UINT64_MAX;

    void checkBudget(UINT64 reserve, bool dispatch = false) {
        DXGI_QUERY_VIDEO_MEMORY_INFO memory{};
        check(adapter->QueryVideoMemoryInfo(0, DXGI_MEMORY_SEGMENT_GROUP_LOCAL, &memory));
        const auto free = memory.Budget > memory.CurrentUsage ? memory.Budget - memory.CurrentUsage : 0;
        if (dispatch && free < minHeadroom)
            minHeadroom = free;
        if (free < reserve)
            throw std::runtime_error("Insufficient local GPU memory budget for Swin attention");
    }

    void setup(const Path &path, int deviceId, bool mlp, bool blocks) {
        Ort::ThrowOnError(Ort::GetApi().GetExecutionProviderApi(
            "DML", ORT_API_VERSION, reinterpret_cast<const void **>(&dml)));
        options.DisableMemPattern().SetIntraOpNumThreads(1).SetExecutionMode(ORT_SEQUENTIAL);
        Ort::ThrowOnError(dml->SessionOptionsAppendExecutionProvider_DML(options, deviceId));
        ID3D12CommandQueue *raw = nullptr;
        Ort::ThrowOnError(dml->GetDMLCommandQueue(options, &raw));
        if (!raw)
            throw std::runtime_error("Missing DML queue");
        queue = raw;
        check(queue->GetDevice(IID_PPV_ARGS(&device)));
        ComPtr<IDXGIFactory4> factory;
        check(CreateDXGIFactory1(IID_PPV_ARGS(&factory)));
        check(factory->EnumAdapterByLuid(device->GetAdapterLuid(), IID_PPV_ARGS(&adapter)));
        // Four-window sessions use about 4 GiB. Keep room for a sparse retry.
        checkBudget(6ull << 30);
        check(device->CreateCommandAllocator(queue->GetDesc().Type, IID_PPV_ARGS(&commands)));
        D3D12_ROOT_PARAMETER p[6]{};
        p[0].ParameterType = p[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_UAV;
        p[1].Descriptor.ShaderRegister = 1;
        p[2].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
        p[3].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
        p[3].Constants.Num32BitValues = 3;
        p[4].ParameterType = D3D12_ROOT_PARAMETER_TYPE_UAV;
        p[4].Descriptor.ShaderRegister = 2;
        p[5].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
        p[5].Descriptor.ShaderRegister = 1;
        D3D12_ROOT_SIGNATURE_DESC desc{6, p};
        ComPtr<ID3DBlob> blob;
        check(D3D12SerializeRootSignature(&desc, D3D_ROOT_SIGNATURE_VERSION_1, &blob, nullptr));
        check(device->CreateRootSignature(0, blob->GetBufferPointer(), blob->GetBufferSize(),
                                          IID_PPV_ARGS(&root)));
        auto load = [&](const Path &file, ComPtr<ID3D12PipelineState> &target) {
            auto shader = read(path / file);
            D3D12_COMPUTE_PIPELINE_STATE_DESC state{};
            state.pRootSignature = root.Get();
            state.CS = {shader.data(), shader.size()};
            check(device->CreateComputePipelineState(&state, IID_PPV_ARGS(&target)));
        };
        load(gridAttention ? "grid.dxil" : "attention.dxil", pipeline);
        if (blocks) {
            D3D12_FEATURE_DATA_D3D12_OPTIONS1 features{};
            check(device->CheckFeatureSupport(D3D12_FEATURE_D3D12_OPTIONS1, &features, sizeof(features)));
            if (!features.WaveOps || features.WaveLaneCountMin < 32 || !gridAttention)
                throw std::runtime_error("Native stages need grid attention and at least 32 wave lanes");
            load("qkv.dxil", qkvProjection);
            if (std::filesystem::exists(path / "fused96.dxil"))
                load("fused96.dxil", fused96);
            // Older shader directories can still use the generic projections.
            if (std::filesystem::exists(path / "qkv384.dxil") &&
                std::filesystem::exists(path / "expand384.dxil")) {
                load("qkv384.dxil", qkv384);
                load("expand384.dxil", expand384);
            }
            for (int i = 0; i < 4; i++)
                load("norm" + std::to_string(96 << i) + ".dxil", norms[i]);
        }
        if (mlp || blocks) {
            load("mlp1.dxil", expand);
            load("mlp0.dxil", contract);
        }
    }

    Ort::Value &buffer(std::string key, Shape shape) {
        if (!buffers.count(key)) {
            buffers.emplace(key,
                            Ort::Value::CreateTensor<float>(alloc, shape.data(), shape.size()));
        }
        auto &result = buffers.at(key);
        if (result.GetTensorTypeAndShapeInfo().GetShape() != shape)
            throw std::runtime_error("Inconsistent shape for " + key);
        return result;
    }

    UINT64 address(Ort::Value &value) {
        ComPtr<ID3D12Resource> r;
        Ort::ThrowOnError(
            dml->GetD3D12ResourceFromAllocation(alloc, value.GetTensorMutableRawData(), &r));
        return r->GetGPUVirtualAddress();
    }

    void record(int i, const Bytes &data, Ort::Value &qkv, Ort::Value &out) {
        auto shape = qkv.GetTensorTypeAndShapeInfo().GetShape();
        if (shape.size() != (gridAttention ? 4 : 3))
            throw std::runtime_error("Unexpected QKV rank");
        UINT heads = UINT(shape.back() / 96);
        UINT side = UINT(shape.at(1));
        UINT grid = gridAttention ? (side + 6) / 7 : UINT(std::sqrt(shape[0] / batch));
        Shape expected = gridAttention ? Shape{batch, side, side, 96 * heads}
                                       : Shape{batch * grid * grid, 49, 96 * heads};
        if (heads == 0 || grid == 0 || shape != expected ||
            (gridAttention && side * heads != 384) ||
            data.size() != heads * (49 * 49 + (gridAttention ? 64 : 0)) * sizeof(float))
            throw std::runtime_error("Unexpected QKV or bias dimensions");
        D3D12_HEAP_PROPERTIES heap{D3D12_HEAP_TYPE_UPLOAD};
        D3D12_RESOURCE_DESC desc{
            D3D12_RESOURCE_DIMENSION_BUFFER, 0, data.size(), 1, 1, 1, DXGI_FORMAT_UNKNOWN, {1, 0},
            D3D12_TEXTURE_LAYOUT_ROW_MAJOR};
        check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc,
                                              D3D12_RESOURCE_STATE_GENERIC_READ, nullptr,
                                              IID_PPV_ARGS(&biases[i])));
        void *ptr;
        check(biases[i]->Map(0, nullptr, &ptr));
        memcpy(ptr, data.data(), data.size());
        biases[i]->Unmap(0, nullptr);
        // Reuse the recorded dispatch. The CPU readback at the end of the
        // previous batch guarantees completion before the next submission.
        auto &list = lists.emplace_back();
        check(device->CreateCommandList(0, queue->GetDesc().Type, commands.Get(), pipeline.Get(),
                                        IID_PPV_ARGS(&list)));
        D3D12_RESOURCE_BARRIER barrier{};
        barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_UAV;
        list->ResourceBarrier(1, &barrier);
        list->SetComputeRootSignature(root.Get());
        list->SetComputeRootUnorderedAccessView(0, address(qkv));
        list->SetComputeRootUnorderedAccessView(1, address(out));
        list->SetComputeRootShaderResourceView(2, biases[i]->GetGPUVirtualAddress());
        UINT params[] = {heads, grid, UINT(i % 2)};
        list->SetComputeRoot32BitConstants(3, 3, params, 0);
        list->Dispatch(batch * grid * grid, heads, 1);
        list->ResourceBarrier(1, &barrier);
        check(list->Close());
    }

    // Upload once. Serving these matrices from host memory every dispatch
    // would add about 126 MB of PCIe traffic per four windows.
    void upload(const Bytes &data, ComPtr<ID3D12Resource> &dest) {
        D3D12_RESOURCE_DESC desc{
            D3D12_RESOURCE_DIMENSION_BUFFER, 0, data.size(), 1, 1, 1, DXGI_FORMAT_UNKNOWN, {1, 0},
            D3D12_TEXTURE_LAYOUT_ROW_MAJOR};
        D3D12_HEAP_PROPERTIES heap{D3D12_HEAP_TYPE_UPLOAD};
        ComPtr<ID3D12Resource> staging;
        check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc,
                                              D3D12_RESOURCE_STATE_GENERIC_READ, nullptr,
                                              IID_PPV_ARGS(&staging)));
        void *ptr;
        check(staging->Map(0, nullptr, &ptr));
        memcpy(ptr, data.data(), data.size());
        staging->Unmap(0, nullptr);
        heap.Type = D3D12_HEAP_TYPE_DEFAULT;
        check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc,
                                              D3D12_RESOURCE_STATE_COPY_DEST, nullptr,
                                              IID_PPV_ARGS(&dest)));
        ComPtr<ID3D12GraphicsCommandList> copy;
        check(device->CreateCommandList(0, queue->GetDesc().Type, commands.Get(), nullptr,
                                        IID_PPV_ARGS(&copy)));
        copy->CopyResource(dest.Get(), staging.Get());
        D3D12_RESOURCE_BARRIER barrier{};
        barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
        barrier.Transition = {dest.Get(), 0, D3D12_RESOURCE_STATE_COPY_DEST,
                              D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE};
        copy->ResourceBarrier(1, &barrier);
        check(copy->Close());
        ComPtr<ID3D12Fence> fence;
        check(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence)));
        ID3D12CommandList *work[] = {copy.Get()};
        queue->ExecuteCommandLists(1, work);
        check(queue->Signal(fence.Get(), 1));
        check(fence->SetEventOnCompletion(1, nullptr));
    }

    Ort::Value &recordMlp(const Path &dir, int i, Ort::Value &residual, Ort::Value &attn) {
        auto prefix = dir / ("mlp" + std::to_string(i));
        auto &s = sessions.emplace_back(env, (prefix.wstring() + L".onnx").c_str(), options);
        if (s.GetInputCount() != 2 || s.GetOutputCount() != 2)
            throw std::runtime_error("Invalid MLP partition boundary");
        auto &io = bindings.emplace_back(s);
        io.BindInput(s.GetInputNameAllocated(0, names).get(), residual);
        io.BindInput(s.GetInputNameAllocated(1, names).get(), attn);
        auto shape = residual.GetTensorTypeAndShapeInfo().GetShape();
        UINT width = UINT(shape.at(3));
        if ((width != 96 && width != 192 && width != 384 && width != 768) ||
            shape != Shape{batch, 12288 / width, 12288 / width, width})
            throw std::runtime_error("Invalid MLP shape");
        auto key = std::to_string(width);
        auto &skip = buffer("skipMlp" + key, shape);
        auto &norm = buffer("norm" + key, shape);
        auto &out = buffer("mlp" + key, shape);
        io.BindOutput(s.GetOutputNameAllocated(0, names).get(), skip);
        io.BindOutput(s.GetOutputNameAllocated(1, names).get(), norm);
        UINT rows = UINT(batch * shape[1] * shape[2]);
        auto &hidden = buffer("hidden" + key, {rows, 4 * width});
        auto data = read(prefix.wstring() + L".bin");
        if (data.size() != (8 * width * width + 5 * width) * sizeof(float))
            throw std::runtime_error("Invalid MLP weights");
        upload(data, weights[i]);

        auto &list = lists.emplace_back();
        check(device->CreateCommandList(0, queue->GetDesc().Type, commands.Get(), nullptr,
                                        IID_PPV_ARGS(&list)));
        list->SetComputeRootSignature(root.Get());
        list->SetComputeRootUnorderedAccessView(4, address(skip));
        auto ptr = weights[i]->GetGPUVirtualAddress();
        D3D12_RESOURCE_BARRIER barrier{};
        barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_UAV;
        list->ResourceBarrier(1, &barrier);
        auto project = [&](ID3D12PipelineState *state, Ort::Value &x, Ort::Value &y, UINT k, UINT n) {
            list->SetPipelineState(state);
            list->SetComputeRootUnorderedAccessView(0, address(x));
            list->SetComputeRootUnorderedAccessView(1, address(y));
            list->SetComputeRootShaderResourceView(2, ptr);
            ptr += k * n * sizeof(float);
            list->SetComputeRootShaderResourceView(5, ptr);
            ptr += n * sizeof(float);
            UINT params[] = {k, n};
            list->SetComputeRoot32BitConstants(3, 2, params, 0);
            list->Dispatch((n + 63) / 64, rows / 64, 1);
            list->ResourceBarrier(1, &barrier);
        };
        project(expand.Get(), norm, hidden, width, 4 * width);
        project(contract.Get(), hidden, out, 4 * width, width);
        check(list->Close());
        return out;
    }

    // Record all blocks at one resolution together. Only the input stem,
    // patch merging between stages and the final prediction heads use ORT.
    void recordStage(const Path &dir, int stage, int first, int count, Ort::Value &features) {
        UINT width = 96 << stage, side = 128 >> stage;
        UINT rows = batch * side * side, heads = width / 32, grid = (side + 6) / 7;
        Shape shape{batch, side, side, width};
        if (features.GetTensorTypeAndShapeInfo().GetShape() != shape)
            throw std::runtime_error("Unexpected stage shape");
        auto key = std::to_string(width);
        auto &norm = buffer("norm" + key, shape);
        auto &skip = buffer("skip" + key, shape);
        auto &attn = buffer("attention" + key, shape);
        auto &qkv = buffer("qkv" + key, {rows, 3 * width});
        const bool fuse = width == 96 && fused96;
        // The fused kernel keeps its hidden activations in group shared memory.
        auto *hidden = fuse ? nullptr : &buffer("hidden" + key, {rows, 4 * width});
        const auto blockBytes = (4 * width * width + 8 * width) * sizeof(float);
        const auto mlpBytes = (8 * width * width + 5 * width) * sizeof(float);
        // Upload before opening the replay list. The copy and replay lists
        // share an allocator, which permits only one recording at a time.
        for (int j = 0; j < count; ++j) {
            int index = first + j;
            auto name = std::to_string(index) + ".bin";
            auto data = read(dir / ("block" + name));
            auto mlp = read(dir / ("mlp" + name));
            auto bias = read(dir / name);
            if (data.size() != blockBytes || mlp.size() != mlpBytes ||
                bias.size() != heads * (49 * 49 + 64) * sizeof(float))
                throw std::runtime_error("Invalid block weights");
            data.reserve(blockBytes + mlpBytes + bias.size());
            data.insert(data.end(), mlp.begin(), mlp.end());
            data.insert(data.end(), bias.begin(), bias.end());
            upload(data, weights[index]);
        }

        auto &list = lists.emplace_back();
        check(device->CreateCommandList(0, queue->GetDesc().Type, commands.Get(), nullptr,
                                        IID_PPV_ARGS(&list)));
        list->SetComputeRootSignature(root.Get());
        D3D12_RESOURCE_BARRIER barrier{};
        barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_UAV;
        list->ResourceBarrier(1, &barrier);
        UINT64 ptr = 0;
        auto bind = [&](ID3D12PipelineState *state, Ort::Value &x, Ort::Value &y) {
            list->SetPipelineState(state);
            list->SetComputeRootUnorderedAccessView(0, address(x));
            list->SetComputeRootUnorderedAccessView(1, address(y));
        };
        auto params = [&](UINT weightsCount, UINT biasCount) {
            list->SetComputeRootShaderResourceView(2, ptr);
            ptr += weightsCount * sizeof(float);
            list->SetComputeRootShaderResourceView(5, ptr);
            ptr += biasCount * sizeof(float);
        };
        auto normalize = [&](Ort::Value &input) {
            bind(norms[stage].Get(), input, norm);
            params(width, width);
            list->Dispatch(side * side, batch, 1);
            list->ResourceBarrier(1, &barrier);
        };
        auto project = [&](ID3D12PipelineState *state, Ort::Value &x, Ort::Value &y,
                           UINT k, UINT n, Ort::Value *residual = nullptr) {
            // Only stage 3 widens 384 channels. Keep the residual paths
            // on their 64-row tiles, including the 1536 -> 384 contraction.
            const bool wide = k == 384 && qkv384 && !residual &&
                              (n == 3 * k || n == 4 * k);
            if (wide)
                state = n == 3 * k ? qkv384.Get() : expand384.Get();
            bind(state, x, y);
            if (residual)
                list->SetComputeRootUnorderedAccessView(4, address(*residual));
            params(k * n, n);
            UINT dims[] = {k, n};
            list->SetComputeRoot32BitConstants(3, 2, dims, 0);
            list->Dispatch((n + 63) / 64, rows / (wide ? 128 : 64), 1);
            list->ResourceBarrier(1, &barrier);
        };
        for (int j = 0; j < count; ++j) {
            int index = first + j;
            ptr = weights[index]->GetGPUVirtualAddress();
            auto biasAddress = ptr + blockBytes + mlpBytes;

            normalize(features);
            project(qkvProjection.Get(), norm, qkv, width, 3 * width);
            bind(pipeline.Get(), qkv, attn);
            list->SetComputeRootShaderResourceView(2, biasAddress);
            UINT dims[] = {heads, grid, UINT(j % 2)};
            list->SetComputeRoot32BitConstants(3, 3, dims, 0);
            list->Dispatch(batch * grid * grid, heads, 1);
            list->ResourceBarrier(1, &barrier);
            project(contract.Get(), attn, skip, width, width, &features);
            normalize(skip);
            // The previous features have been consumed by the first residual.
            if (fuse) {
                bind(fused96.Get(), norm, features);
                list->SetComputeRootUnorderedAccessView(4, address(skip));
                // Bind W1 and b1. The shader indexes W2 and b2 in the same
                // packed allocation. Advance over both projections together.
                params(4 * width * width, 4 * width + 4 * width * width + width);
                list->Dispatch(1, rows / 32, 1);
                list->ResourceBarrier(1, &barrier);
            } else {
                project(expand.Get(), norm, *hidden, width, 4 * width);
                project(contract.Get(), *hidden, features, 4 * width, width, &skip);
            }
            if (ptr != biasAddress)
                throw std::runtime_error("Invalid block parameter offset");
        }
        check(list->Close());
    }

    // Native blocks have a fixed batch per runner. Learn the actual map
    // shapes from the first pair, since the exported heads can be dynamic.
    Ort::IoBinding gpuHeads{nullptr};
    std::vector<size_t> mapSizes;
    ComPtr<ID3D12Resource> staging;
    std::array<ComPtr<ID3D12GraphicsCommandList>, 2> copies;
    ComPtr<ID3D12Fence> completed;
    UINT64 sequence = 0;

    void prepareReadback(const std::vector<Ort::Value> &maps) {
        size_t bytes = 0;
        mapSizes.resize(maps.size());
        std::vector<ComPtr<ID3D12Resource>> sources(maps.size());
        for (size_t i = 0; i < maps.size(); ++i) {
            auto type = maps[i].GetTensorTypeAndShapeInfo();
            auto &out = buffer("result" + std::to_string(i), type.GetShape());
            gpuHeads.BindOutput(sessions.back().GetOutputNameAllocated(i, names).get(), out);
            Ort::ThrowOnError(dml->GetD3D12ResourceFromAllocation(
                alloc, out.GetTensorMutableRawData(), &sources[i]));
            mapSizes[i] = type.GetElementCount();
            bytes += mapSizes[i] * sizeof(float);
        }
        D3D12_RESOURCE_DESC desc{D3D12_RESOURCE_DIMENSION_BUFFER, 0, 2 * bytes, 1, 1, 1,
                                 DXGI_FORMAT_UNKNOWN, {1, 0}, D3D12_TEXTURE_LAYOUT_ROW_MAJOR};
        ComPtr<ID3D12Resource> destination;
        D3D12_HEAP_PROPERTIES heap{D3D12_HEAP_TYPE_READBACK};
        check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc,
                                              D3D12_RESOURCE_STATE_COPY_DEST, nullptr,
                                              IID_PPV_ARGS(&destination)));
        check(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&completed)));

        // The tensors in buffers own the sources. Buffers decay to COMMON
        // between submissions and promote to COPY_SOURCE on use.
        size_t offset = 0;
        for (auto &list : copies) {
            check(device->CreateCommandList(0, queue->GetDesc().Type, commands.Get(), nullptr,
                                            IID_PPV_ARGS(&list)));
            for (size_t i = 0; i < maps.size(); ++i) {
                size_t size = mapSizes[i] * sizeof(float);
                list->CopyBufferRegion(destination.Get(), offset, sources[i].Get(), 0, size);
                offset += size;
            }
            check(list->Close());
        }
        staging = std::move(destination);
    }

    void setupStages(const Path &dir) {
        constexpr int counts[] = {2, 2, 18, 2};
        std::vector<Ort::Value *> inputs;
        int first = 0;
        for (int i = 0; i < 4; i++) {
            auto path = dir / ("stage" + std::to_string(i) + ".onnx");
            auto &s = sessions.emplace_back(env, path.c_str(), options);
            if (s.GetInputCount() != 1 || s.GetOutputCount() != (i ? 1 : 2))
                throw std::runtime_error("Unexpected stage boundary");
            auto &io = bindings.emplace_back(s);
            if (i == 0) {
                if (s.GetInputTypeInfo(0).GetTensorTypeAndShapeInfo().GetShape() !=
                    Shape{batch, 4, 512, 512})
                    throw std::runtime_error("Invalid input shape");
                alloc = Ort::Allocator(
                    s, Ort::MemoryInfo("DML", OrtDeviceAllocator, 0, OrtMemTypeDefault));
                image = s.GetInputNameAllocated(0, names).get();
                auto &detail = buffer("detail", {batch, 64, 256, 256});
                io.BindOutput(s.GetOutputNameAllocated(1, names).get(), detail);
                inputs.push_back(&detail);
            } else {
                io.BindInput(s.GetInputNameAllocated(0, names).get(), *inputs.back());
            }
            auto shape = s.GetOutputTypeInfo(0).GetTensorTypeAndShapeInfo().GetShape();
            auto &features = buffer("stage" + std::to_string(i), shape);
            io.BindOutput(s.GetOutputNameAllocated(0, names).get(), features);
            recordStage(dir, i, first, counts[i], features);
            first += counts[i];
            inputs.push_back(&features);
        }
        auto &s = sessions.emplace_back(env, (dir / "24.onnx").c_str(), options);
        if (s.GetInputCount() != inputs.size())
            throw std::runtime_error("Unexpected feature pyramid");
        auto &io = bindings.emplace_back(s);
        gpuHeads = Ort::IoBinding(s);
        // The last stage is the first input, followed by detail and stages 0..2.
        for (size_t i = 0; i < inputs.size(); ++i) {
            auto name = s.GetInputNameAllocated(i, names);
            auto &input = i ? *inputs[i - 1] : *inputs.back();
            io.BindInput(name.get(), input);
            gpuHeads.BindInput(name.get(), input);
        }
        for (size_t i = 0; i < s.GetOutputCount(); ++i)
            io.BindOutput(s.GetOutputNameAllocated(i, names).get(), cpu);
    }

    Runner(const Path &path, const Path &dir, int deviceId, int windows) : batch(windows) {
        const bool mlp = std::filesystem::exists(dir / "mlp0.onnx");
        gridAttention = std::filesystem::exists(dir / "grid");
        const bool blocks = std::filesystem::exists(dir / "stage0.onnx");
        if (batch != 4 && (!blocks || (batch != 1 && batch != 2)))
            throw std::runtime_error("Unsupported Swin batch size");
        setup(path, deviceId, mlp, blocks);
        if (blocks) {
            setupStages(dir);
            return;
        }
        std::vector<Ort::Value *> skips;
        Ort::Value *residual = nullptr, *attn = nullptr;
        for (int i = 0; i <= 24; i++) {
            if (mlp && i)
                residual = &recordMlp(dir, i - 1, *residual, *attn);

            auto &s =
                sessions.emplace_back(env, (dir / (std::to_string(i) + ".onnx")).c_str(), options);
            const bool startStage = i == 0 || i == 2 || i == 4 || i == 22;
            const size_t boundary = mlp ? 1 : 2;
            const size_t expectedInputs = i == 0 ? 1 : boundary + (i == 24 ? 4 : 0);
            const bool passThrough = mlp && i > 0;
            const size_t expectedOutputs = (startStage ? 3 : 2) - passThrough;
            if (s.GetInputCount() != expectedInputs ||
                (i != 24 && s.GetOutputCount() != expectedOutputs))
                throw std::runtime_error("Unexpected partition boundary");
            if (i == 0 && s.GetInputTypeInfo(0).GetTensorTypeAndShapeInfo().GetShape() !=
                              Shape{batch, 4, 512, 512})
                throw std::runtime_error("Invalid input shape");
            auto &io = bindings.emplace_back(s);
            if (!i) {
                alloc = Ort::Allocator(
                    s, Ort::MemoryInfo("DML", OrtDeviceAllocator, 0, OrtMemTypeDefault));
                image = s.GetInputNameAllocated(0, names).get();
            } else {
                io.BindInput(s.GetInputNameAllocated(0, names).get(), *residual);
                if (!mlp)
                    io.BindInput(s.GetInputNameAllocated(1, names).get(), *attn);
            }
            if (i == 24) {
                for (size_t k = 0; k < skips.size(); k++)
                    io.BindInput(s.GetInputNameAllocated(k + boundary, names).get(), *skips[k]);
                for (size_t k = 0; k < s.GetOutputCount(); k++)
                    io.BindOutput(s.GetOutputNameAllocated(k, names).get(), cpu);
                break;
            }
            auto output = [&](size_t k, std::string name) -> Ort::Value & {
                auto dims = s.GetOutputTypeInfo(k).GetTensorTypeAndShapeInfo().GetShape();
                auto &val = buffer(name + std::to_string(dims.back()), dims);
                io.BindOutput(s.GetOutputNameAllocated(k, names).get(), val);
                return val;
            };
            // The input residual is still live when the next is produced.
            // Alternate two buffers per width. QKV and attention outputs each
            // have just one consumer and can be reused across the stage.
            if (passThrough && startStage)
                skips.push_back(residual);
            if (!passThrough || startStage)
                residual = &output(0, i % 2 ? "odd" : "even");
            auto &qkv = output(passThrough && !startStage ? 0 : 1, "qkv");
            if (s.GetOutputCount() == 3)
                skips.push_back(&output(2, "skip"));
            auto dims = qkv.GetTensorTypeAndShapeInfo().GetShape();
            dims.back() /= 3;
            attn = &buffer("out" + std::to_string(dims.back()), dims);
            record(i, read(dir / (std::to_string(i) + ".bin")), qkv, *attn);
        }
    }

    void drainAfterError() noexcept {
        // The normal readback synchronizes the queue. If a partition threw
        // before readback, finish already-submitted work before freeing its
        // buffers. A removed device can no longer accept a fence signal.
        ComPtr<ID3D12Fence> fence;
        if (SUCCEEDED(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence))) &&
            SUCCEEDED(queue->Signal(fence.Get(), 1))) {
            fence->SetEventOnCompletion(1, nullptr);
        }
    }

    const size_t inputFloats = batch * 4 * 512 * 512;

    void bindInput(float *pixels) {
        int64_t shape[] = {batch, 4, 512, 512};
        auto tensor = Ort::Value::CreateTensor<float>(cpu, pixels, inputFloats, shape, 4);
        bindings.front().BindInput(image.c_str(), tensor);
    }

    void run(float *pixels, float **outputs, size_t *sizes, size_t count, bool pair) {
        checkBudget(512ull << 20, true);
        bindInput(pixels);
        if (!pair) {
            dispatch(nullptr, outputs, sizes, count, 0);
            return;
        }
        if (staging) {
            runPair(pixels + inputFloats, outputs, sizes, count);
        } else {
            dispatch(pixels + inputFloats, outputs, sizes, count, 0);
            checkBudget(512ull << 20, true);
            dispatch(nullptr, outputs, sizes, count, 1);
        }
        // Both sets of results belong to the caller. Validate them before
        // returning to Python so any error retries the entire request.
        for (size_t k = 0; k < count; ++k)
            for (size_t j = 0; j < 2 * sizes[k]; ++j)
                if (!std::isfinite(outputs[k][j]))
                    throw std::runtime_error("Non-finite shader output");
    }

    void backbone(Ort::RunOptions &run) {
        for (size_t i = 0; i < lists.size(); i++) {
            sessions[i].Run(run, bindings[i]);
            ID3D12CommandList *work[] = {lists[i].Get()};
            queue->ExecuteCommandLists(1, work);
        }
    }

    void runPair(float *next, float **outputs, size_t *sizes, size_t count) {
        if (count != mapSizes.size())
            throw std::runtime_error("Wrong output count");
        for (size_t i = 0; i < count; ++i)
            if (sizes[i] != mapSizes[i])
                throw std::runtime_error("Wrong output size");

        Ort::RunOptions run;
        auto submitHeads = [&](size_t half) {
            sessions.back().Run(run, gpuHeads);
            ID3D12CommandList *work[] = {copies[half].Get()};
            queue->ExecuteCommandLists(1, work);
        };
        auto wait = [&]() {
            check(completed->SetEventOnCompletion(sequence, nullptr));
            if (completed->GetCompletedValue() == UINT64_MAX)
                throw std::runtime_error("Device removed during Swin readback");
        };

        // Wait only for the recorded backbone lists before replaying them.
        // The first heads and copy can run while we submit the second batch.
        backbone(run);
        bindInput(next);
        check(queue->Signal(completed.Get(), ++sequence));
        submitHeads(0);
        wait();

        // Queue order protects the shared output tensors until the first
        // copy finishes. Wait for both copies before mapping the buffer.
        checkBudget(512ull << 20, true);
        backbone(run);
        submitHeads(1);
        check(queue->Signal(completed.Get(), ++sequence));
        wait();

        void *ptr;
        check(staging->Map(0, nullptr, &ptr));
        auto src = static_cast<const float *>(ptr);
        for (size_t half = 0; half < 2; ++half)
            for (size_t i = 0; i < count; ++i) {
                memcpy(outputs[i] + half * sizes[i], src, sizes[i] * sizeof(float));
                src += sizes[i];
            }
        D3D12_RANGE written{0, 0};
        staging->Unmap(0, &written);
    }

    void dispatch(float *next, float **outputs, size_t *sizes, size_t count, size_t offset) {
        Ort::RunOptions run;
        backbone(run);
        // Stage 0 has already submitted its work to our shared queue. Stage
        // the next input while the backbone runs, before the final session
        // waits for readback. Only the input binding changes here.
        if (next)
            bindInput(next);
        sessions.back().Run(run, bindings.back());
        auto maps = bindings.back().GetOutputValues();
        if (maps.size() != count)
            throw std::runtime_error("Wrong output count");
        for (size_t i = 0; i < count; i++) {
            auto type = maps[i].GetTensorTypeAndShapeInfo();
            if (type.GetElementType() != ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT ||
                type.GetElementCount() != sizes[i])
                throw std::runtime_error("Wrong output size");
            memcpy(outputs[i] + offset * sizes[i], maps[i].GetTensorData<float>(),
                   sizes[i] * sizeof(float));
        }
        if (offset && gpuHeads)
            prepareReadback(maps);
    }
};

static std::mutex guard;
static thread_local std::string error;
static std::unique_ptr<Runner> runner;

extern "C" __declspec(dllexport) const char *
start_swin_v2(const OrtApiBase *base, const wchar_t *path, const wchar_t *parts, int deviceId,
              int batch) {
    std::lock_guard<std::mutex> lock(guard);
    try {
        auto api = base->GetApi(ORT_API_VERSION);
        if (runner)
            throw std::runtime_error("Only one Swin runner at a time");
        if (!api)
            throw std::runtime_error("Wrong ONNX Runtime version");
        Ort::InitApi(api);
        runner = std::make_unique<Runner>(path, parts, deviceId, batch);
        return nullptr;
    } catch (const std::exception &e) {
        error = e.what();
        return error.c_str();
    }
}
extern "C" __declspec(dllexport) const char *
start_swin_v1(const OrtApiBase *base, const wchar_t *path, const wchar_t *parts, int deviceId) {
    return start_swin_v2(base, path, parts, deviceId, 4);
}

static const char *predictImpl(float *x, float **outputs, size_t *sizes, size_t count, bool pair) {
    std::lock_guard<std::mutex> lock(guard);
    try {
        if (!runner)
            throw std::runtime_error("Runner not initialized");
        runner->run(x, outputs, sizes, count, pair);
        return nullptr;
    } catch (const std::exception &e) {
        if (runner)
            runner->drainAfterError();
        error = e.what();
        return error.c_str();
    }
}
extern "C" __declspec(dllexport) const char *predict(float *x, float **outputs, size_t *sizes,
                                                     size_t count) {
    return predictImpl(x, outputs, sizes, count, false);
}
// Same per-dispatch float counts as predict. The caller supplies two
// contiguous batches of input and twice that capacity in each output.
extern "C" __declspec(dllexport) const char *predict_pair(float *x, float **outputs, size_t *sizes,
                                                          size_t count) {
    return predictImpl(x, outputs, sizes, count, true);
}
extern "C" __declspec(dllexport) UINT64 swin_min_headroom() {
    std::lock_guard<std::mutex> lock(guard);
    return runner ? runner->minHeadroom : UINT64_MAX;
}
extern "C" __declspec(dllexport) void stop() {
    std::lock_guard<std::mutex> lock(guard);
    runner.reset();
}
