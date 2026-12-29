import math
import random

import numpy as np
import pytest

from tree_predictions import settle
from tree_predictions.point_predict import boundary_module

LAT, LON = 42.3, -71.1
M_LAT = 1 / settle.METRES_PER_DEGREE


def survivors(rows, radius=2.0):
    """*rows*: (metres east, metres north, score, tile)."""
    m_lon = M_LAT / math.cos(math.radians(LAT))
    return settle.seam_survivors([LAT + n * M_LAT for _, n, *_ in rows], [LON + e * m_lon for e, *_ in rows],
                                 [r[2] for r in rows], [r[3] for r in rows], radius).tolist()


def test_seam_duplicates_across_tiles_keep_the_higher_score():
    assert survivors([(0, 0, 0.4, 1), (0, 1, 0.6, 2)]) == [False, True]
    assert survivors([(0, 0, 0.5, 1), (0, 1, 0.5, 2)]) == [True, False]  # equal: the first


def test_two_detections_of_one_tile_are_left_alone():
    assert survivors([(0, 0, 0.4, 1), (0, 1, 0.6, 1)]) == [True, True]


def test_far_apart_detections_in_different_tiles_both_stay():
    assert survivors([(0, 0, 0.4, 1), (0, 11, 0.6, 2)]) == [True, True]


def test_a_dropped_row_costs_no_other_its_place():
    # The middle one loses to the best; the last is close only to the middle one.
    assert survivors([(0, 0, 0.9, 1), (1.5, 0, 0.8, 2), (3, 0, 0.7, 3)]) == [True, False, True]


def test_survivors_are_what_comparing_every_pair_gives():
    rng = random.Random(5)
    rows = [(rng.uniform(0, 40), rng.uniform(0, 40), round(rng.random(), 2), rng.randrange(4)) for _ in range(600)]
    kept = []
    for k in sorted(range(len(rows)), key=lambda k: -rows[k][2]):
        if not any(rows[k][3] != rows[o][3] and math.hypot(rows[k][0] - rows[o][0], rows[k][1] - rows[o][1]) <= 2
                   for o in kept):
            kept.append(k)
    result = survivors(rows)
    assert [k for k, keep in enumerate(result) if keep] == sorted(kept) and 0 < len(kept) < len(rows)


def test_no_rows_and_one_row():
    assert survivors([]) == [] and survivors([(0, 0, 0.5, 1)]) == [True]


@pytest.mark.parametrize("code", ["NLAMS", "USBOS"])
def test_inside_is_the_boundarys_own_test(code):
    boundary = boundary_module().city_boundary(code)
    rng = np.random.default_rng(1)
    lat_min, lat_max, lon_min, lon_max = boundary.box
    lat, lon = rng.uniform(lat_min - 0.01, lat_max + 0.01, 4000), rng.uniform(lon_min - 0.01, lon_max + 0.01, 4000)
    corners = np.array(boundary.rings[0][:300])  # on the line itself, where half-open matters
    lat, lon = np.concatenate([lat, corners[:, 1]]), np.concatenate([lon, corners[:, 0]])
    expected = [boundary.contains(a, b) for a, b in zip(lat.tolist(), lon.tolist())]
    assert settle.inside(boundary, lat, lon).tolist() == expected and any(expected) and not all(expected)


def test_ground_outside_every_polygon_is_asked_of_the_rectangles():
    boundary = boundary_module().Boundary([[(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]])
    asked = []
    ours = settle.on_ground([boundary], lambda lat, lon: asked.append((lat, lon)) or lon > 5, [0.5, 0.5, 0.5], [0.5, 3, 6])
    assert ours.tolist() == [True, False, True] and asked == [(0.5, 3.0), (0.5, 6.0)]
