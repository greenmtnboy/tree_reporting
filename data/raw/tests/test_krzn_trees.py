"""The KRZN tree WFS reader (shared/krzn_trees.py): names, points and GML.

Krefeld, Moers, Kleve, Viersen and Xanten read one service, each town's
`BOTANISCHER_NAME` free-typed in its own way; these are the shapes seen in
the five layers when they were wired.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared.krzn_trees import gml_feature, is_stand, parse_species, point  # noqa: E402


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
        (None, (None, None)),
    ],
)
def test_parse_species(raw, expected):
    assert parse_species(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["geschlossener Bestand", "verschiedene", "*gemischte Baumgruppe", "nicht mehr vorhanden", "Frei"],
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
