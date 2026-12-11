"""BlockItems answers a block's item searches from one search: each answer must
be the set the per-tile STAC search would have returned."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from shapely.geometry import Point, box, mapping, shape

from tree_predictions import point_predict
from tree_predictions.point_predict import BlockItems


class Item:
    def __init__(self, item_id: str, footprint, year: int = 2023):
        self.id = item_id
        self.geometry = mapping(footprint)
        self.datetime = datetime(year, 6, 1)


# Two flight lines meeting at lon -76.60 (one overlapping it a little), a
# tilted quarter quad clipping the south-east corner, and one far away.
ITEMS = [
    Item("md_m_3907601_ne", box(-76.64, 39.27, -76.60, 39.31)),
    Item("md_m_3907602_nw", box(-76.6005, 39.27, -76.56, 39.31)),
    Item("md_m_corner", shape({"type": "Polygon", "coordinates": [[
        (-76.581, 39.270), (-76.570, 39.2795), (-76.560, 39.270), (-76.581, 39.270)]]})),
    Item("md_m_far", box(-77.50, 38.00, -77.40, 38.10)),
]
SEARCHED = {"west": -76.65, "east": -76.55, "south": 39.26, "north": 39.32}


def server_box(bounds):
    """What the STAC API's bbox search returns: footprints meeting the box."""
    area = box(bounds["west"], bounds["south"], bounds["east"], bounds["north"])
    return sorted((i for i in ITEMS if shape(i.geometry).intersects(area)), key=lambda i: i.id)


def server_point(lat, lon):
    return [i for i in ITEMS if shape(i.geometry).intersects(Point(lon, lat))]


@pytest.fixture
def searches(monkeypatch):
    calls = []

    def year_items(bounds, year, stac_url):
        calls.append(("box", bounds))
        return server_box(bounds)

    def search_items(lat, lon, year, stac_url):
        calls.append(("point", (lat, lon)))
        return server_point(lat, lon)

    monkeypatch.setattr(point_predict, "year_items", year_items)
    monkeypatch.setattr(point_predict, "search_items", search_items)
    return calls


def tile(west, south, size=0.002):
    return {"west": west, "east": west + size, "south": south, "north": south + size}


@pytest.mark.parametrize("bounds", [
    tile(-76.62, 39.29),                  # inside one flight line
    tile(-76.601, 39.29),                 # across the seam: both lines
    tile(-76.5995, 39.29),                # only the overlapping line
    tile(-76.5715, 39.2780),              # clips the corner quad's tip
    tile(-76.5715, 39.2800),              # just past the tip: not the corner quad
    tile(-76.6402, 39.30),                # touches the west line's edge from outside
])
def test_a_box_gets_exactly_what_its_own_search_returns(searches, bounds):
    lookup = BlockItems(SEARCHED, 2023, "stac")
    assert [i.id for i in lookup.meeting(bounds)] == [i.id for i in server_box(bounds)]
    assert lookup.fallbacks == 0


@pytest.mark.parametrize("lat, lon", [(39.29, -76.62), (39.29, -76.6002), (39.29, -76.60), (39.271, -76.57)])
def test_a_point_gets_exactly_what_its_own_search_returns(searches, lat, lon):
    lookup = BlockItems(SEARCHED, 2023, "stac")
    assert {i.id for i in lookup.at_point(lat, lon)} == {i.id for i in server_point(lat, lon)}


def test_one_search_answers_the_whole_block_from_every_thread(searches):
    lookup = BlockItems(SEARCHED, 2023, "stac")
    boxes = [tile(-76.64 + k * 0.003, 39.27 + k * 0.001) for k in range(30)]
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lookup.meeting, boxes))
    assert [[i.id for i in a] for a in answers] == [[i.id for i in server_box(b)] for b in boxes]
    assert lookup.searches == 1 and searches == [("box", SEARCHED)]


def test_a_box_past_the_searched_area_is_searched_for_itself(searches):
    lookup = BlockItems(SEARCHED, 2023, "stac")
    outside = tile(-76.551, 39.29)  # reaches past SEARCHED's east edge
    assert [i.id for i in lookup.meeting(outside)] == [i.id for i in server_box(outside)]
    assert lookup.fallbacks == 1 and searches == [("box", outside)]


def test_a_point_no_item_covers_ends_like_the_point_search(searches):
    lookup = BlockItems(SEARCHED, 2023, "stac")
    with pytest.raises(SystemExit, match="no NAIP item covers"):
        lookup.at_point(39.315, -76.555)


def test_a_block_of_cached_tiles_searches_nothing(searches):
    BlockItems(SEARCHED, 2023, "stac")
    assert searches == []


def test_the_search_box_covers_the_ring_of_a_block_from_any_pending_tile():
    tile_m = 153.6
    # Only the south-east tile of a 3x3 block is pending: the ring reaches
    # four tiles west and north of it.
    lat, lon = 39.29, -76.61
    bounds = point_predict.block_search_bounds({(2, 2): (lat, lon)}, tile_m, 3)
    reach_lat = 4 * tile_m / 111_320
    assert bounds["north"] - lat > reach_lat and lat - bounds["south"] > reach_lat
    assert lon - bounds["west"] > 4 * tile_m / (111_320 * 0.78)
