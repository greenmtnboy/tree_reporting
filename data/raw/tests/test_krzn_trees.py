"""The KRZN tree WFS reader (shared/krzn_trees.py): names, points and GML.

Krefeld, Moers, Kleve, Viersen, Xanten, Emmerich, Kevelaer, Issum,
Schwalmtal and Bedburg-Hau read one service, each town's `BOTANISCHER_NAME`
free-typed in its own way; these are the shapes seen in the layers when they
were wired.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared.krzn_trees import full_layer_table, gml_feature, is_stand, parse_species, point  # noqa: E402


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Tilia x vulgaris", ("Tilia x vulgaris", None)),
        ("Tilia vulgaris Pallida", ("Tilia vulgaris", "Pallida")),
        ("Tilia vulgaris Pallida 'Typ Lappen'", ("Tilia vulgaris", "Pallida Typ Lappen")),
        ("Tilia  species", ("Tilia", None)),
        ("Tilia spec.", ("Tilia", None)),
        ("Malus sp.", ("Malus", None)),
        ("Chamaecyparies spec. lawsoniana", ("Chamaecyparies lawsoniana", None)),
        ('Acer platanoides "Globosum"', ("Acer platanoides", "Globosum")),
        ('Fraxinus angustifolia"Raywood"', ("Fraxinus angustifolia", "Raywood")),
        ('Fraxinus americana " Skyline"', ("Fraxinus americana", "Skyline")),
        ('Malus "Elstar', ("Malus", "Elstar")),
        ("Acer platanoides*Olmstedt*", ("Acer platanoides", "Olmstedt")),
        ("Gleditsia triacanthosSkyline", ("Gleditsia triacanthos", "Skyline")),
        ("Chamaecyparis lawsoniana,Stewartii", ("Chamaecyparis lawsoniana", "Stewartii")),
        ("Tilia europaea (=T.vulgaris)", ("Tilia europaea", None)),
        ("Tilia (Dach)", ("Tilia", None)),
        ("Salix Kopf", ("Salix", None)),
        ("fagus kopf", ("Fagus", None)),
        ("Platanus hispanica geschnitten", ("Platanus hispanica", None)),
        ("Ulmus hybride Lobel", ("Ulmus", "Lobel")),
        ("Ulmus x hollandica Hybriden", ("Ulmus x hollandica", None)),
        ("Malus van Eseltine", ("Malus", "van Eseltine")),
        ("Malus eseltine", ("Malus", "eseltine")),
        ('Apfel "Rote Sternrenette"', ("Malus domestica", "Rote Sternrenette")),
        ("Pyrus com. ", ("Pyrus communis", None)),
        ('Prunus av" Schneiders Späte Knorpelkirsche"', ("Prunus avium", "Schneiders Späte Knorpelkirsche")),
        ('Acer platanoides "Faassen\ufffds Black"', ("Acer platanoides", "Faassens Black")),
        ("neuer Baum", (None, None)),
        ("AA Laubbaum unbekannt", (None, None)),
        ("Obst", (None, None)),
        ("Betulspec.", ("Betula", None)),
        ("Prunus avium aggregat", ("Prunus avium", None)),
        ("Tilia euchlora selektion", ("Tilia euchlora", None)),
        ('Acer platanoides "Faassen\xb4s Black"', ("Acer platanoides", "Faassen's Black")),
        ("Morus alba Fruitless", ("Morus alba", "Fruitless")),
        ("Robinia Casque Rouge", ("Robinia", "Casque Rouge")),
        (None, (None, None)),
    ],
)
def test_parse_species(raw, expected):
    assert parse_species(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["geschlossener Bestand", "verschiedene", "*gemischte Baumgruppe", "nicht mehr vorhanden", "Frei", "Sträucher"],
)
def test_stands_and_empty_sites_are_not_trees(raw):
    assert is_stand(raw)


def test_a_species_is_not_a_stand():
    assert not is_stand("Quercus robur")


def test_point_takes_a_multipoint_only_when_its_members_coincide():
    same = {"geometry": {"type": "MultiPoint", "coordinates": [[6.1, 51.7], [6.1, 51.7]]}}
    apart = {"geometry": {"type": "MultiPoint", "coordinates": [[6.1, 51.7], [6.2, 51.7]]}}
    assert point(same) == (6.1, 51.7)
    assert point(apart) is None
    assert point({"geometry": {"type": "Point", "coordinates": [6.1, 51.7]}}) == (6.1, 51.7)
    assert point({"geometry": None}) is None


GML = """<gis:svie_baum xmlns:gis="http://gis-integration.gis.krzn.de/gis"
    xmlns:gml="http://www.opengis.net/gml/3.2" gml:id="ID_SVIE_BAUM59">
  <gis:BOTANISCHER_NAME>Aesculus hippocastanum</gis:BOTANISCHER_NAME>
  <gis:STAMMDURCHMESSER>50.0</gis:STAMMDURCHMESSER>
  <gis:GEOMETRY>
    <gml:Point gml:id="g" srsName="urn:ogc:def:crs:EPSG::25832">
      <gml:pos>{pos}</gml:pos>
    </gml:Point>
  </gis:GEOMETRY>
