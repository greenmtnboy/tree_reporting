"""The county tree layers several cities share (shared/county_layers.py), read staged.

Pinellas, East Baton Rouge and Sarasota each feed several cities; each layer
is read whole by its `register-{name}` job and every city reads its envelope
of the copy.  These hold that the readers are wired to the copy, and that the
copy answers them as the server did.
"""

from __future__ import annotations

import importlib
import io
import sys
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq
import pytest

RAW_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAW_DIR))

from shared import county_layers, registers  # noqa: E402
from shared.platforms.arcgis import iter_features  # noqa: E402

READERS = {
    "pinellas": ("uspie.pinellas_tree_info", "uspie.pinellas_update_time"),
    "batonrouge": ("usbtr.batonrouge_tree_info", "usbtr.batonrouge_update_time"),
    "sarasota": ("ussrq.sarasota_tree_info", "ussrq.sarasota_update_time"),
}
STAMP = datetime(2022, 12, 13, tzinfo=timezone.utc)


def stage(monkeypatch, layers) -> None:
    buffer = io.BytesIO()
    pq.write_table(registers.register_table(layers, lambda _: STAMP), buffer)
    registers._column.cache_clear()
    parquet = pq.ParquetFile(buffer)
    monkeypatch.setattr(registers, "_staged_file", lambda name: parquet)


@pytest.fixture(autouse=True)
def fresh_columns():
    yield
    registers._column.cache_clear()


def tree(x: float, y: float, **attributes) -> dict:
    return {"attributes": {"OBJECTID": 1, "GLOBALID": "{A}", "SPECIES": "QUVI", "DBH": 10, "HEIGHT_TOTAL": 30,
                           **attributes}, "geometry": {"x": x, "y": y}}


def test_every_county_reader_reads_the_staged_copy():
    assert set(READERS) == set(county_layers.COUNTY_LAYERS)
    for register, (reader, probe) in READERS.items():
        county = county_layers.COUNTY_LAYERS[register]
        module = importlib.import_module(reader)
        assert module.LAYER == county.staged, reader
        assert module.OUT_FIELDS == county.out_fields, reader
        assert "FeatureLayer" not in vars(importlib.import_module(probe)), probe


def test_a_city_reads_its_envelope_of_the_copy(monkeypatch):
    stage(monkeypatch, [(county_layers.TREES, [tree(-82.80, 27.97), tree(-82.40, 27.97, GLOBALID="{B}")])])
    envelope = {
        "geometry": "-82.85,27.93,-82.68,28.05",
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
    }
    pages = list(
        iter_features(
            county_layers.PINELLAS.staged, out_fields=county_layers.PINELLAS.out_fields, return_geometry=True,
            out_sr=4326, extra_params=envelope, order_by="OBJECTID",
        )
    )
    assert [f["attributes"]["GLOBALID"] for page in pages for f in page] == ["{A}"]


def test_the_copy_lacking_a_field_a_reader_asks_for_raises(monkeypatch):
    stage(monkeypatch, [(county_layers.TREES, [{"attributes": {"OBJECTID": 1}, "geometry": {"x": -82.8, "y": 27.9}}])])
    with pytest.raises(RuntimeError, match="does not carry"):
        list(iter_features(county_layers.PINELLAS.staged, out_fields=county_layers.PINELLAS.out_fields,
                           return_geometry=True, out_sr=4326))


def test_the_species_domain_is_staged_beside_the_trees(monkeypatch):
    domain = [{"attributes": {"code": "QUVI", "name": "Quercus virginiana (Live oak)"}}]
    stage(monkeypatch, [(county_layers.TREES, [tree(-82.8, 27.9)]), ("domain:SPECIES", domain)])
    assert county_layers.PINELLAS.domain("SPECIES") == {"QUVI": "Quercus virginiana (Live oak)"}
    with pytest.raises(ValueError, match="does not stage"):
        county_layers.SARASOTA.domain("SPECIES")


def test_a_citys_watermark_is_the_layers_edit_date(monkeypatch):
    stage(monkeypatch, [(county_layers.TREES, [tree(-82.8, 27.9)])])
    assert county_layers.PINELLAS.modified_at() == STAMP
