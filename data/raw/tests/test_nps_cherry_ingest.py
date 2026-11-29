"""The National Park Service's National Mall cherry-tree layer: the id, the
species fallbacks, the dead-tree filter and the crown width, pinned without a
network fetch."""

from pathlib import Path
import importlib.util
import sys

import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))

_spec = importlib.util.spec_from_file_location("nps_cherry_tree_info", RAW_DIR / "uswas" / "nps_cherry_tree_info.py")
assert _spec and _spec.loader
nps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nps)


def _feature(**attrs):
    base = {"GlobalID": "bc4b4680-8571-4fbd-83a4-d939497af323", "SCI_NM": "Prunus", "CMMN_NM": "Flowering cherry spp."}
    base.update(attrs)
    return {"attributes": base, "geometry": {"x": -77.0372, "y": 38.8840}}


def test_global_id_is_prefixed_and_lowered():
    assert nps.tree_id_for("{BC4B4680-8571-4FBD-83A4-D939497AF323}") == "nama-bc4b4680-8571-4fbd-83a4-d939497af323"
    assert nps.tree_id_for(None) is None


@pytest.mark.parametrize(
    "scientific, common, expected",
    [
        # The common name says which cherry when the scientific name is empty.
        (None, "Kwanzan Cherry", "Prunus serrulata 'Kanzan'"),
        (None, "Yoshino Cherry", "Prunus × yedoensis"),
        ("Prunus", "Yoshino Cherry", "Prunus × yedoensis"),
        # The layer's own spellings of the hybrid.
        ("Prunus yedoensis", "Yoshino Cherry", "Prunus × yedoensis"),
        ("Prunus \N{MULTIPLICATION SIGN} yedoensis", "Yoshino Cherry", "Prunus × yedoensis"),
        ("Prunus x incamp - Okame", "Cherry Flowering Okame", "Prunus × incam 'Okame'"),
        # A named species wins over a vague common name.
        ("Prunus speciosa", "Cherry spp.", "Prunus speciosa"),
        # Cherries only: no name at all is still the genus.
        ("Prunus", "Flowering cherry spp.", "Prunus"),
        (None, "Cherry", "Prunus"),
        (None, None, "Prunus"),
    ],
)
def test_species(scientific, common, expected):
    assert nps.species_for(scientific, common) == expected


@pytest.mark.parametrize(
    "attrs, standing",
    [
        ({"CONDITION": "fair"}, True),
        ({"CONDITION": None}, True),
        ({"CONDITION": "Dead"}, False),
        ({"CONDITION": "STUMP"}, False),
        ({"CONDITION": "poor", "REMOVED": "Not Ground"}, False),
        ({"CONDITION": "good", "REMOVED": " "}, True),
    ],
)
def test_dead_trees_and_stumps_are_dropped(attrs, standing):
    assert nps.is_standing(_feature(**attrs)) is standing


def test_crown_width_is_the_mean_of_the_measured_widths_in_metres():
    assert nps.crown_width_m(20.0, 30.0) == pytest.approx(7.62)
    assert nps.crown_width_m(20.0, 0) == pytest.approx(6.1, abs=0.01)
    assert nps.crown_width_m(None, None) is None


def test_row_mapping():
    table = nps.transform([_feature(DBH=17.6, CrownWid_1=20.0, CrownWid_2=20.0), _feature(DBH=0)])
    rows = table.to_pylist()
    assert rows[0]["city"] == "USWAS"
    assert rows[0]["latitude"] == 38.8840 and rows[0]["longitude"] == -77.0372
    assert rows[0]["diameter_at_breast_height"] == 17.6
    assert rows[0]["crown_width_m"] == pytest.approx(6.1, abs=0.01)
    assert rows[0]["plant_date"] is None
    # A zero diameter is an unmeasured one.
    assert rows[1]["diameter_at_breast_height"] is None
