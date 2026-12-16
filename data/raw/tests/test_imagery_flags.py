"""The imagery partitions are opt-in by manifest: `satellite` and `predicted` in
raw/{code}/city.toml generate SATELLITE_DATA_SOURCES and PREDICTED_DATA_SOURCES.
Whether a flagged city's model has the other half is test_satellite_wiring.py;
predictions reach a city through the world tiles (test_world_tiles.py).
"""

import sys
from pathlib import Path

import pytest

RAW = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW / "tools"))
sys.path.insert(0, str(RAW))

import city_manifest  # noqa: E402
from shared.ingest import PREDICTED_DATA_SOURCES, SATELLITE_DATA_SOURCES  # noqa: E402


def test_the_registries_are_the_flags():
    cities = city_manifest.load_all()
    assert set(SATELLITE_DATA_SOURCES) == {c.code for c in cities if c.satellite}
    assert set(PREDICTED_DATA_SOURCES) == {c.code for c in cities if c.predicted}


def manifest(tmp_path: Path, code: str, extra: str) -> Path:
    """A copy of DC's manifest under *code* with *extra* top-level keys."""
    text = (RAW / "uswas" / "city.toml").read_text(encoding="utf-8")
    text = text.replace('code = "USWAS"', f'code = "{code}"')
    text = "\n".join(line for line in text.split("\n") if not line.startswith(("satellite =", "predicted")))
    i = text.index("\n\n[") + 1
    path = tmp_path / code.lower() / "city.toml"
    path.parent.mkdir(parents=True)
    path.write_text(text[:i] + extra + text[i:], encoding="utf-8")
    return path


def test_a_flag_is_a_boolean(tmp_path):
    with pytest.raises(ValueError, match="predicted is true or false"):
        city_manifest.load(manifest(tmp_path, "XXAAA", 'predicted = "yes"\n'))


@pytest.mark.parametrize("key", ['predicted_staged_with = "XXBBB"', "block_rows = [1564]", "bands = [39.0]"])
def test_the_keys_the_world_tiles_replaced_are_refused(tmp_path, key):
    with pytest.raises(ValueError, match="world tiles"):
        city_manifest.load(manifest(tmp_path, "XXAAA", f"predicted = true\n{key}\n"))
