"""The sparse predictor must retain the dense peak, including at core edges."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from tree_predictions import bulk_predict, point_predict

torch = pytest.importorskip("torch")


class PatchModel(torch.nn.Module):
    """A center score we control, plus the pinned runtime's size and taxon heads."""

    def __init__(self):
        super().__init__()
        from urban_tree_ml.model import RawImageryTreeModel

        self.dbh_head = RawImageryTreeModel._head(4, 1)
        self.crown_head = RawImageryTreeModel._head(4, 1)
        self.genus_head = RawImageryTreeModel._head(4, 3)
        self.species_head = RawImageryTreeModel._head(4, 8)

    def forward_region(self, x, start, size):
        out = {
            "center_logits": x[:, 0],
            "dbh_log1p": self.dbh_head(x).squeeze(1),
            "genus_logits": self.genus_head(x),
            "species_logits": self.species_head(x),
        }
        if self.crown_head is not None:
            out["crown_log1p"] = self.crown_head(x).squeeze(1)
        return out


def inputs():
    torch.manual_seed(17)
    x = torch.randn(2, 4, 48, 48)
    x[:, 0] = -10
    x[0, 0, 2, 2] = 1
    x[0, 0, 1, 1] = 10  # outside the core, must not suppress its corner
    x[0, 0, 45, 45] = 2
    x[1, 0, 2, 45] = 1
    x[1, 0, 45, 2] = 1
    x[1, 0, 17, 21:23] = 3  # defer tie breaking to the stitched decoder
    return x


def check_maps(dense, packed):
    from tree_predictions.sparse_classification import CANDIDATE_MAPS, PACK_SIDE, BlockClasses

    classes = BlockClasses(n=2, core=44)
    scalars = classes.add([0, 1], packed)
    assert set(scalars) == {"center_logits"}
    assert set(packed) == set(dense) | {"candidate_index", "candidate_floor"}
    torch.testing.assert_close(scalars["center_logits"], dense["center_logits"])
    # Check every packed size, including padded slots below the score floor.
    for key in ("dbh_log1p", "crown_log1p"):
        if key in dense:
            core = dense[key][:, 2:-2, 2:-2].flatten(1)
            expected = core.gather(1, packed["candidate_index"].long())
            torch.testing.assert_close(packed[key].flatten(1), expected)
    selected = dense["center_logits"][:, 2:-2, 2:-2] > 0
    assert int(selected.sum()) == 6
    i, y, x = np.argwhere(selected.numpy()).T
    got = classes.gather(y + 2, i * 44 + x + 2)
    for key in set(CANDIDATE_MAPS) & dense.keys():
        assert packed[key].shape[-2:] == (PACK_SIDE, PACK_SIDE)
        expected = dense[key].numpy()[i, ..., y + 2, x + 2].T
        torch.testing.assert_close(torch.from_numpy(got[key]), torch.from_numpy(expected))
    assert classes.gather(np.array([1]), np.array([1]))["genus_id"][0] == -1


@pytest.mark.parametrize("crown", [True, False])
def test_sparse_torch_heads_preserve_neighbors_and_leave_dense_model_intact(crown):
    from tree_predictions.sparse_classification import SparseHeads

    x = inputs()
    model = PatchModel().eval()
    if not crown:
        model.crown_head = None
    with torch.inference_mode():
        packed = point_predict.ranked_maps(SparseHeads(model).forward_region(x, 0, 48))
        dense = point_predict.ranked_maps(model.forward_region(x, 0, 48))
        check_maps(dense, packed)


def test_sparse_onnx_export_has_its_own_cache_and_handles_variable_batches(tmp_path):
    pytest.importorskip("onnx")
    pytest.importorskip("onnxruntime")
    x = inputs()
    network = point_predict.OnnxNetwork(
        PatchModel().eval(), tmp_path, "test", providers=["CPUExecutionProvider"],
    )
    packed = network(x, (0, 48), ranked=True, sparse=True)
    dense = network(x, (0, 48), ranked=True)
    check_maps(dense, packed)
    assert network(x[:1], (0, 48), ranked=True, sparse=True)["candidate_index"].shape == (1, 1024)
    assert list(tmp_path.glob("*-sparse-v2.onnx"))
    assert len(network.sessions) == len(list(tmp_path.glob("*.onnx"))) == 2