</gis:svie_baum>"""


def test_gml_feature_converts_utm_32n_to_lon_lat():
    feature = gml_feature(ET.fromstring(GML.format(pos="318368.088 5679415.235")))
    assert feature["properties"] == {"BOTANISCHER_NAME": "Aesculus hippocastanum", "STAMMDURCHMESSER": "50.0"}
    lon, lat = point(feature)
    # Viersen's town centre is near 6.39 E, 51.26 N.
    assert 6.3 < lon < 6.5 and 51.2 < lat < 51.3


def test_gml_feature_outside_the_window_has_no_point():
    feature = gml_feature(ET.fromstring(GML.format(pos="3317423.234 5682923.782")))
    assert point(feature) is None


def _feature(lon, **props):
    return {"geometry": {"type": "Point", "coordinates": [lon, 51.8]}, "properties": props}


def test_full_layer_table_drops_felled_trees_and_reads_the_measurements():
    features = [
        # The server omits a null field, so no one feature carries every field.
        _feature(6.20, BOTANISCHER_NAME='Tilia cordata "Greenspire"', GEFAELLT=0, STAMMDURCHMESSER=30.0,
                 BAUMHOEHE=12.0, KRONENDURCHMESSER=0.0, PFLANZJAHR=1990),
        _feature(6.21, BOTANISCHER_NAME="Quercus robur", GEFAELLT=1, STAMMDURCHMESSER=40.0),
        _feature(6.22, BOTANISCHER_NAME="Acer campestre", GEFAELLT=0),
        {"geometry": None, "properties": {"BOTANISCHER_NAME": "Acer", "GEFAELLT": 0}},
    ]
    table = full_layer_table(features, city_code="DEEMM", id_prefix="emmerich", label="test")
    rows = table.to_pylist()
    assert [r["species"] for r in rows] == ["Tilia cordata", "Acer campestre"]
    first = rows[0]
    assert first["cultivar"] == "Greenspire"
    assert first["height_m"] == 12.0 and first["crown_width_m"] is None
    assert round(first["diameter_at_breast_height"], 2) == round(30 / 2.54, 2)
    assert first["plant_date"].year == 1990
    assert rows[1]["height_m"] is None and rows[1]["plant_date"] is None


def test_full_layer_table_refuses_a_layer_without_the_felled_flag():
    with pytest.raises(RuntimeError, match="GEFAELLT"):
        full_layer_table(
            [_feature(6.2, BOTANISCHER_NAME="Tilia", STAMMDURCHMESSER=1, BAUMHOEHE=1,
                      KRONENDURCHMESSER=1, PFLANZJAHR=1)],
            city_code="DEEMM", id_prefix="emmerich", label="test",
        )


def _full_schema_towns() -> list[str]:
    """The cities whose ingest reads the KRZN full schema, which records heights."""
    return sorted(
        path.parent.name.upper()
        for path in Path(__file__).resolve().parent.parent.glob("*/*_tree_info.py")
        if "full_layer_table" in path.read_text(encoding="utf-8")
    )


@pytest.mark.parametrize("code", _full_schema_towns())
def test_a_full_schema_town_publishes_its_heights(code):
    """`tree_partition` binds `raw_height_m` to a null literal, so a partition
    publishes its inventory's heights only if it re-binds the column.  Xanten
    and the five towns after it emitted `height_m` and published none."""
    from tests.test_data_sources import raw_partitions

    municipal = [ds for ds in raw_partitions(code) if ds.name.endswith("_raw_tree_info")]
    assert municipal, code
    for ds in municipal:
        bound = [col for col in ds.columns if col.concept.address == "local.raw_height_m"]
        assert [str(col.alias) for col in bound] == ["height_m"], (
            f"{ds.name} does not read its height_m column: add `height_m: ?raw_height_m,`"
        )
