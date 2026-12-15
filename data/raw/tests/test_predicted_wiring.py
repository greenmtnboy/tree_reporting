"""Bulk imagery predictions (`PREDICTED_{code}`): the registry, and where they
are staged. They reach a city through the world tiles, never its own model:
what a tile does with them is test_tile_build.py, the wiring test_world_tiles.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))

from shared.ingest import (  # noqa: E402
    DATA_SOURCES,
    MUNICIPAL_DATA_SOURCES,
    PREDICTED_DATA_SOURCES,
    predicted_source_for,
    staging_gcs_uri,
    staging_url,
)
from shared.tile_build import staged_tile_name  # noqa: E402
from test_data_sources import city_models  # noqa: E402

UPLOADER = RAW_DIR.parents[1] / "imagery_model/src/tree_predictions/bulk_predict.py"


def test_every_predicted_city_is_a_city():
    assert set(PREDICTED_DATA_SOURCES) <= set(MUNICIPAL_DATA_SOURCES)
    for code, label in PREDICTED_DATA_SOURCES.items():
        assert label == predicted_source_for(code) == f"PREDICTED_{code}"
        assert label in DATA_SOURCES


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_no_city_model_reads_predictions_itself(code: str):
    text = city_models()[code].read_text(encoding="utf-8")
    assert "_predicted_tree_info" not in text and "_predicted_data_updated_through" not in text


def test_predictions_are_staged_by_tile_in_the_jobs_bucket():
    """Read, write and the imagery uploader name one us-east1 object a tile:
    an upload anywhere else is a file no tile ever reads."""
    name = staged_tile_name("z11_585_782")
    assert name == "z11_585_782_predicted_staging.parquet"
    path = f"trilogy_job_data_us_east1/duckdb/staging/{name}"
    assert staging_url(name) == f"https://storage.googleapis.com/{path}"
    assert staging_gcs_uri(name) == f"gs://{path}"
    uploader = UPLOADER.read_text(encoding="utf-8")
    assert f'DEFAULT_STAGING = "{staging_gcs_uri(name).rsplit("/", 1)[0]}"' in uploader
    assert f'TILE_STAGING_URL = "{staging_url(staged_tile_name("{tile}"))}"' in uploader


def test_other_staged_files_stay_in_the_public_bucket():
    """The models name these by literal URL."""
    for name in ("usbos_osm_staging.parquet", "usbos_canopy_height.parquet"):
        path = f"trilogy_public_models/duckdb/staging/{name}"
        assert staging_url(name) == f"https://storage.googleapis.com/{path}"
        assert staging_gcs_uri(name) == f"gs://{path}"
