"""`shared.tree_rows`, `shared.transverse_mercator`, and the ingests' own parsers."""

import sys
from datetime import date
from pathlib import Path

import pyarrow as pa
import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))
for code in ("brvix", "clnun", "coibe", "copei", "ilhod", "krdae", "krujb"):
    sys.path.insert(0, str(RAW_DIR / code))

import daegu_tree_info as daegu  # noqa: E402
import hod_hasharon_tree_info as hod  # noqa: E402
import ibague_tree_info as ibague  # noqa: E402
import uijeongbu_tree_info as uijeongbu  # noqa: E402
from pereira_species import PEREIRA_SPECIES, species_from_pereira_name  # noqa: E402
from shared.csdi import latin_name  # noqa: E402
from shared.ingest import SPECIES_SENTINELS, sanitize_species  # noqa: E402
from shared.species.spanish import spanish_name_key  # noqa: E402
from shared.transverse_mercator import HK1980_GRID, MAGNA_BOGOTA  # noqa: E402
from shared.tree_rows import number_or_position_ids, positive, tree_table  # noqa: E402
from vitoria_species import VITORIA_SPECIES, species_from_vitoria_name  # noqa: E402


def test_an_absent_column_is_a_typed_null():
    table = tree_table("ILHOD", [{"tree_id": "a"}])
    assert table["plant_date"].type == pa.date32()
    assert table["city"].to_pylist() == ["ILHOD"]
    with pytest.raises(ValueError, match="dbh"):
        tree_table("ILHOD", [{"dbh": 1}])


@pytest.mark.parametrize(
    "raw,expected", [("3,5", 3.5), (12, 12.0), (0, None), (-1, None), ("x", None), (None, None), (99, None)]
)
def test_positive(raw, expected):
    assert positive(raw, below=99) == expected


def test_a_repeated_or_missing_number_falls_back_to_the_position():
    ids = number_or_position_ids("x", ["1", "2", "2", None], [(1.0, 2.0)] * 4)
    assert ids[0] == "x-1"
    assert ids[1:] == ["x-2.0000000_1.0000000"] * 3


def test_the_grids_against_proj():
    """pyproj's EPSG:3116, and EPSG:2326 to within the datum shift's metre."""
    assert MAGNA_BOGOTA.to_wgs84(870060, 980000) == pytest.approx((4.4144137, -75.2481477), abs=1e-6)
    assert HK1980_GRID.to_wgs84(840408.5, 823823) == pytest.approx((22.3535216, 114.2170717), abs=2e-5)


def test_ibague_puts_the_point_back():
    assert ibague.metres("8686694239") == 868669.4239
    assert ibague.metres("870060") == 870060.0
    with pytest.raises(RuntimeError):
        ibague.metres("868669.4239")


def test_daegu_rejoins_a_split_record():
    header, records = daegu.read_records(
        "관리번호,수종,시작,끝,위치,위도,경도\r\n"
        "1,은행나무,a,b,c,35.8,128.6\r\n"
        "2,소나무,a,b,,,,\r\n"
        '",앞, 뒤,35.9,128.5",,,,\r\n'
    )
    assert header[0] == "관리번호"
    assert [r[0] for r in records] == ["1", "2"]
    assert [daegu.position(r) for r in records] == [(35.8, 128.6), (35.9, 128.5)]


def test_uijeongbu_nulls_the_stamped_planting_date():
    assert uijeongbu.parse_date("2009-04-01") is None
    assert uijeongbu.parse_date("2015-03-20") == date(2015, 3, 20)


def test_hod_hasharon_reads_written_out_stems():
    assert hod.stems_cm("10+8") == [10.0, 8.0]
    assert hod.stems_cm("25") == [25.0]
    assert hod.stems_cm(" ") == []


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Ficus microcarpa 榕樹(細葉榕)", "Ficus microcarpa"),
        ("Yulania x soulangeana (syn. Magnolia soulangeana)", "Yulania x soulangeana"),
        ("Eucalyptus citriodora / Corymbia citriodora", "Corymbia citriodora"),
        ("Unidentified 未能辨認", None),
        (None, None),
    ],
)
def test_hong_kong_latin_name(raw, expected):
    assert latin_name(raw) == expected


@pytest.mark.parametrize("table", [VITORIA_SPECIES, PEREIRA_SPECIES], ids=["vitoria", "pereira"])
def test_the_name_tables_hold_names_the_ingest_keeps(table):
    assert [v for v in table.values() if sanitize_species(v) != v] == []
    assert not set(table.values()) & SPECIES_SENTINELS
    assert [k for k in table if spanish_name_key(k) != k] == []


def test_names_that_do_not_settle_the_tree_stay_unknown():
    assert species_from_vitoria_name("Ipê rosa") is None
    assert species_from_vitoria_name("Morta") == "Dead"
    assert species_from_vitoria_name("Palmeira leque") == "Palm"
    assert species_from_pereira_name("Acacia amarilla") is None
    assert species_from_pereira_name("Muerto en pie") == "Dead"
    assert species_from_pereira_name("PALMA ALEJANDRA") == "Archontophoenix alexandrae"
