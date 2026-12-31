"""Wikipedia's individual trees: what the page and Wikidata are read as, which
inventory tree each one names, and what a tile does with that.

Offline: the page and the items are cut from the live ones of 2026-12-31.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAW_DIR), str(RAW_DIR.parent / "register_staging")]

import portals  # noqa: E402
from shared import tile_build  # noqa: E402
from shared.individual_trees import Listed, features, parse_list  # noqa: E402
from shared.notable import link_worldwide  # noqa: E402
from shared.registers import envelope  # noqa: E402
from shared.world_tiles import MARGIN, tile_bounds, tile_name, tile_of  # noqa: E402

PAGE = """
== Europe ==
=== Living ===
{| class="sortable wikitable"
|-
!Image
!Name
!Species
!Location
!Age (years)
!Notes
|-
|[[File:Gilwell.jpg|150px]]
|[[Gilwell Oak]]
|Pedunculate oak (''Quercus robur'')
|[[Gilwell Park]]
|450
|A note with a [[Link]].
|-
|
|[[Queens park#Giant|Giant]]
|[[Tulip-tree]] (''Liriodendron tulipifera'')
|Queens
|
|A section of an article.
|-
|
|A tree with no article
|[[Acacia]]
|
|
|
|-
|
|[[Lost Tree]]
|[[Acacia]]
|Sahara
|
|
|}
=== Historical ===
{|
|-
|
|[[Anne Frank Tree]]
|[[Horse-chestnut]] (''Aesculus hippocastanum'')
|Amsterdam
|
|
|}
"""


def test_the_page_gives_the_living_trees_that_have_an_article():
    assert parse_list(PAGE) == [Listed("Gilwell Oak", "Quercus robur"), Listed("Lost Tree", "Acacia")]


@pytest.mark.parametrize("cell, species", [
    ("[[European pear]] (''Pyrus communis'')", "Pyrus communis"),
    ("Banyan (''[[Ficus benghalensis]]'')", "Ficus benghalensis"),
    ("Sessile oak ''(Quercus petraea)''", "Quercus petraea"),
    ("[[English elm]] (''Ulmus minor'' 'Atinia')", "Ulmus minor"),
    ("[[Platanus × hispanica|London plane]]", "Platanus x hispanica"),
    ("[[Acacia]]", "Acacia"),
    ("unknown", None),
])
def test_the_species_is_the_italic_name_before_a_common_names_link(cell, species):
    page = f"===Living===\n|-\n|\n|[[Tree]]\n|{cell}\n|Place\n"
    assert parse_list(page) == [Listed("Tree", species)]


def claim(value, rank="normal"):
    return {"rank": rank, "mainsnak": {"datavalue": {"value": value}}}


def item(qid="Q1", label="Gilwell Oak", description="oak tree at Gilwell Park", kinds=("Q811534",), point=(51.65, 0.001), **claims):
    places = [claim({"latitude": point[0], "longitude": point[1], "precision": 1 / 3600})] if point else []
    return {
        "id": qid, "modified": "2026-12-16T14:51:20Z",
        "labels": {"en": {"value": label}} if label else {},
        "descriptions": {"en": {"value": description}} if description else {},
        "claims": {"P31": [claim({"id": k}) for k in kinds], "P625": places, **claims},
    }


def read(entity, species="Quercus robur"):
    return features([(Listed("x", species), "https://en.wikipedia.org/wiki/X", entity)])


def test_an_item_is_read_as_a_placed_tree():
    (tree,) = read(item())
    assert tree["geometry"]["coordinates"] == [0.001, 51.65]
    assert tree["properties"] == {
        "name": "Gilwell Oak", "description": "Oak tree at Gilwell Park", "species": "Quercus robur",
        "article": "https://en.wikipedia.org/wiki/X", "precision_m": 30.9, "modified": "2026-12-16T14:51:20Z",
    }


@pytest.mark.parametrize("entity", [
    item(kinds=("Q515",)),  # a town
    item(point=None),
    item(P576=[claim({"time": "+2023-01-01T00:00:00Z"})]),  # gone
    item(label=None, description=None),
])
def test_what_is_no_standing_tree_is_left_out(entity):
    assert read(entity) == []


def test_a_label_that_is_only_the_species_is_no_name():
    (tree,) = read(item(label="Magnolia grandiflora"), species="Magnolia grandiflora")
    assert tree["properties"]["name"] is None and tree["properties"]["description"]


def test_an_item_two_rows_link_is_one_tree():
    row = (Listed("x", "Quercus"), "u", item())
    assert len(features([row, row])) == 1


def test_titles_follow_redirects_but_not_into_a_section(monkeypatch):
    def wiki(url, **params):
        assert params["titles"] == "old oak|Rosebush|Nothing"
        return {"query": {
            "normalized": [{"from": "old oak", "to": "Old oak"}],
            "redirects": [{"from": "Old oak", "to": "Gilwell Oak"}, {"from": "Rosebush", "to": "Tombstone", "tofragment": "Rose"}],
            "pages": [{"title": "Gilwell Oak", "pageprops": {"wikibase_item": "Q1"}},
                      {"title": "Tombstone", "pageprops": {"wikibase_item": "Q2"}}, {"title": "Nothing", "missing": True}],
        }}

    monkeypatch.setattr(portals, "_wiki", wiki)
    assert portals._articles(["old oak", "Rosebush", "Nothing"]) == {"old oak": ("Gilwell Oak", "Q1")}


def test_the_wait_is_the_one_the_server_names(monkeypatch):
    class Answer:
        def __init__(self, status, **headers):
            self.status_code, self.headers = status, headers

        def raise_for_status(self):
            assert self.status_code == 200

        def json(self):
            return {"query": {}}

    answers, waits = [Answer(429, **{"Retry-After": "7"}), Answer(200)], []
    monkeypatch.setattr(portals.requests, "get", lambda *a, **k: answers.pop(0))
    monkeypatch.setattr(portals.time, "sleep", waits.append)
    assert portals._wiki("https://wiki") == {"query": {}} and waits == [8]
    monkeypatch.setattr(portals.requests, "get", lambda *a, **k: Answer(429))
    with pytest.raises(portals.UpstreamUnavailable):
        portals._wiki("https://wiki")


# --- Which tree it is ---------------------------------------------------------

LAT, LON = 40.0, -74.0
METRE = 1 / 111_320.0


def listed(precision_m=3.0, **extra):
    return {"latitude": LAT, "longitude": LON, "species": "Quercus alba", "precision_m": precision_m, **extra}


def trees(*metres_north, species="Quercus alba"):
    return [{"tree_id": f"t{m}", "species": species, "latitude": LAT + m * METRE, "longitude": LON} for m in metres_north]


@pytest.mark.parametrize("precision, inventory, link", [
    (3, trees(9), ["t9"]),
    (3, trees(6, 19), ["t6"]),
    (3, trees(15, 22), []),  # El Palo Alto: neither stands out
    (31, trees(2, 7), []),  # Geneva's chestnut: an avenue inside the point's own error
    (3, trees(31), []),
    (3, trees(1, species="Ulmus minor") + trees(9), ["t9"]),
    (3, trees(1, species="Unknown"), []),
    (11, trees(10) + trees(14, species="Quercus rubra"), ["t10"]),  # Hangman's Elm, among American elms
    (3, trees(9, species="Quercus"), ["t9"]),
    (1000, trees(1), []),
])
def test_a_listed_tree_is_linked_only_to_a_tree_that_stands_out(precision, inventory, link):
    assert list(link_worldwide([listed(precision)], inventory)) == link


def test_two_listed_trees_never_share_one():
    far = listed(name="far", latitude=LAT - 5 * METRE)
    near = listed(name="near")
    assert link_worldwide([far, near], trees(1))["t1"]["name"] == "near"


# --- What a tile does with it -------------------------------------------------

X, Y = tile_of(39.0915413, -77.1354471)
SOUTH, NORTH, WEST, EAST = tile_bounds(X, Y)
MID_LAT, MID_LON = (SOUTH + NORTH) / 2, (WEST + EAST) / 2


def notable(lat, lon, name="The Oak", description="An oak"):
    return {"latitude": lat, "longitude": lon, "species": "Quercus alba", "precision_m": 3.0,
            "name": name, "description": description, "article": f"https://en.wikipedia.org/wiki/{name}"}


def settle(tmp_path, rows, notables, x=X, y=Y):
    duckdb = pytest.importorskip("duckdb")
    records = [{
        "species": "Quercus alba", "city": "USMGC", "cluster_id": r["tree_id"], "merged_sources": "OSM_USMGC",
        "reported_missing": False, "data_source": "OSM_USMGC", **r,
        "latitude": Decimal(f"{r['latitude']:.7f}"), "longitude": Decimal(f"{r['longitude']:.7f}"),
    } for r in rows]
    path = tmp_path / "source.parquet"
    pq.write_table(pa.Table.from_pylist(records, schema=tile_build.TILE_SCHEMA), path)
    table, counts = tile_build.settle(
        duckdb.connect(), x, y, [str(path)], tile_build.prediction_table([]), [], notables)
    return {r["tree_id"]: r for r in table.to_pylist()}, counts


def words(row):
    return row["tree_name"], row["significance"], row["significance_source"]


def test_a_listed_tree_lends_its_name_and_adds_no_tree(tmp_path):
    rows, counts = settle(
        tmp_path,
        [{"tree_id": "oak", "latitude": MID_LAT, "longitude": MID_LON},
         {"tree_id": "other", "latitude": MID_LAT + 0.01, "longitude": MID_LON}],
        [notable(MID_LAT + 5 * METRE, MID_LON), notable(MID_LAT - 0.02, MID_LON, "Nowhere")],
    )
    assert set(rows) == {"oak", "other"} and counts["listed"] == 1
    assert words(rows["oak"]) == ("The Oak", "An oak", "https://en.wikipedia.org/wiki/The Oak")
    assert words(rows["other"]) == (None, None, None)


def test_what_a_city_already_says_of_a_tree_is_kept(tmp_path):
    said = {"tree_id": "oak", "latitude": MID_LAT, "longitude": MID_LON,
            "significance": "Planted 1700", "significance_source": "https://city"}
    rows, _ = settle(tmp_path, [said], [notable(MID_LAT, MID_LON)])
    assert words(rows["oak"]) == ("The Oak", "Planted 1700", "https://city")


def test_tiles_agree_on_a_tree_at_their_edge(tmp_path):
    # The point falls in this tile and its tree in the one to the north.
    tree = {"tree_id": "oak", "latitude": NORTH + 4 * METRE, "longitude": MID_LON}
    point = notable(NORTH - 4 * METRE, MID_LON)
    assert settle(tmp_path, [tree], [point])[1]["listed"] == 0
    rows, _ = settle(tmp_path, [tree], [point], X, Y - 1)
    assert rows["oak"]["tree_name"] == "The Oak"


def test_a_tile_reads_the_register_in_its_margin_and_its_watermark_with_it(monkeypatch):
    asked = []
    staged, sources = datetime(2027, 1, 2, tzinfo=timezone.utc), datetime(2026, 12, 30, tzinfo=timezone.utc)
    found = read(item())
    monkeypatch.setattr(tile_build, "staging_modified_at", lambda name: staged)
    monkeypatch.setattr(tile_build, "staged_features", lambda register, layer, box: asked.append(box) or found)
    monkeypatch.setattr(tile_build, "last_modified", lambda url: sources)
    (tree,) = tile_build.staged_notables(X, Y)
    assert (tree["latitude"], tree["longitude"], tree["name"]) == (51.65, 0.001, "Gilwell Oak")
    assert tile_build.newest_input(tile_build.TileInputs(tile_name(X, Y), (), ())) == staged
    assert asked == [(SOUTH - MARGIN, NORTH + MARGIN, WEST - MARGIN, EAST + MARGIN)] * 2
    found = []
    assert tile_build.newest_input(tile_build.TileInputs(tile_name(X, Y), (), ())) == sources


def test_a_register_not_staged_yet_names_nothing(monkeypatch):
    monkeypatch.setattr(tile_build, "staging_modified_at", lambda name: datetime.fromtimestamp(0, tz=timezone.utc))
    assert tile_build.staged_notables(X, Y) == [] and tile_build.notables_published_at(X, Y) is None


def test_a_feature_has_an_envelope():
    assert envelope(read(item())[0]["geometry"]) == (0.001, 51.65, 0.001, 51.65)
