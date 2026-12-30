"""Bengaluru's census mapping, on rows shaped like OpenCity's July 2026 release."""

import json
import sys
import zipfile
from pathlib import Path

import pytest

RAW = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAW), str(RAW / "inblr"), str(RAW / "tools")]

from bengaluru_tree_info import build_table  # noqa: E402
from shared.ingest import enforce_tree_schema, validate_coordinates  # noqa: E402
from stage_bengaluru_census import read_release  # noqa: E402

# (KGISTreeID, TreeName, lon, lat); the names are labels the census uses.
ROWS = [
    ("A1", "Pongamia Pinnata (L.) Pierre", 77.600, 12.970),
    ("A2", "  Tabebuia Rosea (Bertol)  Dc. ", 77.601, 12.970),
    ("A3", "Others", 77.602, 12.970),
    ("dup", "Mangifera Indica L.", 77.603, 12.970),
    ("dup", "Cocos Nucifera L.", 77.604, 12.970),
    ("twice", "Mangifera Indica L.", 77.605, 12.970),
    ("twice", "Mangifera Indica L.", 77.605, 12.970),
    (None, "Ficus Religiosa L.", 77.606, 12.970),
    ("KGISloadtesting7", "Ficus Religiosa L.", 77.607, 12.970),
    ("far", "Ficus Religiosa L.", 77.430, 12.810),
]


def release(folder: Path, rows=ROWS, **renamed) -> Path:
    features = [
        {
            "type": "Feature",
            "properties": {"OBJECTID": i, renamed.get("tree_name", "TreeName"): name, "KGISTreeID": key, "WardNumber": "8"},
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
        }
        for i, (key, name, lon, lat) in enumerate(rows, 1)
    ]
    path = folder / "census.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("census.geojson", json.dumps({"type": "FeatureCollection", "features": features}))
    return path


def test_the_release_becomes_the_tree_schema(tmp_path):
    table = validate_coordinates(build_table(read_release(release(tmp_path))), city="Bengaluru", city_code="INBLR")
    table = enforce_tree_schema(table, city="Bengaluru", data_source="BENGALURU_OPENDATA")
    species = dict(zip(table["tree_id"].to_pylist(), table["species"].to_pylist()))
    assert species == {
        "inblr-A1": "Pongamia pinnata",
        "inblr-A2": "Tabebuia rosea",
        "inblr-A3": "Unknown",
        # A repeated id tells no trees apart, so position does; one tree
        # recorded twice is one row.
        "inblr-77.6030000_12.9700000": "Mangifera indica",
        "inblr-77.6040000_12.9700000": "Cocos nucifera",
        "inblr-77.6050000_12.9700000": "Mangifera indica",
        "inblr-77.6060000_12.9700000": "Ficus religiosa",
    }


def test_a_release_of_another_shape_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="TreeName"):
        read_release(release(tmp_path, tree_name="Species"))
