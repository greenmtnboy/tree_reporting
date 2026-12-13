"""`tools/fetch_boundary.py`: an OSM relation's ways become one MultiPolygon,
whatever order and direction they come in, and `--within` drops far parts."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "fetch_boundary.py"
_spec = importlib.util.spec_from_file_location("fetch_boundary", TOOL)
fetch_boundary = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch_boundary)


def square(x0, y0, x1, y1):
    """Four ways around a box, as OSM splits a boundary: unordered, two reversed."""
    return [
        [(x0, y0), (x1, y0)],
        [(x1, y1), (x0, y1)],
        [(x1, y1), (x1, y0)],
        [(x0, y0), (x0, y1)],
    ]


def test_unordered_reversed_ways_close_into_one_ring():
    (ring,) = fetch_boundary.assemble_rings(square(0, 0, 1, 1))
    assert ring[0] == ring[-1]
    assert set(ring) == {(0, 0), (1, 0), (1, 1), (0, 1)}
    assert len(ring) == 5


def test_a_hole_goes_to_the_outer_ring_around_it():
    outer = square(0, 0, 10, 10) + square(20, 20, 30, 30)
    inner = square(2, 2, 3, 3)
    geometry = fetch_boundary.osm_geometry(outer, inner)
    assert geometry["type"] == "MultiPolygon"
    holes = {len(poly) for poly in geometry["coordinates"]}
    assert holes == {1, 2}
    with_hole = next(poly for poly in geometry["coordinates"] if len(poly) == 2)
    assert min(x for x, _ in with_hole[0]) == 0


def test_within_drops_a_far_exclave():
    # Hamburg's Neuwerk: a part of the relation far outside the city's box.
    outer = square(10.0, 53.5, 10.1, 53.6) + square(8.4, 53.9, 8.5, 54.0)
    geometry = fetch_boundary.osm_geometry(outer, [], within=(53.39, 53.74, 9.7, 10.33))
    assert len(geometry["coordinates"]) == 1
    assert geometry["coordinates"][0][0][0][0] >= 10.0


def test_within_drops_a_tiger_polygons_far_part():
    # San Francisco's place holds the Farallon Islands.
    mainland = [[[-122.5, 37.71], [-122.3, 37.71], [-122.3, 37.9], [-122.5, 37.71]]]
    farallones = [[[-123.1, 37.7], [-123.0, 37.7], [-123.0, 37.8], [-123.1, 37.7]]]
    both = {"type": "MultiPolygon", "coordinates": [farallones, mainland]}
    box = (37.7, 37.95, -122.65, -122.25)
    assert fetch_boundary.geometry_within(both, box)["coordinates"] == [mainland]
    assert fetch_boundary.geometry_within({"type": "Polygon", "coordinates": mainland}, box)["coordinates"] == [mainland]
    with pytest.raises(SystemExit, match="no part"):
        fetch_boundary.geometry_within({"type": "Polygon", "coordinates": farallones}, box)


def test_minus_cuts_a_city_out_of_its_county():
    pytest.importorskip("shapely")
    from shared.boundary import Boundary, rings_of

    def box(x0, y0, x1, y1):
        return {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}

    cut = fetch_boundary.geometry_minus(box(0, 0, 10, 10), [box(2, 2, 4, 4), box(8, 0, 12, 10)])
    county = Boundary(rings_of(cut))
    assert county.contains(1, 1)
    assert not county.contains(3, 3) and not county.contains(5, 9)
    with pytest.raises(SystemExit, match="nothing"):
        fetch_boundary.geometry_minus(box(2, 2, 4, 4), [box(0, 0, 10, 10)])


def test_a_gap_in_the_relation_is_refused():
    broken = square(0, 0, 1, 1)[:3]
    with pytest.raises(SystemExit, match="broken"):
        fetch_boundary.assemble_rings(broken)


def test_an_orphan_hole_is_refused():
    with pytest.raises(SystemExit, match="no outer ring"):
        fetch_boundary.osm_geometry(square(0, 0, 1, 1), square(5, 5, 6, 6))
