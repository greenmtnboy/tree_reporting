"""`shared.species.hebrew`, the Hebrew name -> binomial table.

The mechanical half, as `test_korean_species.py` does it; the taxonomy is
reviewed by reading the module.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.ingest import SPECIES_SENTINELS, sanitize_species  # noqa: E402
from shared.species.hebrew import (  # noqa: E402
    HEBREW_GENERA,
    HEBREW_SPECIES,
    hebrew_name_key,
    species_from_hebrew_name,
)


@pytest.mark.parametrize("value", sorted(set(HEBREW_SPECIES.values())))
def test_every_value_is_a_name_the_ingest_keeps(value: str):
    assert sanitize_species(value) == value


def test_a_genus_is_one_word_and_palm_the_only_sentinel():
    assert all(" " not in genus for genus in HEBREW_GENERA.values())
    assert not set(HEBREW_SPECIES.values()) & SPECIES_SENTINELS
    assert set(HEBREW_GENERA.values()) & SPECIES_SENTINELS == {"Palm"}


@pytest.mark.parametrize("key", sorted(HEBREW_SPECIES) + sorted(HEBREW_GENERA))
def test_every_key_is_in_normalised_form(key: str):
    assert hebrew_name_key(key) == key


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("פיקוס השדרות", "Ficus microcarpa"),
        # Full and defective spelling, a hyphen, a parenthesis.
        ("מיש בונגה", "Celtis bungeana"),
        ("מייש בונגה", "Celtis bungeana"),
        ("סיגלון עלי-מימוסה", "Jacaranda mimosifolia"),
        ("קורימביה (איקליפטוס) טורל", "Corymbia torelliana"),
        # The first word is the genus.
        ("אלון גדול עוקצים", "Quercus"),
        ("קליסטמון קינגס פארק", "Callistemon"),
        # A palm is a palm, unless the next word names its genus.
        ("דקל טבעות", "Palm"),
        ("דקל סבל", "Sabal"),
        ("לא מזוהה", None),
        ("???", None),
        ("", None),
        (None, None),
    ],
)
def test_species_from_hebrew_name(raw, expected):
    assert species_from_hebrew_name(raw) == expected