def test_overflow_in_one_window_retries_entire_batch_at_threshold():
    from tree_predictions.sparse_classification import SparseHeads

    model = PatchModel().eval()
    x = inputs()
    x[1, 0] = 0  # 44 x 44 equal maxima at exactly 0.5
    calls = []

    def onnx(tensor, region, *, ranked, sparse=False):
        calls.append(sparse)
        net = SparseHeads(model) if sparse else model
        return point_predict.ranked_maps(net.forward_region(tensor, *region))

    predictor = SimpleNamespace(onnx=onnx, input_scale=1, mean=0, std=1, device="cpu")
    with torch.inference_mode():
        got = point_predict.Predictor._forward(
            predictor, x.numpy(), (0, 48), ranked=True, sparse_floor=0.5,
        )
        expected = point_predict.ranked_maps(model.forward_region(x, 0, 48))
    assert calls == [True, False]
    torch.testing.assert_close(got, expected)


def test_unclassified_retained_peak_retries_whole_block_without_sparse():
    from tree_predictions.sparse_classification import CAPACITY, PACK_SIDE

    predictor = object.__new__(point_predict.Predictor)
    predictor.chip_pixels, predictor.stride, predictor.onnx = 512, 2, object()
    predictor.config = {"evaluation": {"nms_kernel": 5, "max_detections_per_chip": 512}}
    calls = []

    def forward(windows, region, *, ranked, sparse_floor=None):
        calls.append(sparse_floor)
        z = torch.zeros(len(windows), 196, 196)
        centers = z - 10
        centers[0, 10, 10] = 1
        maps = {"center_logits": centers}
        if sparse_floor is not None:
            # The peak at core position (8, 8) is absent from the packed list.
            maps["candidate_index"] = torch.arange(CAPACITY).repeat(len(windows), 1).float()
            ids = torch.ones(len(windows), PACK_SIDE, PACK_SIDE)
        else:
            ids = z + 3
        maps["dbh_log1p"] = torch.zeros_like(ids)
        maps["genus_id"] = maps["genus_confidence"] = ids
        maps["species_id"] = maps["species_confidence"] = ids[:, None]
        return maps

    predictor._forward = forward
    image = np.zeros((4, 1664, 1664), dtype=np.uint8)
    records = predictor.predict_block(image, 64, {(0, 0): "nw"}, 0.1, sparse=True)
    assert calls == [0.1, None]
    assert [r["species_id"] for r in records[0, 0]] == [3]


def test_sparse_cli_rejects_an_unranked_predictor_before_reading_tiles(tmp_path, monkeypatch):
    plan = {
        "city": "NLAMS", "run": "example", "contextMarginPx": 64, "blockTiles": 3,
        "tiles": [{"i": 5, "j": 2}],
    }
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    predictor = SimpleNamespace(onnx=object(), ranks_on_gpu=False)
    monkeypatch.setattr(point_predict, "open_predictor", lambda *a, **kw: predictor)
    with pytest.raises(SystemExit, match="--sparse-classification"):
        bulk_predict.main(["predict", "--out", str(tmp_path), "--sparse-classification"])


@pytest.mark.parametrize("enabled", [False, True])
def test_cli_sparse_is_opt_in_for_bulk_blocks(tmp_path, monkeypatch, enabled):
    plan = {
        "city": "NLAMS", "run": "example", "contextMarginPx": 64, "blockTiles": 3,
        "epsg": 28992, "runThreshold": 0.13,
        "tiles": [{"i": 5, "j": 2, "lat": 52.3, "lon": 4.9}],
    }
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    predictor = SimpleNamespace(
        onnx=object(), ranks_on_gpu=True, chip_pixels=512, stride=2,
        config={"evaluation": {"nms_kernel": 5}},
    )
    monkeypatch.setattr(point_predict, "open_predictor", lambda *a, **kw: predictor)
    monkeypatch.setattr(bulk_predict, "city_boxes", lambda: ({}, {}))
    seen = []

    def predict(predictor, wanted, *, sparse, **kwargs):
        seen.append(sparse)
        return dict.fromkeys(wanted)

    monkeypatch.setattr(point_predict, "predict_block", predict)
    flags = ["--sparse-classification"] if enabled else []
    assert bulk_predict.main(["predict", "--out", str(tmp_path), "--prefetch", "0", *flags]) == 0
    assert seen == [enabled]


