"""Breda's tree number is the key; a repeat keeps its first row."""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "nlbrd" / "breda_tree_info.py"


def load():
    spec = importlib.util.spec_from_file_location("breda_tree_info", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def feature(number):
    return {"attributes": {"HB_ADM_boomnummer": number}}


def test_a_repeated_tree_number_keeps_its_first_row():
    breda = load()
    kept = [breda.keep(feature(n)) for n in ("B00000001", "B00122509", " B00122509 ", "", None)]
    assert kept == [True, True, False, False, False]
    assert breda.dropped["repeated HB_ADM_boomnummer"] == 1
    assert breda.dropped["no HB_ADM_boomnummer"] == 2
