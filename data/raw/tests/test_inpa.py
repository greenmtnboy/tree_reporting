"""Luxembourg's protected-buildings register (shared/inpa.py): how a
register key becomes a landmark name, offline."""

from collections import Counter

import pytest

from shared import inpa

# A 20 m square footprint around (6.0, 49.5).
SQUARE = [[[[5.99986, 49.49991], [6.00014, 49.49991], [6.00014, 49.50009], [5.99986, 49.50009], [5.99986, 49.49991]]]]


@pytest.mark.parametrize(
    ("key", "kind"),
    [
        ("BETN-BETN_EGLI_MN_2026", "Église"),
        ("MANT-BERB_MN-CHAT-Kernburg_2018", "Château"),
        ("LAR_MEY_château_MN", "Château"),
        ("MAN_MAN_église/maison communale_MN", "Église"),
        ("RAMB-ESCT_MN_SITE-A_2020", "Site archéologique"),
        # The second segment is the locality: Mondorf's Pont, not a bridge.
        ("MOND-PONT-2_FERM_MN_2024", "Ferme"),
        ("LUX_LUX_notd_9_MN", None),
        ("SANE-BELV-15-6-6A_IMM_MN_2026", None),
    ],
)
def test_the_building_type_is_read_after_the_commune_and_locality(key, kind):
    assert inpa.building_type(key) == kind


def address(lon, lat, number, street="Rue de l'Église", locality="Betzdorf"):
    return {"lon": lon, "lat": lat, "number": number, "street": street, "locality": locality}


def test_an_address_inside_the_footprint_names_it():
    index = inpa.AddressIndex([address(6.0, 49.5, "12"), address(6.0, 49.5005, "40")])
    assert inpa.footprint_address(SQUARE, index) == ("12 Rue de l'Église, Betzdorf", "Betzdorf")


def test_of_several_houses_inside_the_lowest_number_names_it():
    index = inpa.AddressIndex([address(6.00005, 49.5, "14"), address(5.99995, 49.5, "2A"), address(6.0, 49.50005, "10")])
    assert inpa.footprint_address(SQUARE, index)[0] == "2A Rue de l'Église, Betzdorf"


def test_an_address_just_outside_names_it_and_a_far_one_gives_only_the_locality():
    near = inpa.AddressIndex([address(6.0, 49.50020, "3")])  # ~12 m north of the edge
    assert inpa.footprint_address(SQUARE, near) == ("3 Rue de l'Église, Betzdorf", "Betzdorf")
    far = inpa.AddressIndex([address(6.0, 49.5020, "3", locality="Berg")])  # ~200 m
    assert inpa.footprint_address(SQUARE, far) == (None, "Berg")


def test_polygons_with_one_key_are_one_landmark(monkeypatch):
    class Inside:
        def contains(self, lat, lon):
            return True

    def features(collection, box, timeout=120):
        if collection == inpa.ADDRESSES:
            return [{"geometry": {"coordinates": [6.0, 49.5]},
                     "properties": {"rue": "Rue de l'Église", "numero": "1", "localite": "Betzdorf"}}]
        if collection == "709/0":
            return [{"properties": {"name": "BETZ-BETZ_EGLI_MN_2026"},
                     "geometry": {"type": "Polygon", "coordinates": SQUARE[0]}}] * 2
        return []

    monkeypatch.setattr(inpa, "city_boundary", lambda code: Inside())
    monkeypatch.setattr(inpa, "features", features)
    monkeypatch.setitem(inpa.CITY_BOUNDS, "LUBZF", (49.4, 49.6, 5.9, 6.1))
    rows = inpa.protected_buildings("LUBZF", "betzdorf", Counter())
    assert [(r["name"], r["category"]) for r in rows] == [("Église, 1 Rue de l'Église, Betzdorf", "Monument national")]
    assert rows[0]["geometry_raw"].startswith("MULTIPOLYGON")
    assert rows[0]["landmark_id"] == "betzdorf-inpa-betz-betz-egli-mn-2026"
