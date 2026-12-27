"""Vancouver's heritage register as the city republished it in December 2026."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cavan"))
import vancouver_landmarks as vancouver  # noqa: E402


def record(address, name=None, lon=-123.1, **fields):
    return {
        "address": address, "building_name_specifics": name, "category": "Buildings",
        "heritage_classification": None, "geo_point_2d": {"lon": lon, "lat": 49.27}, **fields,
    }


def test_an_unnamed_house_is_called_by_its_address():
    row = vancouver.landmark_rows([record("2864 W 3RD AVE")])[0]
    assert (row["landmark_id"], row["name"]) == ("cavan-2864-w-3rd-ave", "2864 W 3rd Ave")


def test_buildings_sharing_an_address_keep_their_own_ids():
    rows = vancouver.landmark_rows([record("4070 OAK ST", "Barn"), record("4070 OAK ST", "Hall")])
    assert [r["landmark_id"] for r in rows] == ["cavan-4070-oak-st-barn", "cavan-4070-oak-st-hall"]


def test_two_spellings_of_one_site_keep_the_fuller_whatever_the_order():
    pair = [record("HEATLEY N. FT", "Shed #1", lon=-123.22), record("HEATLEY N. FT.", "Shed #1", lon=-123.09)]
    for records in (pair, pair[::-1]):
        assert [r["longitude"] for r in vancouver.landmark_rows(records)] == [-123.09]


def test_a_renamed_field_fails_loudly():
    with pytest.raises(RuntimeError, match="lost its fields"):
        vancouver.landmark_rows([{"id": 1, "geo_point_2d": None}])
