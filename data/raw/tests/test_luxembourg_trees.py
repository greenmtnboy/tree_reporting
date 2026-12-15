"""Luxembourg's tree sources, offline: the ANF's national layers (shared/anf.py),
Luxembourg City's register (lulux/luxembourg_tree_info.py) and its remarkable
trees linked into it (lulux/luxembourg_remarkable_trees.py).  Fixtures are
shaped as the live layers were on 2026-12-15."""

from __future__ import annotations

import importlib.util
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pyarrow as pa
import pytest

from shared import anf
from shared.dutch import Register
from shared.ingest import DATA_SOURCES, DEAD_SPECIES, NOTABLE_DATA_SOURCES, UNKNOWN_SPECIES

RAW_DIR = Path(__file__).resolve().parents[1]


def load(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, RAW_DIR / path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str((RAW_DIR / path).parent))
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def register():
    return load("luxembourg_tree_info", "lulux/luxembourg_tree_info.py")


@pytest.fixture(scope="module")
def remarkable():
    return load("luxembourg_remarkable_trees", "lulux/luxembourg_remarkable_trees.py")


def point(lon, lat, **props):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": props}


# --- ANF national layers -----------------------------------------------------


def test_every_wired_commune_has_its_anf_label():
    wired = [label for label in DATA_SOURCES if label.startswith("ANF_LU")]
    assert len(wired) >= 80
    assert "ANF_LULUX" not in wired  # the city's remarkable trees are NOTABLE_LULUX


def test_remarkable_trees_are_keyed_on_the_regulation_number():
    rows = anf.remarkable_rows([point(6.1, 49.8, nr_id=156, essence="Tilia platyphyllos", interet="paysager")])
    assert rows == [{"tree_id": "anf-ar-156", "species": "Tilia platyphyllos", "latitude": 49.8, "longitude": 6.1}]


def test_service_trees_are_keyed_on_the_survey_tag_and_the_dead_are_dead():
    rows = anf.service_tree_rows([
        point(6.2, 49.9, Name="S1", Alter="Altbaum"),
        point(6.2, 49.9, Name="W 12", Alter="Plantation"),
        point(6.2, 49.9, Name="X3", Alter="Abgestorbener B."),
    ])
    assert [r["tree_id"] for r in rows] == ["anf-cormier-s1", "anf-cormier-w-12", "anf-cormier-x3"]
    assert [r["species"] for r in rows] == ["Sorbus domestica", "Sorbus domestica", DEAD_SPECIES]


def test_a_new_age_class_refuses_the_build():
    with pytest.raises(RuntimeError, match="unknown Alter"):
        anf.service_tree_rows([point(6.2, 49.9, Name="S1", Alter="Jungbaum")])


def test_anf_table_clips_to_the_commune_and_tags_its_source(monkeypatch):
    found = {
        anf.REMARKABLE: [point(6.2, 49.82, nr_id=7, essence="Quercus robur L.")],
        anf.SERVICE_TREES: [point(6.2, 49.82, Name="S1", Alter="Altbaum")],
    }
    monkeypatch.setattr(anf, "features", lambda collection, box, timeout=120: found[collection])
    table = anf.anf_table("LUEZD")
    assert table.column("data_source").to_pylist() == ["ANF_LUEZD", "ANF_LUEZD"]
    assert table.column("species").to_pylist() == ["Quercus robur", "Cormus domestica"]


def test_the_anf_stamp_is_the_newer_dataset(monkeypatch):
    stamps = iter(["2026-12-12T16:05:14+00:00", "2026-11-26T02:02:30+00:00"])
    monkeypatch.setattr(anf, "get_json_with_retry", lambda url, timeout=60: {"last_update": next(stamps)})
    assert anf.modified_at() == datetime(2026, 12, 12, 16, 5, 14, tzinfo=timezone.utc)


# --- Luxembourg City's register ----------------------------------------------


def ms(day: date) -> int:
    """Local midnight in winter, as the layer stores it (23:00 UTC the day before)."""
    moment = datetime(day.year, day.month, day.day, tzinfo=timezone.utc) - timedelta(hours=1)
    return int((moment - datetime(1970, 1, 1, tzinfo=timezone.utc)).total_seconds() * 1000)


def test_the_register_reads_guid_species_cultivar_crown_and_date(register):
    tree = register.read(
        {"BAUMID": "{ECC49C70-7D92-42AA-AAF9-EFBDE0F4A1C6}", "BAUMART": "Acer rubrum", "SORTE": "'Scanlon'",
         "KRONENDURCHMESSER": 1.0, "PFLANZDATUM": ms(date(2023, 1, 11))},
        Register(),
    )
    assert tree.number == "ecc49c70-7d92-42aa-aaf9-efbde0f4a1c6"
    assert (tree.species, tree.cultivar, tree.crown_m, tree.planted) == ("Acer rubrum", "Scanlon", 1.0, date(2023, 1, 11))


