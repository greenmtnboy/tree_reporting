"""Bulk imagery predictions (`PREDICTED_{code}`): the registry, each wired
city's model, and the ingest's mapping of the staged file.

What the merge does with the rows is test_predicted_reconciliation.py.
"""

from __future__ import annotations

import re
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
)
from test_data_sources import city_models, enum_values  # noqa: E402


def test_every_predicted_city_is_a_city():
    assert set(PREDICTED_DATA_SOURCES) <= set(MUNICIPAL_DATA_SOURCES)
    for code, label in PREDICTED_DATA_SOURCES.items():
        assert label == predicted_source_for(code) == f"PREDICTED_{code}"
        assert label in DATA_SOURCES


@pytest.mark.parametrize("code", sorted(PREDICTED_DATA_SOURCES))
def test_predicted_city_is_fully_wired(code: str):
    lower = code.lower()
    text = city_models()[code].read_text(encoding="utf-8")
    label = PREDICTED_DATA_SOURCES[code]
    assert label in enum_values(city_models()[code])
    assert f"complete where city = '{code}' and {lower}_source = '{label}'" in text
    assert re.search(
        rf"file `\.\./predicted_tree_info\.py`\s*\nwhere city = '{code}';", text
    ), f"{code}'s predicted datasource has no `where city = '{code}'`"
    column = f"{lower}_predicted_data_updated_through"
    assert f"property <*>.{column} datetime;" in (RAW_DIR / "tree_common.preql").read_text(encoding="utf-8")
    assert f"{column}: {column}" in text, f"{code} does not probe its own predictions column"
    assert "file `../predicted_update_time.py`" in text
    assert column in text.split("greatest(", 1)[1].split(")", 1)[0], (
        f"{code}'s published watermark must include {column} or an uploaded "
        "prediction run never rebuilds the Parquet"
    )


@pytest.mark.parametrize("code", sorted(set(MUNICIPAL_DATA_SOURCES) - set(PREDICTED_DATA_SOURCES)))
def test_a_city_without_predictions_declares_no_predicted_partition(code: str):
    assert "PREDICTED_" not in city_models()[code].read_text(encoding="utf-8")


