"""The Flemish heritage register as a municipality's landmarks (shared/onroerend_erfgoed.py)."""

from __future__ import annotations

import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared import onroerend_erfgoed as register  # noqa: E402

POINT = {"type": "Point", "coordinates": [4.5, 51.25]}


def feature(key, name, locatie="Kerkstraat 1 (Schoten)", geometry=POINT, **props):
    return {"geometry": geometry, "properties": {
        "aanduid_id": key, "naam": name, "locatie": locatie, "geld_start": "1995-03-22", **props}}


def test_a_row_without_a_name_or_in_the_past_is_dropped():
    counts: Counter = Counter()
    rows = register.landmark_rows(
        [feature(1, "Kasteel"), feature(2, " "), feature(3, "Hoeve", geld_einde="2001-01-01")],
        "BESCT", "Schoten", "Protected monument", "schoten", counts,
    )
    assert [r["landmark_id"] for r in rows] == ["schoten-1"]
    assert rows[0]["address"] == "Kerkstraat 1"
    assert rows[0]["designation_date"] == date(1995, 3, 22)
    assert counts == {"no id, name or geometry": 1, "designation ended": 1}


def test_a_repeated_name_takes_its_address_and_an_empty_layer_is_allowed(monkeypatch):
    found = {"ps:ps_bes_monument": [feature(1, "Hoeve"), feature(2, "Hoeve", "Dorp 2 (Schoten)")]}
    monkeypatch.setattr(register, "staged_features", lambda _, layer, containing: found.get(layer, []))
    table = register.protected_heritage("BESCT", "Schoten", "schoten")
    assert table["name"].to_pylist() == ["Hoeve, Kerkstraat 1", "Hoeve, Dorp 2"]


def test_nothing_in_any_layer_raises(monkeypatch):
    monkeypatch.setattr(register, "staged_features", lambda _, layer, containing: [])
    with pytest.raises(RuntimeError, match="no designation"):
        register.protected_heritage("BESCT", "Schoten", "schoten")
