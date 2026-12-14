"""What the Dutch register ingests share (`shared/dutch.py`) and Almelo's names.

Every input here is a value one of the Dutch registers published in December
2026; the taxonomy of the name table is reviewed by reading it.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))

from shared.dutch import (  # noqa: E402
    ClassReader,
    Register,
    Tree,
    TrunkReader,
    build_table,
    measured_cm,
    parse_name,
    planted_at_age,
    planting_date,
    register_table,
)
from shared.ingest import UNKNOWN_SPECIES, sanitize_species  # noqa: E402
from shared.species.dutch import (  # noqa: E402
    DUTCH_SPECIES,
    dutch_name_key,
    species_from_dutch_name,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Quercus robur", ("Quercus robur", None)),
        ("Fraxinus excelsior 'Westhof's Glorie'", ("Fraxinus excelsior", "Westhof's Glorie")),
        ("Malus domestica cv. (consumptieappel)", ("Malus domestica", None)),
        ("Prunus avium 'cv' (consumptiekers)", ("Prunus avium", None)),
        ("Quercus robur (groep van 5)", ("Quercus robur", None)),
        ("Acer rubrum RED SUNSET ('Franksred')", ("Acer rubrum", "Franksred")),
        ("Acer Platanoides 'Farlake's Green'", ("Acer platanoides", "Farlake's Green")),
        ("Tilia xeuropaea 'Pallida'", ("Tilia x europaea", "Pallida")),
        ("Tilia \u00d7europaea 'Pallida'", ("Tilia x europaea", "Pallida")),
        ("Crataegus (x) media 'Paul's Scarlet'", ("Crataegus x media", "Paul's Scarlet")),
        ("Fraxinus xanthoxyloides var. dumosa", ("Fraxinus xanthoxyloides", None)),
        # A capital after the genus is a cultivar, never an epithet to lower-case.
        ("Ulmus Nanguen", ("Ulmus", "Nanguen")),
        ("Betula pendula Obelisk", ("Betula pendula", "Obelisk")),
        ("Ulmus resista 'New Horizon'", ("Ulmus", "New Horizon")),
        ("Ulmus 577", ("Ulmus", None)),
        ("Malus hybride", ("Malus", None)),
        ("Platanus acerifolia / x hispanica", ("Platanus acerifolia", None)),
        ("Prunus accolade", ("Prunus", "Accolade")),
        ("AAA Onbekend Bert", (UNKNOWN_SPECIES, None)),
        ("Diversen", (UNKNOWN_SPECIES, None)),
        ("Nader te bepalen", (UNKNOWN_SPECIES, None)),
        ("Boom\u00a0NTB", (UNKNOWN_SPECIES, None)),
        ("", (UNKNOWN_SPECIES, None)),
        (None, (UNKNOWN_SPECIES, None)),
    ],
)
def test_parse_name(raw, expected):
    assert parse_name(raw) == expected


@pytest.mark.parametrize(
    ("raw", "year"),
    [(1980, 1980), ("1980", 1980), (1980.0, 1980), ("2013-2014", 2014), ("2004-2006", 2005),
     (0, None), ("0", None), (None, None), ("N.v.t.", None), ("1", None)],
)
def test_planting_date(raw, year):
    assert planting_date(raw) == (date(year, 1, 1) if year else None)


@pytest.mark.parametrize(
    ("raw", "scale", "expected"),
    [
        ("30 - 50", 1, 40),
        ("20 tot 30 cm.", 1, 25),
        ("< 20", 1, 10),
        ("> 100", 1, 110),
        ("0,25 - 0,50 m", 100, 37.5),
        ("tot 0,2 m.", 100, 10),
        ("1,0 tot 1,25 m.", 100, 112.5),
        ("1,5 m. en groter", 100, 165),
        ("c. 6 - 10 m", 1, 8),
        ("f. > 30 m", 1, 33),
        ("Niet te beoordelen", 1, None),
        ("-", 1, None),
        (None, 1, None),
    ],
)
def test_class_midpoints(raw, scale, expected):
    reader = ClassReader("KLASSE", scale=scale)
    got = reader(raw)
    assert got == (pytest.approx(expected) if expected is not None else None)
    assert not reader.unread


def test_an_unreadable_class_refuses_above_one_percent():
    reader = ClassReader("KLASSE")
    for _ in range(99):
        reader("< 20")
    reader("dik")
    reader.check("Test")  # 1 in 100
    reader("dun")
    with pytest.raises(RuntimeError, match="changed the column"):
        reader.check("Test")


def test_a_typed_year_is_not_a_diameter():
    assert measured_cm(40.0) == 40
    assert measured_cm("46") == 46
    assert [measured_cm(v) for v in (0, 2004.0, None, "")] == [None] * 4


def test_a_trunk_class_is_read_in_its_own_unit():
    reader = TrunkReader("KLASSE")
    assert [reader(v) for v in ("0,3 tot 0,5 m.", "31-50 cm", "30 - 50 cm")] == pytest.approx([40, 40.5, 40])
    assert reader(None) is None


@pytest.mark.parametrize(
    ("age", "year"), [("56 jaar", 1970), (25, 2001), ("25.0", 2001), ("", None), (None, None), ("oud", None)]
)
def test_planted_at_age(age, year):
    assert planted_at_age(age, 2026) == (date(year, 1, 1) if year else None)


def rows(*numbers):
    return [({"n": n}, 52.0 + i / 1000, 5.0) for i, n in enumerate(numbers)]


def read(row, register):
    if row["n"] == "stump":
        return register.drop("stump")
    return Tree(number=row["n"], species="Quercus robur")


def ids(*numbers, **kwargs):
    table = build_table(rows(*numbers), read, city="Test", city_code="NLXXX", prefix="t", **kwargs)
    return table["tree_id"].to_pylist()


def test_a_row_without_a_number_is_dropped():
    assert ids("a", None, "stump", "b") == ["t-a", "t-b"]


def test_placed_ids_key_missing_and_repeated_numbers_on_position():
    assert ids("a", None, "b", "b", placed_ids=True) == [
        "t-a", "t-5.0000000_52.0010000", "t-5.0000000_52.0020000", "t-5.0000000_52.0030000",
    ]


def test_a_register_that_lands_outside_its_city_is_refused():
    """Velsen's first run had latitude and longitude swapped and published nothing."""
    swapped = [({"n": str(i)}, 4.6, 52.45) for i in range(10)]
    with pytest.raises(RuntimeError, match="0 of 10 trees stand inside NLVEL"):
        register_table(read, city="Velsen", city_code="NLVEL", data_source="VELSEN_OPENDATA",
                prefix="velsen", rows=swapped)


