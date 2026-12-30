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
    return Bytes(std::istreambuf_iterator<char>(f), {});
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
    ComPtr<ID3D12CommandAllocator> commands;
    std::array<ComPtr<ID3D12GraphicsCommandList>, 24> lists;
    std::array<ComPtr<ID3D12Resource>, 24> biases;
    std::vector<Ort::Session> sessions;
    Ort::Allocator alloc{nullptr};
    std::map<std::string, Ort::Value> buffers;
    std::vector<Ort::IoBinding> bindings;
    Ort::MemoryInfo cpu = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
    Ort::AllocatorWithDefaultOptions names;
    std::string image;
    ComPtr<IDXGIAdapter3> adapter;
    static constexpr int batch = 4;

    void checkBudget(UINT64 reserve) {
        DXGI_QUERY_VIDEO_MEMORY_INFO memory{};
        check(adapter->QueryVideoMemoryInfo(0, DXGI_MEMORY_SEGMENT_GROUP_LOCAL, &memory));
        if (memory.CurrentUsage + reserve > memory.Budget)
            throw std::runtime_error("Insufficient local GPU memory budget for Swin attention");
    }

    void setup(const Path &path, int deviceId) {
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
        D3D12_ROOT_PARAMETER p[4]{};
        p[0].ParameterType = p[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_UAV;
        p[1].Descriptor.ShaderRegister = 1;
        p[2].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
        p[3].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
        p[3].Constants.Num32BitValues = 3;
        D3D12_ROOT_SIGNATURE_DESC desc{4, p};
        ComPtr<ID3DBlob> blob;
        check(D3D12SerializeRootSignature(&desc, D3D_ROOT_SIGNATURE_VERSION_1, &blob, nullptr));
        check(device->CreateRootSignature(0, blob->GetBufferPointer(), blob->GetBufferSize(),
                                          IID_PPV_ARGS(&root)));
        auto shader = read(path / "attention.dxil");
        D3D12_COMPUTE_PIPELINE_STATE_DESC state{};
        state.pRootSignature = root.Get();
        state.CS = {shader.data(), shader.size()};
        check(device->CreateComputePipelineState(&state, IID_PPV_ARGS(&pipeline)));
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
        UINT heads = UINT(shape.at(2) / 96);
        UINT grid = UINT(std::sqrt(shape[0] / batch));
        if (heads == 0 || grid == 0 || shape != Shape{batch * grid * grid, 49, 96 * heads} ||
            data.size() != heads * 49 * 49 * sizeof(float))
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
        auto &list = lists[i];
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
        list->Dispatch(UINT(shape[0]), heads, 1);
        list->ResourceBarrier(1, &barrier);
        check(list->Close());
    }

    Runner(const Path &path, const Path &dir, int deviceId) {
        setup(path, deviceId);
        std::vector<Ort::Value *> skips;
        Ort::Value *residual = nullptr, *attn = nullptr;
        for (int i = 0; i <= 24; i++) {

            auto &s =
                sessions.emplace_back(env, (dir / (std::to_string(i) + ".onnx")).c_str(), options);
            const bool startStage = i == 0 || i == 2 || i == 4 || i == 22;
            const size_t expectedInputs = i == 0 ? 1 : (i == 24 ? 6 : 2);
            if (s.GetInputCount() != expectedInputs ||
                (i != 24 && s.GetOutputCount() != (startStage ? 3 : 2)))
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
                io.BindInput(s.GetInputNameAllocated(1, names).get(), *attn);
            }
            if (i == 24) {
                for (size_t k = 0; k < skips.size(); k++)
                    io.BindInput(s.GetInputNameAllocated(k + 2, names).get(), *skips[k]);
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
            residual = &output(0, i % 2 ? "odd" : "even");
            auto &qkv = output(1, "qkv");
            if (s.GetOutputCount() == 3)
                skips.push_back(&output(2, "skip"));
            auto dims = qkv.GetTensorTypeAndShapeInfo().GetShape();
            dims[2] /= 3;
            attn = &buffer("out" + std::to_string(dims[2]), dims);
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

    void run(float *pixels, float **outputs, size_t *sizes, size_t count) {
        checkBudget(512ull << 20);
        int64_t shape[] = {batch, 4, 512, 512};
        auto tensor = Ort::Value::CreateTensor<float>(cpu, pixels, batch * 4 * 512 * 512, shape, 4);
        bindings.front().BindInput(image.c_str(), tensor);
        Ort::RunOptions run;
        for (int i = 0; i < 24; i++) {
            sessions[i].Run(run, bindings[i]);
            ID3D12CommandList *work[] = {lists[i].Get()};
            queue->ExecuteCommandLists(1, work);
        }
        sessions.back().Run(run, bindings.back());
        auto maps = bindings.back().GetOutputValues();
        if (maps.size() != count)
            throw std::runtime_error("Wrong output count");
        for (size_t i = 0; i < count; i++) {
            auto type = maps[i].GetTensorTypeAndShapeInfo();
            if (type.GetElementType() != ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT ||
                type.GetElementCount() != sizes[i])
                throw std::runtime_error("Wrong output size");
            memcpy(outputs[i], maps[i].GetTensorData<float>(), sizes[i] * sizeof(float));
        }
    }
};

static std::mutex guard;
static thread_local std::string error;
static std::unique_ptr<Runner> runner;

extern "C" __declspec(dllexport) const char *
start_swin_v1(const OrtApiBase *base, const wchar_t *path, const wchar_t *parts, int deviceId) {
    std::lock_guard<std::mutex> lock(guard);
    try {
        auto api = base->GetApi(ORT_API_VERSION);
        if (runner)
            throw std::runtime_error("Only one Swin runner at a time");
        if (!api)
            throw std::runtime_error("Wrong ONNX Runtime version");
        Ort::InitApi(api);
        runner = std::make_unique<Runner>(path, parts, deviceId);
        return nullptr;
    } catch (const std::exception &e) {
        error = e.what();
        return error.c_str();
    }
}
extern "C" __declspec(dllexport) const char *predict(float *x, float **outputs, size_t *sizes,
                                                     size_t count) {
    std::lock_guard<std::mutex> lock(guard);
    try {
        if (!runner)
            throw std::runtime_error("Runner not initialized");
        runner->run(x, outputs, sizes, count);
        return nullptr;
    } catch (const std::exception &e) {
        if (runner)
            runner->drainAfterError();
        error = e.what();
        return error.c_str();
    }
}
extern "C" __declspec(dllexport) void stop() {
    std::lock_guard<std::mutex> lock(guard);
    runner.reset();
}
