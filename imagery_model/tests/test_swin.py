"""Bulk prediction contracts that do not require a Windows GPU."""

import ctypes as ct
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest

from tree_predictions import bulk_predict, point_predict

torch = pytest.importorskip("torch")
from tree_predictions import swin_native  # noqa: E402


def fake_runner():
    runner = object.__new__(swin_native.Swin)
    runner.closed = False
    runner.batch = swin_native.BATCH
    runner.outputs = {"center_logits": np.empty((swin_native.BATCH, 2), np.float32)}
    return runner


@pytest.mark.parametrize("count", range(1, 9))
def test_shader_trims_only_padding_and_returns_owned_rows(count):
    runner = fake_runner()
    seen = []

    def dispatch(x):
        assert x.shape == (swin_native.BATCH, 4, 512, 512)
        assert x.flags.c_contiguous
        seen.extend(x[:, 0, 0, 0])
        runner.outputs["center_logits"][:] = x[:, 0, 0, :1]

    runner._dispatch = dispatch
    if count < 8:
        runner._predict_pair = lambda *args: pytest.fail("partial batches need padding")
    order = np.arange(count, 0, -1, dtype=np.float32)
    x = np.broadcast_to(order[:, None, None, None], (count, 4, 512, 512))
    output = runner.run(x)["center_logits"]
    assert seen == order.tolist() + [0] * (-count % swin_native.BATCH)
    runner.outputs["center_logits"].fill(-1)
    np.testing.assert_array_equal(output, np.repeat(order[:, None], 2, axis=1))


def test_paired_dispatch_writes_all_maps_in_order_to_private_memory():
    runner = fake_runner()
    runner.outputs["candidate_floor"] = np.empty(4, dtype=np.float32)
    calls = []

    def pair(address, outputs, sizes, count):
        calls.append(count)
        assert list(sizes) == [8, 4]  # per four-window dispatch
        x = np.ctypeslib.as_array((ct.c_float * (8 * 4 * 512 * 512)).from_address(address))
        values = x[::4 * 512 * 512]
        for i, width in enumerate((2, 1)):
            out = np.ctypeslib.as_array((ct.c_float * (8 * width)).from_address(outputs[i]))
            out[:] = np.repeat(values + i, width)

    runner._predict_pair = pair
    order = np.arange(8, 0, -1, dtype=np.float32)
    x = np.broadcast_to(order[:, None, None, None], (8, 4, 512, 512))
    result = runner.run(x)
    runner.run(x[::-1])
    assert calls == [2, 2]
    np.testing.assert_array_equal(result["center_logits"], np.repeat(order[:, None], 2, axis=1))
    np.testing.assert_array_equal(result["candidate_floor"], order + 1)


@pytest.mark.parametrize("batch", [1, 2, 4])
def test_native_pair_slices_keep_all_eight_windows_in_order(batch):
    runner = fake_runner()
    runner.batch = batch
    runner.outputs = {"score": np.empty(batch, np.float32)}
    calls = []

    def pair(address, outputs, sizes, count):
        assert count == 1 and sizes[0] == batch
        rows = 2 * batch
        x = np.ctypeslib.as_array((ct.c_float * (rows * 4 * 512 * 512)).from_address(address))
        y = np.ctypeslib.as_array((ct.c_float * rows).from_address(outputs[0]))
        y[:] = x.reshape(rows, -1)[:, 0]
        calls.append(y.copy())

    runner._predict_pair = pair
    order = np.arange(8, dtype=np.float32)[::-1]
    x = np.broadcast_to(order[:, None, None, None], (8, 4, 512, 512))
    result = runner.run(x)
    assert len(calls) == 4 // batch
    np.testing.assert_array_equal(result["score"], order)
    np.testing.assert_array_equal(np.concatenate(calls), order)


def test_swin_batch_requires_native_blocks(tmp_path):
    with pytest.raises(SystemExit, match="--swin-batch-size requires --swin-native-blocks"):
        bulk_predict.main(["predict", "--out", str(tmp_path), "--swin-batch-size", "1"])


