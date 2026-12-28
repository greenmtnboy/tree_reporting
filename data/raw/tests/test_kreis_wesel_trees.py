"""The Kreis Wesel's road trees (shared/kreis_wesel_trees.py): staged once, read by town.

The layer is one district's, spread over a dozen towns; it is read by the
`register-kreiswesel` job and every town reads its own box of the copy.  These
hold the reader's parsing, the clip to the town's line, and that the towns,
the manifests and the register agree.
"""

from __future__ import annotations

import ast
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

import pytest

RAW_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAW_DIR))

from shared import kreis_wesel_trees as kw  # noqa: E402
from shared.ingest import city_boundary  # noqa: E402


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("unbekannt", (None, None)),
        ("Kastanie", (None, None)),
        ("", (None, None)),
        ("Ahorn", ("Acer", None)),
        ("  Roteiche ", ("Quercus rubra", None)),
        ("Säuleneiche", ("Quercus robur", "Fastigiata")),
        ("Wildkrische", ("Prunus avium", None)),
        ("Roßkastanie", ("Aesculus hippocastanum", None)),
    ],
)
def test_a_german_name_maps_to_its_latin_name(raw, expected):
    assert kw.parse_name(raw) == expected


def test_an_unmapped_german_name_refuses_the_read():
    with pytest.raises(RuntimeError, match="no Latin name"):
        kw.parse_name("Mammutbaum")


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("9,00", 9.0),
        ("3,90 m", 3.9),
        ("12", 12.0),
        (7.5, 7.5),
        ("0,45 - 0,80", None),
        ("N.N.", None),
        ("o.A.", None),
        (" ", None),
        (None, None),
        ("0,00", None),
    ],
)
def test_a_measurement_is_metres_or_unrecorded(raw, expected):
    assert kw.metres(raw) == expected


def test_the_stamp_is_the_monday_of_the_read_week():
    saturday = datetime(2026, 12, 26, 23, 5, tzinfo=timezone.utc)
    assert kw.read_week(saturday) == datetime(2026, 12, 21, tzinfo=timezone.utc)
    assert kw.read_week(datetime(2026, 12, 21, tzinfo=timezone.utc)) == datetime(2026, 12, 21, tzinfo=timezone.utc)


def _feature(lon: float, lat: float, **props) -> dict:
    return {"geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": props}


def _inside(code: str) -> tuple[float, float]:
    """A (lon, lat) inside the town's line: a grid point of its envelope."""
    boundary = city_boundary(code)
    lat0, lat1, lon0, lon1 = tomllib.loads((RAW_DIR / code.lower() / "city.toml").read_text(encoding="utf-8"))[
        "territory"
    ][0]
    for i in range(1, 20):
        for j in range(1, 20):
            lat, lon = lat0 + (lat1 - lat0) * i / 20, lon0 + (lon1 - lon0) * j / 20
            if boundary.contains(lat, lon):
                return lon, lat
    raise AssertionError(f"no point inside {code}")


def test_a_town_keeps_only_the_trees_inside_its_line():
    wesel, xanten = _inside("DEWES"), _inside("DEXAN")
    features = [
        _feature(*wesel, BAUMART="Linde", BAUMHOEHE="12,00", KRONENDURCHMESSER="8 m", UMFANG="1,57", PFLANZJAHR=2016),
        _feature(wesel[0] + 0.001, wesel[1], BAUMART="unbekannt", UMFANG="0,45 - 0,80"),
        _feature(*xanten, BAUMART="Eiche"),
        {"geometry": None, "properties": {"BAUMART": "Ahorn"}},
    ]
    table = kw.town_table("DEWES", features).to_pylist()
    assert {row["city"] for row in table} == {"DEWES"}
    assert {row["data_source"] for row in table} == {"KREIS_WESEL_ROADS"}
    assert sorted(row["species"] for row in table) == ["Tilia", "Unknown"]
    linde = next(row for row in table if row["species"] == "Tilia")
    assert linde["height_m"] == 12.0 and linde["crown_width_m"] == 8.0
    # A 1.57 m girth is a 50 cm trunk, published in inches.
    assert linde["diameter_at_breast_height"] == pytest.approx(50 / 2.54, abs=0.05)
    assert linde["plant_date"].year == 2016
    assert linde["tree_id"].startswith("kreiswesel-")


def test_a_town_not_in_the_list_is_refused():
    with pytest.raises(ValueError, match="TOWNS"):
        kw.town_table("DEKLE", [])


def _manifests() -> dict[str, dict]:
    return {
        path.parent.name.upper(): tomllib.loads(path.read_text(encoding="utf-8"))
        for path in RAW_DIR.glob("*/city.toml")
    }


def test_the_towns_that_read_the_layer_are_the_towns_that_publish_it():
    readers = {code for code, m in _manifests().items() if kw.DATA_SOURCE in m.get("municipal_sources", [])}
    assert readers == set(kw.TOWNS)
    for code in kw.TOWNS:
        assert _manifests()[code]["name"].startswith(kw.TOWNS[code].split(" ")[0])


def _calls_town_table(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", None) == "town_table"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    }


def test_every_town_reads_its_own_rows():
    called: dict[str, set[str]] = {}
    for path in RAW_DIR.glob("*/*.py"):
        for code in _calls_town_table(path):
            called.setdefault(code, set()).add(path.parent.name)
    assert set(called) == set(kw.TOWNS)
    for code, dirs in called.items():
        assert dirs == {code.lower()}, f"{code} is read from {sorted(dirs)}"


def test_no_town_asks_the_wfs_for_the_layer():
    """The layer is read by the register job (register_staging/portals.py) only."""
    offenders = []
    for path in RAW_DIR.rglob("*.py"):
        if {"tests", "tools"} & set(path.relative_to(RAW_DIR).parts):
            continue
        text = path.read_text(encoding="utf-8")
        if "town_features" in text and ("kwes_baum" in text or "kreis_wesel_trees" in text):
            offenders.append(str(path.relative_to(RAW_DIR)))
    assert not offenders, "read the staged copy (shared/kreis_wesel_trees.town_table):\n  " + "\n  ".join(offenders)
