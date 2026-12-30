"""The sparse predictor must retain the dense peak, including at core edges."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from tree_predictions import bulk_predict, point_predict

torch = pytest.importorskip("torch")


class PatchModel(torch.nn.Module):
    """A center score we control, plus the pinned runtime's two taxon heads."""

    def __init__(self):
        super().__init__()
        from urban_tree_ml.model import RawImageryTreeModel

        self.genus_head = RawImageryTreeModel._head(4, 3)
        self.species_head = RawImageryTreeModel._head(4, 8)

    def forward_region(self, x, start, size):
        return {
            "center_logits": x[:, 0],
            "dbh_log1p": x[:, 1],
            "crown_log1p": x[:, 2],
            "genus_logits": self.genus_head(x),
            "species_logits": self.species_head(x),
        }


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
    from tree_predictions.sparse_classification import unpack

    sparse = unpack(packed, 0.1)
    for key in ("center_logits", "crown_log1p", "dbh_log1p"):
        torch.testing.assert_close(sparse[key], dense[key])
    selected = dense["center_logits"][:, 2:-2, 2:-2] > 0
    assert int(selected.sum()) == 6
    for i, y, x in torch.nonzero(selected).tolist():
        for key in ("genus_id", "genus_confidence", "species_id", "species_confidence"):
            torch.testing.assert_close(
                sparse[key][i, ..., y + 2, x + 2], dense[key][i, ..., y + 2, x + 2],
            )
    assert sparse["genus_id"][0, 1, 1] == -1


def test_sparse_torch_heads_preserve_neighbors_and_leave_dense_model_intact():
    from tree_predictions.sparse_classification import SparseHeads

    x = inputs()
    model = PatchModel().eval()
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
    predictor = object.__new__(point_predict.Predictor)
    predictor.chip_pixels, predictor.stride, predictor.onnx = 512, 2, object()
    predictor.config = {"evaluation": {"nms_kernel": 5, "max_detections_per_chip": 512}}
    calls = []

    def forward(windows, region, *, ranked, sparse_floor=None):
        calls.append(sparse_floor)
        z = torch.zeros(len(windows), 196, 196)
        centers = z - 10
        centers[0, 10, 10] = 1
        ids = z - 1 if sparse_floor else z + 3
        return {
            "center_logits": centers, "dbh_log1p": z,
            "genus_id": ids, "genus_confidence": z,
            "species_id": ids[:, None], "species_confidence": z[:, None],
        }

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
