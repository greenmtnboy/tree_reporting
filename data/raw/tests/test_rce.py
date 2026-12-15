"""The Dutch monument register's freshness probe, against a stub of PDOK's WFS."""

from datetime import datetime, timezone

import pytest

from shared import rce

OUTSIDE = None  # the service pages this feature in, then drops it


def _serve(monkeypatch, newest_first: dict[str, list[str | None]]) -> None:
    """Answer like PDOK: take `count` features, then drop those off the box."""

    def answer(url, params, timeout):
        page = newest_first[params["typeNames"]][: params["count"]]
        return {"features": [{"properties": {"versionid": v}} for v in page if v is not OUTSIDE]}

    monkeypatch.setattr(rce, "get_json_with_retry", answer)


def test_a_newest_feature_off_the_box_does_not_hide_the_layer(monkeypatch):
    polygons, points = rce.RCE_LAYERS
    _serve(monkeypatch, {polygons: ["2026-12-01T11:48:34Z"], points: [OUTSIDE, "2026-12-11T14:33:46Z"]})
    assert rce.rijksmonumenten_modified_at("NLGRQ") == datetime(2026, 12, 11, 14, 33, 46, tzinfo=timezone.utc)


def test_a_box_with_no_register_feature_raises(monkeypatch):
    _serve(monkeypatch, {layer: [] for layer in rce.RCE_LAYERS})
    with pytest.raises(RuntimeError, match="no register feature"):
        rce.rijksmonumenten_modified_at("NLGRQ")
