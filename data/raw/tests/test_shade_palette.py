"""The leaf shades packed for the map at publish time (enrichment/_shade_palette.py)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pyarrow as pa
import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))

from enrichment._shade_palette import (  # noqa: E402
    BARE_BRANCH_COLOR,
    PACKED_COLUMNS,
    assert_packed_shades,
    fine_shade_map,
    fitted_shade_map,
    packed_shades,
    phase_shades,
    with_packed_shades,
)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "shade_palette.json").read_text())


def test_palettes_match_the_browsers_fits():
    assert fitted_shade_map(FIXTURE["input"], FIXTURE["overview_count"]) == FIXTURE["overview"]
    assert fine_shade_map(FIXTURE["input"], FIXTURE["fine_budget"]) == FIXTURE["fine"]


def test_the_fixture_exercises_binning_and_leaves_out_non_colours():
    assert len(set(FIXTURE["fine"].values())) == FIXTURE["fine_budget"]
    assert "not a colour" not in FIXTURE["fine"]
    assert FIXTURE["fine"]["#ABCDEF"].startswith("#")


@pytest.mark.parametrize(
    "row, expected",
    [
        ({"foliage_colors": ["#2e7d32"], "fall_foliage_colors": ["#c62828"], "is_evergreen": False, "trunk_color": "#5d4037"},
         (["#2e7d32"], ["#c62828"], ["#5d4037"])),
        ({"foliage_colors": ["#2e7d32"], "fall_foliage_colors": ["#c62828"], "is_evergreen": False, "trunk_color": None},
         (["#2e7d32"], ["#c62828"], [BARE_BRANCH_COLOR])),
        ({"foliage_colors": ["#2e7d32"], "fall_foliage_colors": ["#c62828"], "is_evergreen": True, "trunk_color": "#5d4037"},
         (["#2e7d32"], ["#2e7d32"], ["#2e7d32"])),
        ({"foliage_colors": ["#2e7d32"], "fall_foliage_colors": ["#c62828"], "is_evergreen": None, "trunk_color": "#5d4037"},
         (["#2e7d32"], ["#c62828"], ["#2e7d32"])),
        ({"foliage_colors": ["#2e7d32"], "fall_foliage_colors": [], "is_evergreen": False, "trunk_color": "#5d4037"},
         (["#2e7d32"], ["#2e7d32"], ["#5d4037"])),
    ],
)
def test_phase_shades_follow_species_shade_sql(row, expected):
    assert phase_shades(row) == expected


def _table(rows: list[dict]) -> pa.Table:
    return pa.Table.from_pylist(rows, schema=pa.schema([
        ("species", pa.string()),
        ("foliage_colors", pa.list_(pa.string())),
        ("fall_foliage_colors", pa.list_(pa.string())),
        ("trunk_color", pa.string()),
        ("is_evergreen", pa.bool_()),
    ]))


ROWS = [
    {"species": "Acer rubrum", "foliage_colors": ["#3e7a3a", "#4a6b2a"], "fall_foliage_colors": ["#c62828"], "trunk_color": "#6d6d6d", "is_evergreen": False},
    {"species": "Pinus strobus", "foliage_colors": ["#2f5a3a", "nonsense"], "fall_foliage_colors": None, "trunk_color": "#4e3b2c", "is_evergreen": True},
    {"species": "Unknown", "foliage_colors": None, "fall_foliage_colors": None, "trunk_color": None, "is_evergreen": None},
]


def test_packing_snaps_each_phase_and_counts_it():
    (fine, overview, counts), (pine, _, pine_counts), unknown = packed_shades(ROWS)
    assert counts == [2, 1, 1]
    assert len(fine) == len(overview) == 4
    assert pine_counts == [1, 1, 1]
    assert len(set(pine)) == 1
    assert unknown == (None, None, None)


def test_a_stale_table_is_refused():
    table = with_packed_shades(_table(ROWS))
    assert set(PACKED_COLUMNS) <= set(table.schema.names)
    assert_packed_shades(table)
    edited = table.set_column(1, "foliage_colors", pa.array([["#ff00ff"], ["#2f5a3a"], None], type=pa.list_(pa.string())))
    with pytest.raises(RuntimeError, match="stale"):
        assert_packed_shades(edited)
    assert_packed_shades(with_packed_shades(edited))


def test_an_unpacked_table_is_refused():
    with pytest.raises(RuntimeError, match="leaf_shades"):
        assert_packed_shades(_table(ROWS))
