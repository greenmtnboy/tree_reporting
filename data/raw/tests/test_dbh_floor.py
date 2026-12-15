"""Shared, source-declared DBH floors; no blanket age-based DBH rejection."""

from datetime import date
from pathlib import Path
import runpy
import sys

import pyarrow as pa
import pytest
import trilogy.io

RAW = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW))

from shared.ingest import DbhFloorPolicy, enforce_tree_schema, report_species_cleanup

AS_OF = date(2026, 11, 14)


def table(values, dates, *, city="USSFO", start=0):
    return pa.table({
        "tree_id": [f"tree-{i + start}" for i in range(len(values))],
        "city": [city] * len(values),
        "species": ["Tilia americana"] * len(values),
        "diameter_at_breast_height": pa.array(values, type=pa.float64()),
        "plant_date": pa.array(dates, type=pa.date32()),
    })


@pytest.mark.parametrize("city,source", [("USSFO", "SF_OPENDATA"), ("USNYC", "NYC_OPENDATA")])
def test_same_policy_works_for_any_city_without_dropping_rows(city, source):
    dates = [date(2004, 3, 1), date(2016, 11, 14), date(2016, 11, 15),
             date(2024, 5, 1), None, date(1990, 1, 1), date(1990, 1, 1), date(1990, 1, 1)]
    raw = table([3, 3, 3, 3, 3, 4, 3.00001, None], dates, city=city)
    out = enforce_tree_schema(raw, data_source=source, dbh_floor=DbhFloorPolicy(3), as_of=AS_OF)
    assert out["diameter_at_breast_height"].to_pylist() == [None, None, 3, 3, 3, 4, 3.00001, None]
    assert out["plant_date"].to_pylist() == dates
    assert out["tree_id"].to_pylist() == raw["tree_id"].to_pylist()
    assert out["diameter_at_breast_height"].type == pa.float64()
    assert out["plant_date"].type == pa.date32()
    assert raw["diameter_at_breast_height"][0].as_py() == 3  # input is immutable


def test_without_policy_small_old_measurements_are_kept():
    out = enforce_tree_schema(table([3, 2], [date(1980, 1, 1)] * 2),
                              data_source="NYC_OPENDATA", as_of=AS_OF)
    assert out["diameter_at_breast_height"].to_pylist() == [3, 2]


def test_configurable_floor_age_and_remapped_columns_after_unit_conversion():
    floor = 20 / 2.54  # a hypothetical source's documented 20 cm floor, in canonical inches
    raw = table([floor, floor, 3], [date(2006, 11, 14), date(2006, 11, 15), date(1990, 1, 1)])
    raw = raw.rename_columns(["id", "town", "taxon", "diameter", "planted"])
    out = enforce_tree_schema(raw, data_source="NYC_OPENDATA", as_of=AS_OF,
                              dbh_floor=DbhFloorPolicy(floor, 20), columns={
                                  "tree_id": "id", "city": "town", "species": "taxon",
                                  "diameter_at_breast_height": "diameter", "plant_date": "planted"})
    assert out["diameter"].to_pylist() == [None, floor, 3]


def test_invalid_planting_dates_cannot_invalidate_the_diameter():
    dates = [date(1000, 1, 1), date(2027, 1, 1), date(2000, 1, 1)]
    summary = {}
    out = enforce_tree_schema(table([3, 3, 3], dates), data_source="SF_OPENDATA",
                              as_of=AS_OF, dbh_floor=DbhFloorPolicy(3), summary=summary)
    assert out["plant_date"].to_pylist() == [None, None, date(2000, 1, 1)]
    assert out["diameter_at_breast_height"].to_pylist() == [3, 3, None]
    assert summary["implausible_plant_date"] == 2
    assert summary["aged_dbh_floor"] == 1


def test_leap_day_cutoff():
    out = enforce_tree_schema(table([3, 3], [date(2014, 2, 28), date(2014, 3, 1)]),
                              data_source="SF_OPENDATA", as_of=date(2024, 2, 29),
                              dbh_floor=DbhFloorPolicy(3))
    assert out["diameter_at_breast_height"].to_pylist() == [None, 3]


@pytest.mark.parametrize("missing", ["plant_date", "diameter_at_breast_height"])
def test_absent_optional_column_is_safe(missing):
    raw = table([3], [date(1990, 1, 1)]).drop([missing])
    out = enforce_tree_schema(raw, data_source="SF_OPENDATA", dbh_floor=DbhFloorPolicy(3), as_of=AS_OF)
    assert out[missing].to_pylist() == [None]
    if missing == "plant_date":
        assert out["diameter_at_breast_height"].to_pylist() == [3]


def test_streaming_chunked_and_second_pass_agree_and_report_once(capsys):
    pages = [table([3, 4], [date(2000, 1, 1)] * 2),
             table([3, None], [date(2000, 1, 1)] * 2, start=2)]
    summary, seen = {}, set()
    kwargs = dict(data_source="SF_OPENDATA", dbh_floor=DbhFloorPolicy(3), as_of=AS_OF)
    outputs = [enforce_tree_schema(page, seen_ids=seen, summary=summary, **kwargs) for page in pages]
    assert summary["aged_dbh_floor"] == 2
    assert capsys.readouterr().err == ""
    report_species_cleanup(summary, city="Test")
    assert "2 diameter(s) matched the source's DBH floor" in capsys.readouterr().err
    combined = enforce_tree_schema(pa.concat_tables(pages), summary={}, **kwargs)
    assert combined.equals(pa.concat_tables(outputs))
    second_summary = {}
    second = enforce_tree_schema(combined, summary=second_summary, **kwargs)
    assert second.select(combined.column_names).equals(combined)
    assert second_summary.get("aged_dbh_floor", 0) == 0


def test_empty_table_is_safe():
    out = enforce_tree_schema(table([], []), data_source="SF_OPENDATA", dbh_floor=DbhFloorPolicy(3), as_of=AS_OF)
    assert out.num_rows == 0


@pytest.mark.parametrize("floor", [0, -1, float("nan"), float("inf"), True])
def test_invalid_floor_policy(floor):
    with pytest.raises(ValueError, match="floor"):
        DbhFloorPolicy(floor)


@pytest.mark.parametrize("years", [0, -1, 1.5, True])
def test_invalid_age_policy(years):
    with pytest.raises(ValueError, match="age"):
        DbhFloorPolicy(3, years)


def test_sf_entrypoint_enables_shared_policy_before_emitting(monkeypatch):
    from shared import ingest
    from shared.platforms import socrata

    rows = [dict(treeid="1", species="Lophostemon confertus :: Brisbane Box", planttype="Tree",
                 planteddate="2004-03-01", mapdbh="3", latitude="37.77", longitude="-122.42"),
            dict(treeid="2", species="Tilia americana", planttype="Tree",
                 planteddate=None, mapdbh="3", latitude="37.77", longitude="-122.42")]
    emitted = []
    monkeypatch.setattr(socrata, "iter_rows", lambda *args, **kwargs: iter([rows]))
    monkeypatch.setattr(ingest, "validate_coordinates", lambda value, **kwargs: value)
    monkeypatch.setattr(trilogy.io, "run", lambda source: emitted.append(source()) or 0)
    with pytest.raises(SystemExit) as exited:
        runpy.run_path(str(RAW / "ussfo/sf_tree_info.py"), run_name="__main__")
    assert exited.value.code == 0
    assert len(emitted) == 1
    assert emitted[0]["diameter_at_breast_height"].to_pylist() == [None, 3]
    assert emitted[0]["plant_date"].to_pylist() == [date(2004, 3, 1), None]
