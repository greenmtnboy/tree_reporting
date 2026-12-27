"""Münster's genus-only register (demst/muenster_tree_info.py)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

RAW = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAW))

_spec = importlib.util.spec_from_file_location("muenster_tree_info", RAW / "demst" / "muenster_tree_info.py")
muenster = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(muenster)


def test_groups_and_empty_sites_are_dropped_and_unrecorded_genera_are_unknown():
    rows = [
        {"WKT": "POINT (7.61 51.97)", "baumgruppe": "Tilia"},
        {"WKT": "POINT (7.62 51.97)", "baumgruppe": "Baumgruppe"},
        {"WKT": "POINT (7.63 51.97)", "baumgruppe": "Standort"},
        {"WKT": "POINT (7.64 51.97)", "baumgruppe": "Leerer Standort"},
        {"WKT": "POINT (7.65 51.97)", "baumgruppe": "Baum Amt62"},
        {"WKT": "POINT (7.66 51.97)", "baumgruppe": ""},
        {"WKT": "POINT (7.67 51.97)", "baumgruppe": "Malus-Hybride"},
        {"WKT": "", "baumgruppe": "Acer"},
    ]
    table = muenster.transform(rows)
    assert table["species"].to_pylist() == ["Tilia", None, None, "Malus"]
    assert table["longitude"].to_pylist() == [7.61, 7.65, 7.66, 7.67]
    assert table["latitude"].to_pylist() == [51.97] * 4


def test_parse_point_reads_wkt_longitude_first():
    assert muenster.parse_point("POINT (7.61234661409564 51.9746341864951)") == (7.61234661409564, 51.9746341864951)
    assert muenster.parse_point("LINESTRING (7 51, 8 52)") is None
