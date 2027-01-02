"""The website atlas publisher, offline: the map projections, one city's
numbers, the merge across cities, and what is uploaded and deleted."""

import json
import sys
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import pytest

duckdb = pytest.importorskip("duckdb")
np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "website"))

import country_maps as cm  # noqa: E402
import publish_atlas as pa  # noqa: E402
from publish_homepage import PublishError  # noqa: E402

FRAMES = json.loads(pa.FRAMES.read_text(encoding="utf-8"))
# d3-geo 3.1.1's own answers, from the website's scripts/country-map.mjs.
D3 = json.loads((HERE / "fixtures" / "d3_country_points.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("country", sorted(D3))
def test_projection_matches_d3(country):
    points = D3[country]
    x, y = cm.project(FRAMES[country]["projection"], *zip(*(point for point, _ in points)))
    for px, py, (_, expected) in zip(x, y, points):
        if expected is None:
            assert np.isnan(px) and np.isnan(py)
        else:
            assert (px, py) == pytest.approx(expected, abs=1e-6)


def test_every_framed_country_is_checked_against_d3():
    assert D3.keys() == FRAMES.keys()


def test_dots_keep_their_source_color_and_saturate():
    frame = FRAMES["Netherlands"]["projection"]
    detail = cm.canvas()
    for _ in range(2):
        cm.add(detail, *cm.pixels(frame, [4.90] * 200 + [5.12], [52.37] * 200 + [52.09], [False] * 200 + [True]))
    assert detail.max() == 255
    overview, palette, tiles = cm.render(detail)
    assert palette == {"city": cm.OCHRE, "aerial": cm.GREEN}
    with Image.open(BytesIO(overview)) as image:
        assert image.size == cm.SIZE
        for lon, lat, color in ((4.90, 52.37, (139, 101, 30)), (5.12, 52.09, (33, 101, 72))):
            (x,), (y,) = cm.project(frame, [lon], [lat])
            assert image.getpixel((int(x * cm.SCALE), int(y * cm.SCALE)))[:3] == color
    assert 0 < len(tiles) < cm.GRID**2


def test_a_dot_at_a_section_corner_reaches_all_four(monkeypatch):
    monkeypatch.setattr(cm, "GRID", 2)
    monkeypatch.setattr(cm, "TILE", (8, 8))
    detail = np.zeros((2, 16, 16), dtype=np.uint8)
    detail[0, 7, 7] = 1
    assert set(cm.sections(detail, {"city": "green", "aerial": "green"})) == {0, 1, 2, 3}


def cities():
    return [{"code": code, "name": code, "country": "Netherlands", "trees": 1, "ecoregion": {"id": 1, "name": "R"}}
            for code in ("NLAMS", "NLUTC")]


CATALOGUE = {"revision": "r", "species": [
    {"species": "Acer rubrum", "slug": "acer-rubrum", "common_name": "Red maple", "rank": 1, "is_genus_only": False},
    {"species": "Acer", "slug": "acer", "common_name": None, "rank": 2, "is_genus_only": True},
]}
CONTEXT = {"regions": {1: ("Forest", "Palearctic")}, "taxa": {"Acer rubrum": ("Acer", "Sapindaceae", {1})},
           "ranks": {"Acer rubrum": 1}}


def build(tmp_path, read_url=None):
    con = duckdb.connect()
    for code, sizes, lon, lat in (("NLAMS", [1, 2, 3, 4, 5, 6], 4.90, 52.37), ("NLUTC", [7, 5, 0, None, 241], 5.12, 52.09)):
        # Utrecht's file predates the crown column.
        crown = "4.0 AS crown_width_m," if code == "NLAMS" else ""
        con.execute(f"""
            COPY (
                SELECT 'Acer rubrum' AS species, i::varchar AS tree_id, d AS diameter_at_breast_height, {crown}
                       DATE '1994-05-01' AS plant_date, {lon} AS longitude, {lat} AS latitude,
                       'AMSTERDAM_TREES' AS data_source,
                       TIMESTAMPTZ '2026-12-01 12:34:56+00' AS {code.lower()}_published_data_updated_through
                FROM unnest($sizes) WITH ORDINALITY AS t(d, i)
                UNION ALL SELECT 'Acer rubrum', 'p', 100, {'4.0,' if crown else ''} NULL, {lon}, {lat}, 'PREDICTED_NL', NULL
                UNION ALL SELECT 'Acer', 'g', 50, {'4.0,' if crown else ''} NULL, {lon}, {lat}, 'OSM_NL', NULL
                UNION ALL SELECT 'Unknown', 'c', NULL, {'4.0,' if crown else ''} NULL, NULL, NULL, 'COMMUNITY_NL', NULL
            ) TO '{(tmp_path / f"{code}.parquet").as_posix()}' (FORMAT PARQUET)
        """, {"sizes": sizes})
    return pa.build(con, cities(), read_url or (lambda code, again: (tmp_path / f"{code}.parquet").as_posix()),
                    CONTEXT, CATALOGUE, FRAMES, tmp_path / "out")


def test_numbers_merge_across_cities(tmp_path):
    index = build(tmp_path)
    pa.validate(index, cities(), None)
    inventory = index["inventory"]["NLAMS"]
    assert inventory["updated_through"] == "2026-12-01T12:34:56+00:00"
    assert inventory["columns"][-1] == {"name": "nlams_published_data_updated_through",
                                        "type": "TIMESTAMP WITH TIME ZONE"}
    assert [s["data_source"] for s in inventory["sources"]] == [
        "AMSTERDAM_TREES", "COMMUNITY_NL", "OSM_NL", "PREDICTED_NL"]
    assert [s["trees"] for s in inventory["sources"]] == [6, 1, 1, 1]
    place = index["atlas"]["places"]["NLAMS"]
    assert (place["trees"], place["municipal"], place["osm"], place["predicted"]) == (9, 6, 1, 1)
    assert place["coordinates"] == [4.9, 52.37]
    leader, = index["atlas"]["leading"]["Netherlands"]
    assert (leader["species"], leader["slug"], leader["trees"]) == ("Acer rubrum", "acer-rubrum", 13)
    rows = index["atlas"]["largest"]["Acer rubrum"]
    # No prediction, nothing over 240 inches, ties by city.
    assert [(r["inches"], r["code"]) for r in rows] == [
        (7, "NLUTC"), (6, "NLAMS"), (5, "NLAMS"), (5, "NLUTC"), (4, "NLAMS")]
    profile = index["profiles"]["NLAMS"]
    assert (profile["trees"], profile["named"], profile["taxa"]) == (9, 8, 2)
    assert profile["native_range"] == {"ecoregion": 7}
    assert profile["crown"] == {"2": 9} and index["profiles"]["NLUTC"]["crown"] == {}
    assert profile["plantings"] == {"1990": 6}
    assert profile["top_genus"] == {"name": "Acer", "trees": 7}
    country = index["maps"]["countries"]["netherlands"]
    assert country["projection"] == FRAMES["Netherlands"]["projection"]
    assert all((tmp_path / "out" / name).exists() for name in pa.images(index))


def test_a_city_replaced_mid_run_is_read_at_its_live_generation(tmp_path):
    asked = []

    def read_url(code, again):
        asked.append((code, again))
        if code == "NLUTC" and not again:
            return "gone.parquet"
        return (tmp_path / f"{code}.parquet").as_posix()

    real = pa.gone
    pa.gone = lambda exc: "gone.parquet" in str(exc)
    try:
        index = build(tmp_path, read_url)
    finally:
        pa.gone = real
    assert ("NLUTC", True) in asked and index["atlas"]["places"]["NLUTC"]["trees"] == 8


@pytest.mark.parametrize("source, kind", [
    ("PREDICTED_USBOS", "predicted"), ("OSM_USBOS", "osm"), ("COMMUNITY_USBOS", "community"),
    ("SATELLITE_USBOS", "satellite"), ("SF_OPENDATA", "municipal"), ("MASS_MIT", "municipal"), (None, "unknown"),
])
def test_source_kinds(source, kind):
    assert pa.source_kind(source) == kind


def test_validation_refuses_lost_cities_trees_and_maps(tmp_path):
    index = build(tmp_path)
    with pytest.raises(PublishError, match="different cities"):
        pa.validate(index, cities()[:1], None)
    live = json.loads(json.dumps(index))
    live["atlas"]["places"]["NLAMS"]["trees"] = 1000
    with pytest.raises(PublishError, match="candidate holds"):
        pa.validate(index, cities(), live)
    live = json.loads(json.dumps(index))
    live["maps"]["countries"]["belgium"] = {}
    with pytest.raises(PublishError, match="belgium"):
        pa.validate(index, cities(), live)


def test_the_index_is_uploaded_last_and_only_old_unnamed_images_are_deleted(tmp_path):
    index = build(tmp_path)
    now = datetime.now(timezone.utc)
    have = sorted(pa.images(index))[0]
    listed = {f"{pa.PREFIX}/{name}": {"generation": 5, "modified": now - timedelta(days=age)}
              for name, age in ((have, 9), ("images/old.webp", 9), ("images/new.webp", 1), ("images/live.webp", 9))}
    live = {"maps": {"countries": {"x": {"overview": "images/live.webp", "tiles": {}}}}}
    bucket = Mock()
    pa.publish(bucket, index, live, 42, listed, tmp_path / "out")
    names = [call.args[0] for call in bucket.put.call_args_list]
    assert names[-1] == pa.INDEX and bucket.put.call_args.kwargs["if_generation_match"] == 42
    assert f"{pa.PREFIX}/{have}" not in names and len(names) == len(pa.images(index))
    bucket.delete.assert_called_once_with(f"{pa.PREFIX}/images/old.webp", 5)


def test_a_failed_image_upload_never_moves_the_index(tmp_path):
    index = build(tmp_path)
    bucket = Mock()
    bucket.put.side_effect = PublishError("network")
    with pytest.raises(PublishError):
        pa.publish(bucket, index, None, 0, {}, tmp_path / "out")
    assert pa.INDEX not in [call.args[0] for call in bucket.put.call_args_list]


def test_inventory_uses_the_listed_generation_and_repins_metadata(monkeypatch):
    inputs = pa.Inputs(None)
    inputs.listed["city"] = {"generation": 3, "size": 123, "modified": datetime(2026, 1, 1, tzinfo=timezone.utc)}
    assert inputs.file_info("city", 3) == {"bytes": 123, "last_modified": "2026-01-01T00:00:00+00:00"}
    response = BytesIO()
    response.headers = {"Content-Length": "456", "Last-Modified": "Fri, 02 Jan 2026 00:00:00 GMT"}
    request = Mock(return_value=response)
    monkeypatch.setattr(pa, "urlopen", request)
    assert inputs.file_info("city", 4) == {"bytes": 456, "last_modified": "2026-01-02T00:00:00+00:00"}
    assert request.call_args.args[0].full_url.endswith("/city?generation=4")


def test_species_key_only_tracks_fields_the_atlas_reads():
    key = pa.species_key(CATALOGUE)
    assert key == pa.species_key({**CATALOGUE, "revision": "next", "generated_at": "tomorrow",
                                  "species": CATALOGUE["species"][::-1]})
    for field in ("rank", "slug", "species", "common_name", "is_genus_only"):
        row = {**CATALOGUE["species"][0], field: "different"}
        assert key != pa.species_key({"species": [row, CATALOGUE["species"][1]]})


def test_timestamp_only_republish_skips_the_scan(monkeypatch):
    inputs = Mock()
    inputs.generation.return_value = 1
    generations = {key: 1 for key in ("NLAMS", "NLUTC", "ecoregions", "enrichment")}
    key = pa.inputs_key(cities(), generations, pa.species_key(CATALOGUE), pa.builder_version())
    feeds = {pa.INDEX: {"inputs_key": key, "generated_at": "yesterday"},
             pa.HOMEPAGE: {"stats": {"cities": cities()}}}
    inputs.read.side_effect = lambda name: (feeds[name], 1)
    monkeypatch.setattr(pa.HmacClient, "from_env", lambda: None)
    monkeypatch.setattr(pa, "Inputs", lambda bucket: inputs)
    monkeypatch.setattr(pa, "read_catalogue", lambda _: {**CATALOGUE, "revision": "new", "generated_at": "today"})
    monkeypatch.setattr(pa, "connect", lambda _: pytest.fail("unchanged atlas opened DuckDB"))
    assert pa.main(["--dry-run"]) == 0


def test_the_key_follows_the_inputs_not_the_homepage_counts():
    key = pa.inputs_key(cities(), {"NLAMS": 1}, "r", "v")
    assert key == pa.inputs_key([{**c, "trees": 99} for c in cities()], {"NLAMS": 1}, "r", "v")
    assert key != pa.inputs_key(cities(), {"NLAMS": 2}, "r", "v")
    assert key != pa.inputs_key(cities(), {"NLAMS": 1}, "r2", "v")


def test_an_incomplete_native_range_is_not_counted_as_foreign():
    city = {"id": 1, "biome": "forest", "realm": "nearctic"}
    assert pa.native_range_bucket(city, {2, 3}, {2: ("desert", "palearctic")}) is None
    assert pa.native_range_bucket(city, {2}, {2: ("desert", None)}) is None
    assert pa.native_range_bucket(city, {2, 3}, {2: ("forest", "palearctic")}) == "biome"


def test_profile_ranges_count_each_tree_once_and_measurements_have_their_own_coverage():
    context = {
        "regions": {1: ("forest", "nearctic"), 2: ("forest", "palearctic"),
                    3: ("desert", "nearctic"), 4: ("desert", "palearctic")},
        "taxa": {"Acer": ("Acer", "Sapindaceae", {1, 2, 3}), "Abies alba": ("Abies", "Pinaceae", {2, 3}),
                 "Pinus edulis": ("Pinus", "Pinaceae", {3}), "Agave americana": ("Agave", "Asparagaceae", {4})},
        "ranks": {"Agave americana": 1, "Pinus edulis": 2, "Abies alba": 3},
    }
    con = duckdb.connect()
    con.execute("""
        CREATE TABLE records(species VARCHAR, dbh DOUBLE, plant_date DATE, crown DOUBLE);
        INSERT INTO records VALUES ('Acer', 6, '1999-01-01', NULL), ('Acer', 5.9, NULL, NULL),
            ('Abies alba', 12, NULL, NULL), ('Pinus edulis', 24, NULL, NULL), ('Agave americana', 36, NULL, NULL),
            ('Newtaxon alba', 0, NULL, NULL), ('Unknown', NULL, '3000-01-01', NULL), (NULL, NULL, NULL, NULL);
    """)
    profile = pa.city_profile(con, {"id": 1, "name": "here"}, context)
    assert (profile["trees"], profile["named"], profile["taxa"]) == (8, 6, 5)
    assert profile["native_range"] == {"ecoregion": 2, "biome": 1, "realm": 1, "elsewhere": 1}
    assert profile["dbh"] == {"1": 1, "2": 1, "3": 1, "4": 1, "5": 1}
    assert profile["crown"] == {} and profile["plantings"] == {"1990": 1}
    assert [s["species"] for s in profile["leading_species"]] == ["Agave americana", "Pinus edulis", "Abies alba"]
    assert pa.city_profile(con, None, context)["native_range"] == {}
