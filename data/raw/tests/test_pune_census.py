"""Pune's census mapping, on rows shaped like OpenCity's CSV parts."""

import math
import sys
from pathlib import Path

import pytest

RAW = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAW), str(RAW / "inpnq"), str(RAW / "tools")]

from pune_tree_info import build_table, species_of  # noqa: E402
from shared.ingest import enforce_tree_schema, validate_coordinates  # noqa: E402
from stage_pune_census import read_release  # noqa: E402

HEADER = "FID,id,geom,girth_cm,height_m,canopy_dia_m,condition,society_name,botanical_name,common_name\n"
PARTS = [
    "f1,11,POINT (73.85 18.52),100,13,4,Healthy,\"Two\nlines\",Leucaena leucocephala (Lamk.)De.wit.,Subabul\n"
    "f2,12,POINT (73.8501 18.52),31,5,0,Dead,,,Dead\n"
    # The release holds one line that is only a feature id.
    ",trees_display.fid-1,,,,,,,,\n",
    "f3,13,POINT (73.8502 18.52),27,5,3,Average,,Phoenix roebelenii O'Brien,Pygmy Date Palm\n"
    "f4,14,POINT (73.8503 18.52),27,5,3,Average,,N/A,Unidentified\n"
    "f5,15,POINT (73.701 18.651),27,5,3,Healthy,,Mangifera indica Linn.,Mango\n",
]


def release(folder: Path, parts=PARTS) -> Path:
    for i, rows in enumerate(parts):
        (folder / f"{i}.csv").write_text(HEADER + rows, encoding="utf-8")
    return folder


def test_the_parts_become_the_tree_schema(tmp_path):
    table = validate_coordinates(build_table(read_release(release(tmp_path))), city="Pune", city_code="INPNQ")
    table = enforce_tree_schema(table, city="Pune", data_source="PUNE_OPENDATA")
    rows = {r["tree_id"]: r for r in table.to_pylist()}
    assert {k: r["species"] for k, r in rows.items()} == {
        "inpnq-11": "Leucaena leucocephala",
        "inpnq-12": "Dead",
        "inpnq-13": "Phoenix roebelenii",
        "inpnq-14": "Unknown",
    }
    assert all(r["cultivar"] is None for r in rows.values())
    first = rows["inpnq-11"]
    assert first["diameter_at_breast_height"] == pytest.approx(100 / math.pi / 2.54)
    assert (first["height_m"], first["crown_width_m"]) == (13, 4)
    assert rows["inpnq-12"]["crown_width_m"] is None


@pytest.mark.parametrize(
    "botanical, species",
    [
        ("Polyalthia longifolia var.pendula", "Polyalthia longifolia"),
        ("Areca Concinna Thw.", "Areca concinna"),
        ("Broussonetia papyrifera (Linn.) L'Herrit ex Vent", "Broussonetia papyrifera"),
    ],
)
def test_the_authority_is_cut_off(botanical, species):
    assert species_of(botanical, None) == species


def test_a_part_downloaded_twice_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="repeated id"):
        read_release(release(tmp_path, [PARTS[0], PARTS[0]]))