def test_probe_emits_one_column_per_wired_city(monkeypatch):
    import predicted_update_time
    from datetime import datetime, timezone

    stamp = datetime(2026, 10, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(predicted_update_time, "staging_modified_at", lambda name: stamp)
    by_city = predicted_update_time.fetch_modified_by_city()
    assert {predicted_update_time.column_for(c) for c in by_city} == {
        f"{c.lower()}_predicted_data_updated_through" for c in PREDICTED_DATA_SOURCES
    }
    assert set(by_city.values()) == {stamp}


def test_predictions_are_staged_in_the_jobs_bucket():
    """Read, write and the imagery uploader name one us-east1 object: an
    upload anywhere else is a file no city ever reads."""
    import predicted_tree_info as predicted
    from shared.ingest import staging_gcs_uri, staging_url

    name = predicted.staging_name("USBOS")
    path = f"trilogy_job_data_us_east1/duckdb/staging/{name}"
    assert staging_url(name) == f"https://storage.googleapis.com/{path}"
    assert staging_gcs_uri(name) == f"gs://{path}"
    uploader = (RAW_DIR.parents[1] / "imagery_model/src/tree_predictions/bulk_predict.py").read_text(encoding="utf-8")
    assert f'DEFAULT_STAGING = "{staging_gcs_uri(name).rsplit("/", 1)[0]}"' in uploader
    assert f'PUBLISHED_STAGING_URL = "{staging_url("{code}_predicted_staging.parquet")}"' in uploader


def test_other_staged_files_stay_in_the_public_bucket():
    """The models name these by literal URL."""
    from shared.ingest import staging_gcs_uri, staging_url

    for name in ("usbos_osm_staging.parquet", "usbos_canopy_height.parquet"):
        path = f"trilogy_public_models/duckdb/staging/{name}"
        assert staging_url(name) == f"https://storage.googleapis.com/{path}"
        assert staging_gcs_uri(name) == f"gs://{path}"


def test_the_shared_merge_classes_the_predicted_partition():
    """Without its own class a prediction reads as municipal: it owns its
    cluster, absorbs the city's real inventory row, and its genus wins."""
    text = (RAW_DIR / "tree_dedup.preql").read_text(encoding="utf-8")
    assert "= 'PREDICTED_' then 'predicted'" in text
    # A prediction never anchors anything.
    assert "source_class != 'osm' and source_class != 'predicted'" in text
    assert "predicted_osm_anchor" in text.split("auto cluster_id <-", 1)[1]


def record(**overrides):
    base = {
        "tree_id": "pred-1", "city": "USBOS", "latitude": 42.33, "longitude": -71.08,
        "genus": "Acer", "species": "Acer rubrum", "score": 0.4, "crown_width_m": 5.5,
        "run_id": "run", "imagery_version": "naip2023",
        "species_confidence": 0.85, "genus_confidence": 0.9,
    }
    return {**base, **overrides}


def test_ingest_publishes_a_confident_species_and_never_a_diameter():
    from predicted_tree_info import records_to_table

    row = records_to_table([record()], "USBOS").to_pylist()[0]
    assert row["data_source"] == "PREDICTED_USBOS"
    assert row["species"] == "Acer rubrum"
    assert row["diameter_at_breast_height"] is None
    assert row["crown_width_m"] == 5.5


def test_ingest_names_only_what_the_model_is_sure_of():
    """Species at NAME_CONFIDENCE or more, else a confident genus, else Unknown;
    the threshold is inclusive, and a file without confidences names nothing."""
    from predicted_tree_info import NAME_CONFIDENCE, records_to_table

    rows = records_to_table(
        [
            record(tree_id="pred-1", species_confidence=NAME_CONFIDENCE),
            record(tree_id="pred-2", species_confidence=0.5, genus_confidence=0.95),
            record(tree_id="pred-3", species_confidence=0.5, genus_confidence=0.5),
            record(tree_id="pred-4", species=None, genus_confidence=0.9),
            record(tree_id="pred-5", species_confidence=None, genus_confidence=None),
            record(tree_id="pred-6", species="quercus palustris", genus=None, species_confidence=0.3),
        ],
        "USBOS",
    ).to_pylist()
    assert [r["species"] for r in rows] == ["Acer rubrum", "Acer", "Unknown", "Acer", "Unknown", "Unknown"]


def test_an_unnamed_prediction_keeps_its_leaf_habit():
    """An unsure name with a leaf habit publishes the habit's sentinel, which
    survives the species hygiene; a confident name still wins, and no habit
    (or one nobody wrote) is plain Unknown."""
    from predicted_tree_info import records_to_table

    unsure = {"species_confidence": 0.3, "genus_confidence": 0.3}
    rows = records_to_table(
        [
            record(tree_id="pred-1", leaf_habit="deciduous", **unsure),
            record(tree_id="pred-2", leaf_habit="conifer", **unsure),
            record(tree_id="pred-3", leaf_habit="evergreen", **unsure),
            record(tree_id="pred-4", leaf_habit=None, **unsure),
            record(tree_id="pred-5", leaf_habit="palm", **unsure),
            record(tree_id="pred-6", leaf_habit="conifer"),
        ],
        "USBOS",
    ).to_pylist()
    assert [r["species"] for r in rows] == [
        "Unknown deciduous", "Unknown conifer", "Unknown evergreen", "Unknown", "Unknown", "Acer rubrum",
    ]


def test_ingest_skips_rows_it_cannot_trust():
    from predicted_tree_info import records_to_table

    rows = records_to_table(
        [
            record(tree_id="sat-1"),               # not a prediction id
            record(tree_id="pred-2", city="USNYC"),
            record(tree_id="pred-3", latitude=40.7),  # outside Boston
            record(tree_id="pred-4", latitude=None),
            record(tree_id="pred-5"),
        ],
        "USBOS",
    ).to_pylist()
    assert [r["tree_id"] for r in rows] == ["pred-5"]


def test_a_missing_staged_file_is_no_rows(tmp_path, monkeypatch):
    from predicted_tree_info import load_staged

    monkeypatch.setenv("PREDICTED_STAGING_URL", str(tmp_path / "{code}.parquet"))
    assert load_staged("USBOS") == []


def test_a_staged_file_is_read_in_batches_with_one_report(tmp_path, monkeypatch, capsys):
    """Boston's three million rows as one list of records ran the city job out
    of memory, so the file is worked through a batch at a time: the rows are
    the ones a single pass gives, the skip and cleanup lines print once, and an
    id repeated in a later batch is still refused."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    import predicted_tree_info as predicted

    records = [record(tree_id=f"pred-{n}") for n in range(7)] + [record(tree_id="pred-x", city="USNYC")]
    path = tmp_path / "usbos.parquet"
    pq.write_table(pa.Table.from_pylist(records), path)
    monkeypatch.setenv("PREDICTED_STAGING_URL", str(tmp_path / "{code}.parquet"))
    monkeypatch.setattr(predicted, "BATCH_ROWS", 3)

    tables = list(predicted.city_tables("USBOS"))
    assert len(tables) == 3
    whole = predicted.records_to_table(predicted.load_staged("USBOS"), "USBOS")
    capsys.readouterr()
    assert pa.concat_tables(tables).equals(whole)

    list(predicted.city_tables("USBOS"))
    assert capsys.readouterr().err.count("skipped 1 USBOS rows: another city's row") == 1

    pq.write_table(pa.Table.from_pylist(records[:4] + records[:1]), path)
    with pytest.raises(Exception, match="pred-0"):
        list(predicted.city_tables("USBOS"))


def test_a_row_group_outside_the_city_is_never_read(tmp_path, monkeypatch, capsys):
    """Seven cities read the Washington, DC run; a small one fetches only the
    row groups that reach its envelope.  One with a missing coordinate is read,
    so the row loop still reports it."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    import predicted_tree_info as predicted

    groups = [
        [record(tree_id="pred-in")],
        [record(tree_id="pred-far", latitude=40.0), record(tree_id="pred-far2", latitude=40.1)],
        [record(tree_id="pred-null", latitude=None), record(tree_id="pred-far3", latitude=40.0)],
    ]
    schema = pa.Table.from_pylist(groups[0]).schema
    with pq.ParquetWriter(tmp_path / "usbos.parquet", schema) as writer:
        for rows in groups:
            writer.write_table(pa.Table.from_pylist(rows, schema=schema))
    monkeypatch.setenv("PREDICTED_STAGING_URL", str(tmp_path / "{code}.parquet"))

    staged = predicted.staged_file("USBOS")
    assert [predicted.may_reach(staged.metadata.row_group(i), "USBOS") for i in range(3)] == [True, False, True]
    tables = list(predicted.city_tables("USBOS"))
    assert [row["tree_id"] for table in tables for row in table.to_pylist()] == ["pred-in"]
    report = capsys.readouterr().err
    assert "skipped 3 USBOS rows: outside USBOS" in report
    assert "skipped 1 USBOS rows: invalid coordinates" in report


def test_a_published_staged_file_is_read_by_range(tmp_path, monkeypatch):
    """Never whole, and pinned to the generation the first request saw."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    import predicted_tree_info as predicted
    from shared import boundary

    path = tmp_path / "usbos.parquet"
    pq.write_table(pa.Table.from_pylist([record(tree_id=f"pred-{n}") for n in range(50)]), path, row_group_size=10)
    data, asked = path.read_bytes(), []

    class Head:
        status_code = 200
        headers = {"x-goog-generation": "42"}

        def raise_for_status(self):
            pass

    def get_range(url, span):
        asked.append(url)
        if span.startswith("-"):
            start = max(0, len(data) - int(span[1:]))
            return start, data[start:]
        first, last = map(int, span.split("-"))
        return first, data[first : last + 1]

    monkeypatch.delenv("PREDICTED_STAGING_URL", raising=False)
    monkeypatch.setattr(boundary, "FOOTER_BYTES", 2048)
    monkeypatch.setattr(boundary, "_get_range", get_range)
    monkeypatch.setattr(predicted.requests, "head", lambda url, timeout: Head())

    rows = [row for table in predicted.city_tables("USBOS") for row in table.to_pylist()]
    assert len(rows) == 50
    assert len(asked) > 1 and all(url.endswith("usbos_predicted_staging.parquet?generation=42") for url in asked)
