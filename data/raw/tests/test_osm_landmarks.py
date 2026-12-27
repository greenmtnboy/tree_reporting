"""The OpenStreetMap fallback for towns the National Register lists nothing in."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pytest

RAW = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAW))

from shared import nrhp, osm_landmarks  # noqa: E402

FALLBACK_TOWNS = sorted(
    p.parent.name
    for p in RAW.glob("us*/*_landmarks.preql")
    if "landmarks_probe.py#nrhp_osm" in p.read_text(encoding="utf-8")
)


class Square:
    def contains(self, lat: float, lon: float) -> bool:
        return 0 <= lat <= 1 and 0 <= lon <= 1


def test_landmark_table_keeps_named_sites_inside(monkeypatch):
    monkeypatch.setattr(osm_landmarks, "city_boundary", lambda code: Square())
    elements = [
        {"type": "node", "id": 1, "lat": 0.5, "lon": 0.5,
         "tags": {"name": "War  Memorial", "historic": "memorial", "addr:housenumber": "1", "addr:street": "Main St"}},
        {"type": "way", "id": 2, "center": {"lat": 0.2, "lon": 0.3}, "tags": {"name": "Old Pier", "historic": "yes"}},
        {"type": "node", "id": 3, "lat": 2.0, "lon": 0.5, "tags": {"name": "Outside", "historic": "memorial"}},
        {"type": "node", "id": 4, "lat": 0.5, "lon": 0.5, "tags": {"historic": "memorial"}},
        {"type": "node", "id": 1, "lat": 0.5, "lon": 0.5, "tags": {"name": "War Memorial", "historic": "memorial"}},
    ]
    table = osm_landmarks.landmark_table("USXXX", "xxx", elements)
    assert table.schema == osm_landmarks.SCHEMA
    assert table.column("landmark_id").to_pylist() == ["xxx-osm-n1", "xxx-osm-w2"]
    assert table.column("name").to_pylist() == ["War Memorial", "Old Pier"]
    assert table.column("address").to_pylist() == ["1 Main St", None]
    assert table.column("geometry_raw").to_pylist()[1] == "POINT(0.3 0.2)"


def test_schema_matches_the_register_table(monkeypatch):
    monkeypatch.setattr(nrhp, "national_register", lambda *a, **k: {k: [] for k in nrhp.COLUMNS})
    assert nrhp.national_register_table("USXXX", None, "xxx", required=False).schema == osm_landmarks.SCHEMA


def test_register_rows_win_over_the_fallback(monkeypatch):
    row = {"landmark_id": ["xxx-nr-1"], "name": ["House"], "geometry_raw": ["POINT(0 0)"], "address": [None],
           "lm_type": [nrhp.NATIONAL_TYPE], "register_number": ["1"], "year_designated": [1990]}
    monkeypatch.setattr(nrhp, "national_register", lambda *a, **k: row)
    monkeypatch.setattr(osm_landmarks, "staged_landmarks", lambda code: pytest.fail("fallback read"))
    table = nrhp.national_register_table("USXXX", None, "xxx", osm_fallback=True)
    assert table.column("landmark_id").to_pylist() == ["xxx-nr-1"]


def test_empty_register_reads_the_staged_sites(monkeypatch):
    seen = {}

    def register(*args, required=True, **kwargs):
        seen["required"] = required
        return {k: [] for k in nrhp.COLUMNS}

    staged = pa.table({"landmark_id": ["xxx-osm-n1"]})
    monkeypatch.setattr(nrhp, "national_register", register)
    monkeypatch.setattr(osm_landmarks, "staged_landmarks", lambda code: staged)
    assert nrhp.national_register_table("USXXX", None, "xxx", osm_fallback=True) is staged
    assert seen["required"] is False


def test_probe_falls_back_to_the_staged_object(monkeypatch):
    import shared.ingest as ingest

    stamp = datetime(2026, 12, 19, tzinfo=timezone.utc)
    monkeypatch.setitem(nrhp.CITY_BOUNDS, "USXXX", (0, 1, 0, 1))
    monkeypatch.setattr(nrhp, "register_edited_at", lambda register, box: None)
    monkeypatch.setattr(ingest, "staging_modified_at", lambda name: stamp if name == "usxxx_landmarks_staging.parquet" else None)
    assert nrhp.national_register_modified_at("USXXX", "USXXX", osm_fallback=True) == stamp
    with pytest.raises(RuntimeError, match="no National Register EDIT_DATE"):
        nrhp.national_register_modified_at("USXXX", "USXXX")


@pytest.mark.parametrize("town", FALLBACK_TOWNS)
def test_fallback_towns_are_wired_end_to_end(town):
    ingest = next((RAW / town).glob("*_landmarks.py")).read_text(encoding="utf-8")
    manifest = (RAW / town / "city.toml").read_text(encoding="utf-8")
    assert "osm_fallback=True" in ingest
    assert "openstreetmap.org/copyright" in manifest


def test_fallback_is_wired():
    assert len(FALLBACK_TOWNS) >= 24