def test_packed_classes_mix_dense_retry_and_disjoint_windows():
    from tree_predictions.sparse_classification import CAPACITY, PACK_SIDE, BlockClasses

    def maps(side, batch):
        genus = torch.arange(batch * side**2, dtype=torch.float32).view(batch, side, side)
        species = torch.stack([genus, genus + 100000], dim=1)
        return {
            "genus_id": genus,
            "species_id": species,
            "genus_confidence": genus / 100000,
            "species_confidence": species / 200000,
        }

    classes = BlockClasses(2, 44)
    packed = maps(PACK_SIDE, 2)
    candidates = torch.arange(CAPACITY).repeat(2, 1)
    candidates[0, 0] = 44**2 - 1
    candidates[1, 1] = 44**2 - 1
    packed["candidate_index"] = candidates.float()
    assert not classes.add([3, 0], packed)
    assert not classes.add([1], maps(48, 1))
    # Two corners of the seam, bottom-right block corner, a skipped window,
    # an unclassified cell, then two positions in the outer suppression ring.
    actual = classes.gather(
        np.array([45, 2, 89, 46, 45, 1, 90]), np.array([45, 46, 89, 2, 44, 2, 2])
    )
    ids = np.array([CAPACITY + 1, 2 * 48 + 2, 0, -1, -1, -1, -1])
    np.testing.assert_array_equal(actual["genus_id"], ids)
    np.testing.assert_array_equal(actual["species_id"][1], np.where(ids < 0, -1, ids + 100000))
    empty = classes.gather(np.array([], dtype=np.int64), np.array([], dtype=np.int64))
    assert empty["species_id"].shape == (2, 0)


def test_complete_block_normalization_is_bitwise_equal_on_strided_imagery():
    from tree_predictions.point_predict import _normalized_batches, context_windows

    rng = np.random.default_rng(122)
    canvas = rng.integers(0, 256, size=(4, 88, 88), dtype=np.uint8)
    original = canvas.copy()
    image = canvas[:, 12:68, 12:68]
    pred = SimpleNamespace(
        chip_pixels=20,
        input_scale=1 / 255,
        mean=torch.tensor([0.4, 0.5, 0.6, 0.7])[:, None, None],
        std=torch.tensor([0.7, 0.8, 0.9, 1.1])[:, None, None],
    )
    seen = []
    for indices, batch in _normalized_batches(image, pred, 12, 4):
        expected = context_windows(image, 20, 4, indices=indices).astype(np.float32)
        expected *= pred.input_scale
        ref = torch.from_numpy(expected).sub_(pred.mean).div_(pred.std)
        assert batch.is_contiguous()
        assert torch.equal(batch, ref)
        seen.extend(indices)
    assert seen == list(range(16))
    np.testing.assert_array_equal(canvas, original)


def test_complete_sparse_block_retries_only_saturated_batch_and_resolves_seam(monkeypatch):
    """The last row of the first batch competes with the first row of the second."""
    from tree_predictions.sparse_classification import CAPACITY, PACK_SIDE

    monkeypatch.setattr(point_predict, "WINDOW_BATCH", 2)
    pred = object.__new__(point_predict.Predictor)
    pred.chip_pixels, pred.stride = 512, 2
    pred.input_scale, pred.mean, pred.std = 1, 0, 1
    pred.device = "cpu"
    pred.config = {"evaluation": {"nms_kernel": 5, "max_detections_per_chip": 512}}
    calls = []

    def run(tensor, region, *, ranked, sparse=False):
        assert ranked and region == (30, 196)
        bottom = bool(tensor[0, 0, 0, 0])
        calls.append((bottom, sparse))
        scalar = torch.zeros(2, 196, 196)
        center = scalar - 10
        center[0, 2 if bottom else 193, 10] = 2 if bottom else 1
        center[0, 2, 25] = 3
        maps = {"center_logits": center}
        if sparse:
            maps["candidate_floor"] = torch.full((2,), 0.1 if bottom else 0.0)
            indices = torch.arange(CAPACITY).repeat(2, 1)
            indices[0, 0] = 191 * 192 + 8
            maps["candidate_index"] = indices.float()
            labels = indices.view(2, PACK_SIDE, PACK_SIDE).float()
        else:
            labels = scalar.clone()
            labels[:, 2:-2, 2:-2] = torch.arange(192**2).reshape(192, 192)
        labels += 40000 if bottom else 0
        maps["dbh_log1p"] = labels / 50000
        maps["crown_log1p"] = labels / 100000
        maps["genus_id"] = maps["genus_confidence"] = labels
        maps["species_id"] = maps["species_confidence"] = labels[:, None]
        return maps

    pred.onnx = run
    image = np.zeros((1, 896, 896), dtype=np.uint8)
    image[:, 384:] = 1
    chips = {(0, 0): "nw"}
    sparse = pred.predict_block(image, 64, chips, 0.1, sparse=True)
    assert calls == [(False, True), (True, True), (True, False)]
    assert sparse == pred.predict_block(image, 64, chips, 0.1)
    assert [r["species_id"] for r in sparse[0, 0]] == [23, 40023, 40008]
