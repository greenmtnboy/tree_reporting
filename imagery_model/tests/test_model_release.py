import json

import pytest

from tree_predictions import bulk_predict, point_predict


def test_explicit_release_requires_install_and_run_rejects_bad_names(tmp_path):
    assert point_predict.release_directory(tmp_path, "sample") is None
    with pytest.raises(ValueError, match="not installed"):
        point_predict.release_directory(tmp_path, "sample", required=True)
    with pytest.raises(ValueError, match="invalid model name"):
        point_predict.release_directory(tmp_path, "../other")


def test_release_plan_fails_closed_on_digest_change_even_when_no_tiles_remain(tmp_path):
    pytest.importorskip("urban_tree_ml.model_release", reason="legacy runtime compatibility job")
    from argparse import Namespace

    release = tmp_path / "releases" / "sample"
    release.mkdir(parents=True)
    (release / "release.json").write_text("{}")
    (tmp_path / "plan.json").write_text(
        json.dumps(
            {
                "run": "sample",
                "city": "USBOS",
                "tiles": [],
                "modelReleaseSha256": "0" * 64,
            }
        )
    )
    with pytest.raises(ValueError, match="differs from plan"):
        bulk_predict.predict(Namespace(artifacts=tmp_path, out=tmp_path, sync=False))


def test_present_but_invalid_release_never_falls_back_to_run(tmp_path):
    pytest.importorskip("urban_tree_ml.model_release", reason="legacy runtime compatibility job")
    (tmp_path / "releases/sample").mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="release.json"):
        bulk_predict.run_geometry(tmp_path, "sample", "usbos")


def test_release_selection_preserves_existing_run_and_explicit_override(tmp_path):
    path = tmp_path / "releases/sample"
    path.mkdir(parents=True)
    assert point_predict.release_directory(tmp_path, "sample") == path
    run = tmp_path / "runs/sample"
    (run / "checkpoints").mkdir(parents=True)
    (run / "COMPLETE").touch()
    (run / "checkpoints/selected.ckpt").touch()
    assert point_predict.release_directory(tmp_path, "sample") is None
    assert point_predict.release_directory(tmp_path, "sample", required=True) == path