def test_a_cultivar_in_the_name_is_kept_when_sorte_is_empty(register):
    tree = register.read({"BAUMID": "x", "BAUMART": "Ulmus x hollandica 'Commelin'", "SORTE": None,
                          "KRONENDURCHMESSER": None, "PFLANZDATUM": None}, Register())
    assert (tree.species, tree.cultivar, tree.crown_m, tree.planted) == ("Ulmus x hollandica", "Commelin", None, None)


@pytest.mark.parametrize("name", ["k.A.", "Baumgruppe-gemischt"])
def test_no_name_and_mixed_groups_are_unknown(register, name):
    tree = register.read({"BAUMID": "x", "BAUMART": name, "SORTE": None, "KRONENDURCHMESSER": 3.0,
                          "PFLANZDATUM": None}, Register())
    assert tree.species == UNKNOWN_SPECIES


def test_a_planting_date_in_the_future_is_dropped(register):
    assert register.planted(ms(date(2923, 1, 1))) is None
    assert register.planted(ms(date(1874, 1, 1))) == date(1874, 1, 1)


# --- Luxembourg City's remarkable trees ---------------------------------------


def inventory(*trees) -> pa.Table:
    return pa.table({
        "tree_id": pa.array([t[0] for t in trees], type=pa.string()),
        "species": pa.array([t[1] for t in trees], type=pa.string()),
        "latitude": pa.array([t[2] for t in trees], type=pa.float64()),
        "longitude": pa.array([t[3] for t in trees], type=pa.float64()),
        "diameter_at_breast_height": pa.array([None] * len(trees), type=pa.float64()),
    })


def city_row(remarkable, key, species, lat, lon, guid=None):
    return {"tree_id": f"vdl-ar-{key}", "guid": guid, "species": species, "tree_name": None,
            "latitude": lat, "longitude": lon, "dbh_in": None,
            "significance": remarkable.CITY_REASON, "significance_source": remarkable.CITY_PAGE}


def national_row(remarkable, number, species, lat, lon, interet="paysager"):
    return {"tree_id": f"anf-ar-{number}", "species": species, "tree_name": None, "latitude": lat,
            "longitude": lon, "dbh_in": None, "significance": remarkable.national_reason(interet),
            "significance_source": remarkable.NATIONAL_PAGE}


def test_notable_lulux_is_registered():
    assert NOTABLE_DATA_SOURCES["LULUX"] == "NOTABLE_LULUX"
    assert "NOTABLE_LULUX" in DATA_SOURCES


def test_the_national_reason_quotes_the_regulation(remarkable):
    assert remarkable.national_reason("paysager / dendrologique") == (
        "Classed a remarkable tree of the Grand Duchy by grand-ducal regulation, for its landscape and "
        "dendrological interest (intérêt paysager / dendrologique)."
    )
    assert remarkable.national_reason(None).endswith("regulation.")


def test_city_rows_link_by_guid_then_by_the_rule_and_a_shared_tree_is_one_row(remarkable):
    lat, lon = 49.61, 6.13
    held = inventory(
        ("vdl-aaa", "Fagus sylvatica", lat, lon),
        ("vdl-bbb", "Quercus robur", lat + 0.0001, lon),       # 11 m north
        ("vdl-ccc", "Platanus x hispanica", lat + 0.01, lon),  # far from everything
    )
    city = [
        city_row(remarkable, "aaa", "Fagus sylvatica", lat, lon, guid="aaa"),
        city_row(remarkable, "oid-9", "Quercus robur", lat + 0.0001, lon + 0.00005),  # no GUID, 4 m off
        city_row(remarkable, "oid-10", "Taxus baccata", lat, lon),                     # no tree of its genus
    ]
    national = [
        national_row(remarkable, 1, "Fagus sylvatica", lat + 0.00002, lon),  # the city's beech
        national_row(remarkable, 2, "Tilia sp.", lat, lon),                   # no lime held
    ]
    table = remarkable.build(city, national, held)
    rows = {r["tree_id"]: r for r in table.to_pylist()}
    assert set(rows) == {"vdl-ar-aaa", "vdl-ar-oid-9"}
    assert rows["vdl-ar-aaa"]["linked_tree_id"] == "vdl-aaa"
    assert rows["vdl-ar-oid-9"]["linked_tree_id"] == "vdl-bbb"
    assert rows["vdl-ar-aaa"]["significance"].startswith("Classed a remarkable tree")
    assert rows["vdl-ar-aaa"]["significance"].endswith(remarkable.CITY_REASON)
    assert rows["vdl-ar-aaa"]["significance_source"] == remarkable.NATIONAL_PAGE
    assert set(table.column("data_source").to_pylist()) == {"NOTABLE_LULUX"}