def test_the_dutch_table_is_in_lookup_form():
    for key, value in DUTCH_SPECIES.items():
        assert dutch_name_key(key) == key
        species, cultivar = value if isinstance(value, tuple) else (value, None)
        assert sanitize_species(species) is not None, key
        assert cultivar is None or cultivar.strip() == cultivar


def test_dutch_names_resolve():
    assert species_from_dutch_name("Zomereik") == ("Quercus robur", None)
    assert species_from_dutch_name("Pluim-es ") == ("Fraxinus ornus", None)
    assert species_from_dutch_name("Koningslinde") == ("Tilia x europaea", "Pallida")
    assert species_from_dutch_name("Linde") == ("Tilia", None)
    assert species_from_dutch_name("Onzinboom") == (None, None)
    assert species_from_dutch_name(None) == (None, None)


@pytest.fixture(scope="module")
def deventer():
    spec = importlib.util.spec_from_file_location("deventer", RAW_DIR / "nldev/deventer_tree_info.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("latin", "dutch", "expected"),
    [
        ("Schone van Boskoop", "Appel", ("Malus domestica", "Schone van Boskoop")),
        ("Spekpeer", "Spekpeer", ("Pyrus communis", "Spekpeer")),
        ("Domenisca", "Domenisca", (UNKNOWN_SPECIES, None)),  # never a genus
        ("Malus domestica 'Elstar", "Appel", ("Malus domestica", "Elstar")),
        ("Quercus robur", "Zomereik", ("Quercus robur", None)),
    ],
)
def test_deventers_orchard_varieties(deventer, latin, dutch, expected):
    row = {"i_boomsoort_latijn": latin, "i_boomsoort_nederlands": dutch}
    assert deventer.name_of(row) == expected


def ingest(path: str):
    spec = importlib.util.spec_from_file_location(Path(path).stem, RAW_DIR / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reimerswaals_year_read_as_a_day_number():
    year_of = ingest("nlrew/reimerswaal_tree_info.py").year_of
    # 2 June 1905, the 1,980th day after 30 December 1899.
    assert year_of(-2038089600000) == date(1980, 1, 1)
    assert year_of(-2209161600000) is None  # 0
    assert year_of(None) is None


def test_sliedrechts_glued_names():
    unglue = ingest("nlsld/sliedrecht_tree_info.py").unglue
    assert parse_name(unglue('Fagus sylvaticaDawyck Gold""')) == ("Fagus sylvatica", "Dawyck Gold")
    assert parse_name(unglue('MalusEvereste""')) == ("Malus", "Evereste")
    assert unglue("Acer campestre") == "Acer campestre"


def test_lochems_impossible_trunk_class():
    module = ingest("nllch/lochem_tree_info.py")
    tree = module.read({"objectnr": "b1", "latijn": "Quercus robur", "stamdiam": "\u2265 150 cm"}, Register())
    assert (tree.number, tree.species, tree.dbh_cm) == ("b1", "Quercus robur", None)


def test_woerdens_one_centimetre_trunks_are_unrecorded():
    from shared.woerden_trees import read as read_woerden

    row = {"BEHEEROBJECTOMSCHRIJVING": "WO1.bm1", "BOOMSORTIMENT": "Bol Acacia", "AANLEGJAAR": 1990}
    trees = [read_woerden(row | {"DIAMETER": d}, Register()) for d in (0, 1, 30)]
    assert [t.dbh_cm for t in trees] == [None, None, 30]
    assert trees[0].species == "Robinia pseudoacacia"


def test_a_misspelled_name_folds_onto_kews():
    assert sanitize_species("Metasequoia glyptostroboide") == "Metasequoia glyptostroboides"