def test_optional_headroom_export():
    runner = fake_runner()
    runner.lib = SimpleNamespace()
    assert runner.min_headroom_bytes() is None  # older DLL
    runner.lib.swin_min_headroom = lambda: 2**64 - 1
    assert runner.min_headroom_bytes() is None  # no dispatch yet
    runner.lib.swin_min_headroom = lambda: 8 * 2**30
    assert runner.min_headroom_bytes() == 8 * 2**30


def test_shader_rejects_nonfinite_results():
    runner = fake_runner()
    runner._dispatch = lambda x: runner.outputs["center_logits"].fill(np.nan)
    with pytest.raises(RuntimeError, match="Non-finite"):
        runner.run(np.zeros((1, 4, 512, 512), np.float32))


@pytest.mark.parametrize("paired, batch", [(False, 4), (True, 4), (True, 2), (True, 1)])
def test_native_failure_releases_once_and_retries_all_windows(tmp_path, capsys, paired, batch):
    from tree_predictions.prediction_profile import PredictionProfile

    backend = point_predict.OnnxNetwork(None, tmp_path, "test")
    backend.swin = fake_runner()
    backend.profile = PredictionProfile()
    events = []

    def dispatch(x):
        events.append("shader")
        if events.count("shader") == 2:
            raise RuntimeError("out of GPU memory")
        backend.swin.outputs["center_logits"].fill(1)

    def failed_pair(*args):
        events.append("pair")
        return b"out of GPU memory" if events.count("pair") == 4 // batch else None

    if paired:
        backend.swin.batch = batch
        backend.swin.outputs["center_logits"] = np.empty((batch, 2), np.float32)
        backend.swin._predict_pair = failed_pair
    else:
        backend.swin._dispatch = dispatch
    backend.swin.lib = SimpleNamespace(
        stop=lambda: events.append("stop"), swin_min_headroom=lambda: 420 * 2**20
    )

    def run(keys, inputs):
        events.append(("sparse", len(inputs["image"])))
        return [inputs["image"][:, 0, 0, 0]]

    backend.sessions[((30, 196), 512, True, True)] = SimpleNamespace(run=run), ["scores"]
    count = 8 if paired else 6
    x = torch.arange(count, dtype=torch.float32)[:, None, None, None].expand(count, 4, 512, 512)
    for _ in range(2):
        result = backend(x, (30, 196), ranked=True, sparse=True)
        torch.testing.assert_close(result["scores"], x[:, 0, 0, 0])
    backend.close_swin()
    native = ["pair"] * (4 // batch) if paired else ["shader", "shader"]
    assert events == [*native, "stop", ("sparse", count), ("sparse", count)]
    assert "out of GPU memory" in capsys.readouterr().err
    assert backend.profile.report()["min_local_headroom_mib"] == 420
    assert backend.profile.calls == 2


def test_concurrent_workers_own_outputs_and_dense_bypasses_shader(tmp_path):
    backend = point_predict.OnnxNetwork(None, tmp_path, "test")
    backend.swin = fake_runner()

    def dispatch(x):
        assert backend.lock.locked()
        backend.swin.outputs["center_logits"].fill(x[0, 0, 0, 0])

    backend.swin._dispatch = dispatch
    x = torch.zeros(1, 4, 512, 512)
    with ThreadPoolExecutor(max_workers=3) as pool:
        calls = [pool.submit(backend, x + i, (30, 196), ranked=True, sparse=True) for i in range(6)]
    for i, call in enumerate(calls):
        assert (call.result()["center_logits"] == i).all()
    session = SimpleNamespace(run=lambda *a: [np.array([123])])
    backend.sessions[((30, 196), 512, True, False)] = session, ["scores"]
    assert backend(x, (30, 196), ranked=True)["scores"].item() == 123


def test_insufficient_budget_keeps_stock_backend(tmp_path, monkeypatch, capsys):
    backend = point_predict.OnnxNetwork(None, tmp_path, "test", adapter=2)
    pred = SimpleNamespace(
        onnx=backend, config={"model": {"backbone": "swin_small"}}, bands=range(4)
    )
    for filename in ("swin.dll", "attention.dxil"):
        (tmp_path / filename).touch()
    monkeypatch.setattr(swin_native, "sys", SimpleNamespace(platform="win32", stderr=sys.stderr))
    monkeypatch.setattr(backend, "graph_path", lambda *args, **kwargs: tmp_path / "model.onnx")

    def fail(directory, path, adapter, *, mlp, grid_attention, blocks, batch):
        assert batch == 4
        assert not blocks
        assert not grid_attention
        assert not mlp
        assert adapter == 2
        raise RuntimeError("Insufficient local GPU memory budget")

    monkeypatch.setattr(swin_native, "Swin", fail)
    swin_native.enable(pred, tmp_path)
    assert backend.swin is None
    assert "standard sparse DirectML" in capsys.readouterr().err


@pytest.mark.parametrize("blocks", [False, True])
@pytest.mark.parametrize("mlp", [False, True])
@pytest.mark.parametrize("grid_attention", [False, True])
def test_cli_enables_sparse_and_closes_native_even_on_error(
    tmp_path, monkeypatch, mlp, grid_attention, blocks
):
    plan = {
        "city": "NLAMS",
        "run": "example",
        "contextMarginPx": 64,
        "blockTiles": 3,
        "epsg": 28992,
        "runThreshold": 0.13,
        "tiles": [{"i": 5, "j": 2, "lat": 52.3, "lon": 4.9}],
    }
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    events = []
    pred = SimpleNamespace(
        onnx=SimpleNamespace(close_swin=lambda: events.append("close")),
        ranks_on_gpu=True,
        chip_pixels=512,
        stride=2,
        config={"evaluation": {"nms_kernel": 5}},
    )
    monkeypatch.setattr(point_predict, "open_predictor", lambda *a, **kw: pred)
    monkeypatch.setattr(bulk_predict, "city_boxes", lambda: ({}, {}))
    monkeypatch.setattr(
        swin_native,
        "enable",
        lambda model, directory, *, mlp, grid_attention, blocks, batch: events.append(
            (directory, mlp, grid_attention, blocks, batch)
        ),
    )

    def predict(*args, sparse, **kwargs):
        events.append(sparse)
        raise KeyboardInterrupt

    monkeypatch.setattr(point_predict, "predict_block", predict)
    with pytest.raises(KeyboardInterrupt):
        bulk_predict.main(
            [
                "predict",
                "--out",
                str(tmp_path),
                "--prefetch",
                "0",
                "--swin-attention",
                str(tmp_path),
                *(["--swin-mlp"] if mlp else []),
                *(["--swin-grid-attention"] if grid_attention else []),
                *(["--swin-native-blocks", "--swin-batch-size", "2"] if blocks else []),
            ]
        )
    assert events == [(tmp_path, mlp, grid_attention, blocks, 2 if blocks else 4), True, "close"]


def test_grid_attention_requires_native_runner_and_new_shader(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="requires --swin-attention"):
        bulk_predict.main(["predict", "--out", str(tmp_path), "--swin-grid-attention"])
    pred = SimpleNamespace(
        onnx=object(), config={"model": {"backbone": "swin_small"}}, bands=range(4)
    )
    monkeypatch.setattr(swin_native, "sys", SimpleNamespace(platform="win32"))
    for name in ("attention.dxil", "swin.dll"):
        (tmp_path / name).touch()
    with pytest.raises(SystemExit, match="build.ps1"):
        swin_native.enable(pred, tmp_path, grid_attention=True)


def test_mlp_needs_attention_and_both_shaders(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="requires --swin-attention"):
        bulk_predict.main(["predict", "--out", str(tmp_path), "--swin-mlp"])
    pred = SimpleNamespace(
        onnx=object(), config={"model": {"backbone": "swin_small"}}, bands=range(4)
    )
    monkeypatch.setattr(swin_native, "sys", SimpleNamespace(platform="win32"))
    for name in ("attention.dxil", "swin.dll", "mlp0.dxil"):
        (tmp_path / name).touch()
    with pytest.raises(SystemExit, match="build.ps1"):
        swin_native.enable(pred, tmp_path, mlp=True)


def test_wrong_model_rejected_before_fetching(tmp_path):
    pred = SimpleNamespace(onnx=object(), config={"model": {"backbone": "swin_tiny"}})
    with pytest.raises(SystemExit, match="four-band Swin-Small"):
        swin_native.enable(pred, tmp_path)


def test_reject_missing_shader_build(tmp_path, monkeypatch):
    pred = SimpleNamespace(
        onnx=object(), config={"model": {"backbone": "swin_small"}}, bands=range(4)
    )
    monkeypatch.setattr(swin_native, "sys", SimpleNamespace(platform="win32"))
    with pytest.raises(SystemExit, match="build.ps1"):
        swin_native.enable(pred, tmp_path)


def test_native_shutdown_idempotent():
    stops = []
    runner = fake_runner()
    runner.lib = SimpleNamespace(stop=lambda: stops.append(True))
    runner.close()
    runner.close()
    assert stops == [True]
    with pytest.raises(ValueError, match="active runner"):
        runner.run(np.empty((1, 4, 512, 512), np.float32))


@pytest.mark.parametrize("shared", [False, True])
def test_swin_head_gathers_original_pixels_and_preserves_other_readers(shared):
    onnx = pytest.importorskip("onnx")
    ort = pytest.importorskip("onnxruntime")
    from onnx import TensorProto, helper, numpy_helper

    from tree_predictions.swin_partition import optimize_head_crops

    make = helper.make_node
    nodes = []

    def const(name, values):
        tensor = numpy_helper.from_array(np.array(values, dtype=np.int64))
        nodes.append(make("Constant", [], [name], value=tensor))
        return name

    def crop(source, dest, axis, start, end):
        inputs = [source]
        for i, value in enumerate([start, end, axis, 1]):
            inputs.append(const(f"{dest}_{i}", [value]))
        nodes.append(make("Slice", inputs, [dest]))

    crop("x", "rows", 2, 1, -1)
    crop("rows", "core", 3, 2, 7)
    nodes.append(make("Shape", ["core"], ["size"]))
    nodes.append(make("Reshape", ["core", const("shape", [2, 3, -1])], ["pixels"]))
    nodes.append(make("Expand", ["indices", const("target", [2, 3, 4])], ["all_channels"]))
    nodes.append(make("GatherElements", ["pixels", "all_channels"], ["patches"], axis=2))

    info = helper.make_tensor_value_info
    inputs = [
        info("x", TensorProto.FLOAT, [2, 3, 6, 8]),
        info("indices", TensorProto.INT64, [2, 1, 4]),
    ]
    outputs = [info("patches", TensorProto.FLOAT, [2, 3, 4]), info("size", TensorProto.INT64, [4])]
    if shared:
        outputs.append(info("rows", TensorProto.FLOAT, [2, 3, 4, 8]))
    model = helper.make_model(
        helper.make_graph(nodes, "test", inputs, outputs),
        opset_imports=[helper.make_opsetid("", 17)],
        ir_version=8,
    )
    optimize_head_crops(model)
    onnx.checker.check_model(model)
    ops = [node.op_type for node in model.graph.node]
    assert ops.count("Slice") == (2 if shared else 0)
    assert ops.count("Gather") == (0 if shared else 1)

    session = ort.InferenceSession(model.SerializeToString(), providers=["CPUExecutionProvider"])
    x = np.arange(2 * 3 * 6 * 8, dtype=np.float32).reshape(2, 3, 6, 8)
    indices = np.array([[[0, 4, 15, 19]], [[-1, 1, 1, 17]]], dtype=np.int64)
    patches, size, *rest = session.run(None, {"x": x, "indices": indices})
    core = x[:, :, 1:-1, 2:7]
    expected = np.take_along_axis(core.reshape(2, 3, -1), indices, axis=2)
    np.testing.assert_array_equal(patches, expected)
    np.testing.assert_array_equal(size, core.shape)
    if shared:
        np.testing.assert_array_equal(rest[0], x[:, :, 1:-1])


def test_partition_refuses_unknown_graph_input(tmp_path):
    onnx = pytest.importorskip("onnx")
    from tree_predictions.swin_partition import split

    input_info = onnx.helper.make_tensor_value_info("wrong", onnx.TensorProto.FLOAT, [1])
    graph = onnx.helper.make_graph([], "wrong_graph", [input_info], [input_info])
    source = tmp_path / "wrong.onnx"
    onnx.save(onnx.helper.make_model(graph), source)
    with pytest.raises(ValueError, match="Unexpected Swin graph input"):
        split(source, tmp_path / "parts", swin_native.BATCH)


def test_swin_cli_rejects_release_decoder_before_loading_native_backend(tmp_path, monkeypatch):
    (tmp_path / "plan.json").write_text(
        json.dumps(
            {
                "city": "NLAMS",
                "run": "release",
                "contextMarginPx": 64,
                "blockTiles": 3,
                "tiles": [{"i": 0, "j": 0}],
            }
        )
    )
    predictor = SimpleNamespace(onnx=object(), ranks_on_gpu=False)
    monkeypatch.setattr(point_predict, "open_predictor", lambda *a, **kw: predictor)
    with pytest.raises(SystemExit, match="--swin-attention needs"):
        bulk_predict.main(["predict", "--out", str(tmp_path), "--swin-attention", str(tmp_path)])


def test_output_buffers_follow_export_order_with_additional_scalar_head():
    onnx = pytest.importorskip("onnx")

    def output(name, *dims):
        return onnx.helper.make_tensor_value_info(name, onnx.TensorProto.FLOAT, ["n", *dims])

    outputs = [
        output("candidate_index", "slots"),
        output("candidate_floor"),
        output("center_logits", "y", "x"),
        output("height_log1p", "y", "x"),
        output("dbh_log1p", 32, 32),
        output("crown_log1p", "y", "x"),
        output("genus_confidence", 32, 32),
        output("genus_id", 32, 32),
        output("species_confidence", 5, 32, 32),
        output("species_id", 5, 32, 32),
    ]
    shapes = swin_native.output_shapes(outputs)
    assert list(shapes) == [v.name for v in outputs]
    assert shapes["dbh_log1p"] == shapes["crown_log1p"] == (32, 32)
    with pytest.raises(ValueError, match="dbh_log1p"):
        swin_native.output_shapes([*outputs[:4], output("dbh_log1p", 196, 196), *outputs[5:]])
    assert shapes["height_log1p"] == shapes["center_logits"] == (196, 196)
    with pytest.raises(ValueError, match="Missing ranked Swin outputs"):
        swin_native.output_shapes(outputs[1:])
    with pytest.raises(ValueError, match="bad_map"):
        swin_native.output_shapes([*outputs, output("bad_map", 4, 196)])
    with pytest.raises(ValueError, match="height_log1p"):
        swin_native.output_shapes([*outputs, outputs[3]])


def test_mlp_packs_two_fp32_projections_and_rejects_changed_gelu(tmp_path):
    onnx = pytest.importorskip("onnx")
    from tree_predictions.swin_partition import save_mlp

    nodes = {}
    weights = {}

    def op(name, kind, *args, **kw):
        nodes[name] = onnx.helper.make_node(kind, args, [name], **kw)
        return name

    def scalar(suffix, value):
        return op(
            "mlp/mlp.1/Constant" + suffix,
            "Constant",
            value=onnx.numpy_helper.from_array(np.array(value, dtype=np.float32)),
        )

    def projection(layer, x, k, n):
        base = f"mlp/mlp.{layer}/"
        for key, shape in (("w", (k, n)), ("b", (n,))):
            weights[base + key] = onnx.numpy_helper.from_array(
                np.full(shape, len(weights) + 1, dtype=np.float32)
            )
        mul = op(base + "MatMul", "MatMul", x, base + "w")
        return op(base + "Add", "Add", base + "b", mul)

    skip = op("Add", "Add", "attention", "input")
    norm = op("norm2/LayerNormalization", "LayerNormalization", skip)
    x = projection(0, norm, 2, 8)
    scaled = op("mlp/mlp.1/Div", "Div", x, scalar("", 2**0.5))
    erf = op("mlp/mlp.1/Erf", "Erf", scaled)
    plus = op("mlp/mlp.1/Add", "Add", erf, scalar("_1", 1))
    product = op("mlp/mlp.1/Mul", "Mul", x, plus)
    activated = op("mlp/mlp.1/Mul_1", "Mul", product, scalar("_2", 0.5))
    output = projection(3, activated, 8, 2)
    op("Add_1", "Add", skip, output)
    path = tmp_path / "mlp.bin"
    save_mlp(path, nodes, weights, "", 2)
    np.testing.assert_array_equal(
        np.fromfile(path, np.float32), np.repeat([1, 2, 3, 4], [16, 8, 16, 2])
    )
    with pytest.raises(ValueError, match="Unexpected MLP weights"):
        save_mlp(path, nodes, weights, "", 3)
    nodes["Add_1"].input[0] = "input"
    with pytest.raises(ValueError, match="MLP residual"):
        save_mlp(path, nodes, weights, "", 2)
    nodes["Add_1"].input[0] = skip
    scalar("_2", 0.25)
    with pytest.raises(ValueError, match="GELU coefficient"):
        save_mlp(path, nodes, weights, "", 2)
    nodes[erf].op_type = "Tanh"
    with pytest.raises(ValueError, match="Unexpected MLP activation"):
        save_mlp(path, nodes, weights, "", 2)


@pytest.mark.parametrize("shifted", [False, True])
def test_grid_attention_preserves_padding_and_residual(shifted):
    onnx = pytest.importorskip("onnx")
    from tree_predictions.swin_partition import use_grid_attention

    def node(kind, *inputs, out):
        return onnx.helper.make_node(kind, inputs, [out])

    proj_name = "attn/Add_12" if shifted else "attn/Add_2"
    nodes = {
        "norm1/LayerNormalization": node("LayerNormalization", "skip", out="norm"),
        "attn/Pad": node("Pad", "norm", "pads", "", out="padded"),
        "attn/MatMul": node("MatMul", "packed", "qkv_weight", out="projected"),
        "attn/Add": node("Add", "bias", "projected", out="qkv"),
        "attn/MatMul_3": node("MatMul", "attended", "weight", out="product"),
        proj_name: node("Add", "proj_bias", "product", out="output"),
        "Add": node("Add", "skip", "cropped", out="sum"),
    }
    bias = np.arange(3 * 96, dtype=np.float32)
    weights = {"bias": onnx.numpy_helper.from_array(bias)}
    padding = use_grid_attention(nodes, weights, "", 96, shifted=shifted)
    # A padded feature is zero before projection. Its projected key and value
    # are nonzero and must participate in softmax even without a padded query.
    np.testing.assert_array_equal(padding, bias[96:])
    assert list(nodes["attn/MatMul"].input) == ["norm", "qkv_weight"]
    assert list(nodes["Add"].input) == ["skip", "output"]
    with pytest.raises(ValueError, match="Unexpected QKV bias"):
        use_grid_attention(nodes, weights, "", 192, shifted=shifted)
    nodes["attn/Pad"].input[2] = "fill"
    with pytest.raises(ValueError, match="Expected zero padding"):
        use_grid_attention(nodes, weights, "", 96, shifted=shifted)
    nodes["attn/Pad"].input[2] = ""
    nodes["Add"].input[0] = "wrong"
    with pytest.raises(ValueError, match="Unexpected attention residual"):
        use_grid_attention(nodes, weights, "", 96, shifted=shifted)


def test_native_blocks_require_both_fusions(tmp_path):
    pytest.importorskip("onnx")
    from tree_predictions.swin_partition import split

    for options in ({"mlp": True}, {"grid_attention": True}, {}):
        with pytest.raises(ValueError, match="grid attention and fused MLP"):
            split(None, tmp_path, 4, blocks=True, **options)


@pytest.mark.parametrize("shifted", [False, True])
def test_native_stage_weight_order_and_layernorm_contract(tmp_path, shifted):
    onnx = pytest.importorskip("onnx")
    from tree_predictions.swin_partition import save_block

    make = onnx.helper.make_node
    nodes = {
        "norm1/LayerNormalization": make("LayerNormalization", ["x", "a", "b"], ["norm"]),
        "attn/MatMul": make("MatMul", ["norm", "c"], ["qkv"]),
        "attn/Add": make("Add", ["d", "qkv"], ["packed"]),
        "attn/MatMul_3": make("MatMul", ["attention", "e"], ["out"]),
        ("attn/Add_12" if shifted else "attn/Add_2"): make("Add", ["f", "out"], ["proj"]),
        "Add": make("Add", ["x", "proj"], ["skip"]),
        "norm2/LayerNormalization": make("LayerNormalization", ["skip", "g", "h"], ["y"]),
    }
    shapes = [(2,), (2,), (2, 6), (6,), (2, 2), (2,), (2,), (2,)]
    weights = {
        key: onnx.numpy_helper.from_array(np.full(shape, i, np.float32))
        for i, (key, shape) in enumerate(zip("abcdefgh", shapes, strict=True))
    }
    path = tmp_path / "weights.bin"
    save_block(path, nodes, weights, "", 2, shifted=shifted)
    expected = np.repeat(np.arange(8), [2, 2, 12, 6, 4, 2, 2, 2])
    np.testing.assert_array_equal(np.fromfile(path, np.float32), expected)
    with pytest.raises(ValueError, match="Unexpected parameter"):
        save_block(path, nodes, weights, "", 3, shifted=shifted)
    norm = nodes["norm2/LayerNormalization"]
    norm.input[0] = "x"
    with pytest.raises(ValueError, match="layer normalization"):
        save_block(path, nodes, weights, "", 2, shifted=shifted)
    norm.input[0] = "skip"
    norm.attribute.append(onnx.helper.make_attribute("epsilon", 1e-3))
    with pytest.raises(ValueError, match="layer normalization"):
        save_block(path, nodes, weights, "", 2, shifted=shifted)


def test_native_blocks_require_runner(tmp_path):
    with pytest.raises(SystemExit, match="--swin-native-blocks requires --swin-attention"):
        bulk_predict.main(["predict", "--out", str(tmp_path), "--swin-native-blocks"])


def test_native_blocks_enable_fusions_and_fall_back_on_unsupported_waves(
    tmp_path, monkeypatch, capsys
):
    backend = point_predict.OnnxNetwork(None, tmp_path, "test", adapter=1)
    pred = SimpleNamespace(
        onnx=backend, config={"model": {"backbone": "swin_small"}}, bands=range(4)
    )
    monkeypatch.setattr(swin_native, "sys", SimpleNamespace(platform="win32", stderr=sys.stderr))
    monkeypatch.setattr(backend, "graph_path", lambda *a, **kw: tmp_path / "model.onnx")
    for name in (
        "swin.dll",
        "grid.dxil",
        "mlp0.dxil",
        "mlp1.dxil",
        "qkv.dxil",
        "norm96.dxil",
        "norm192.dxil",
        "norm384.dxil",
    ):
        (tmp_path / name).touch()
    with pytest.raises(SystemExit, match="build.ps1"):
        swin_native.enable(pred, tmp_path, blocks=True)
    (tmp_path / "norm768.dxil").touch()

    def unsupported(directory, graph, adapter, *, mlp, grid_attention, blocks, batch):
        assert batch == 4
        assert mlp and grid_attention and blocks
        assert adapter == 1
        raise RuntimeError("Need 32 wave lanes")

    monkeypatch.setattr(swin_native, "Swin", unsupported)
    swin_native.enable(pred, tmp_path, blocks=True)
    assert backend.swin is None
    assert "Need 32 wave lanes" in capsys.readouterr().err
