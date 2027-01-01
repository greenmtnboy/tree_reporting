"""The world block publisher, offline: cutting projections into blocks, the
manifest, the guards that keep a bad run from replacing the live one, and the
contract with the map that reads the files.

The build functions take a DuckDB connection, so these drive them over small
synthetic projections. The network side (listing, signed upload, generation
preconditions, deletes) is exercised by a real dry run, not here.
"""

from __future__ import annotations

import math
import re
import sys
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pytest

RAW = Path(__file__).resolve().parents[1]
DATA = RAW.parent
REPO = DATA.parent
sys.path.insert(0, str(DATA / "world"))
sys.path.insert(0, str(DATA / "website"))

import publish_blocks as pb  # noqa: E402
from publish_homepage import PublishError  # noqa: E402

AT = "2026-11-09T06:00:00+00:00"
BOSTON = (-71.0589, 42.3601)
BURLINGTON = (-73.2121, 44.4759)
CITIES = [
    {"code": "USBOS", "name": "Boston", "country": "United States", "coordinates": list(BOSTON)},
    {"code": "USBTV", "name": "Burlington, VT", "country": "United States", "coordinates": list(BURLINGTON)},
    {"code": "USSTO", "name": "Stoughton", "country": "United States", "coordinates": [-71.1, 42.12]},
    {"code": "USNEW", "name": "Newtown", "country": "United States", "coordinates": [-100.0, 40.0]},
]


def tile(lon: float, lat: float, zoom: int) -> tuple[int, int]:
    """The reference Web Mercator tile of a point (the map's `lngLatToTile`)."""
    n = 2 ** zoom
    rad = math.radians(lat)
    return (
        int((lon + 180.0) / 360.0 * n),
        int((1.0 - math.log(math.tan(rad) + 1.0 / math.cos(rad)) / math.pi) / 2.0 * n),
    )


def block_key(lon: float, lat: float) -> int:
    x, y = tile(lon, lat, pb.BLOCK_ZOOM)
    return x * 2 ** pb.BLOCK_ZOOM + y


def write_projection(con, path: Path, code: str, center: tuple[float, float], rows: int, *, spread=0.2,
                     species=("Acer rubrum", "Quercus palustris"), drop: tuple[str, ...] = (), extra: str = "") -> str:
    """A browser projection (tree_browser_city.preql's columns) of `rows` trees around `center`."""
    lon, lat = center
    columns = {
        "tree_id": f"'{code.lower()}-' || i",
        "city": f"'{code}'",
        "data_source": f"'{code}_OPENDATA'",
        "species": f"[{', '.join(repr(s) for s in species)}][1 + i % {len(species)}]",
        "cultivar": "CASE WHEN i % 7 = 0 THEN 'Armstrong' END",
        "tree_name": "CASE WHEN i % 1000 = 0 THEN 'Old Elm ' || i END",
        "display_name": f"[{', '.join(repr(s + ' (common)') for s in species)}][1 + i % {len(species)}]",
        "tree_form": "'broadleaf'",
        # Named or blurbed (`is_notable`), true or null as the projection writes it.
        "notable": "CASE WHEN i % 1000 IN (0, 500) THEN true END",
        "significance": "CASE WHEN i % 1000 = 500 THEN 'Planted for the centenary' END",
        "significance_source": f"CASE WHEN i % 1000 = 500 THEN 'NOTABLE_{code}' END",
        "plant_date": "CAST(NULL AS DATE)",
        "diameter_at_breast_height": "CAST(4 + i % 30 AS DOUBLE)",
        "crown_width_m": "CAST(NULL AS DOUBLE)",
        "predicted_crown_width_m": "CAST(3 + i % 9 AS DOUBLE) + 0.123456789",
        "height_m": "CAST(NULL AS DOUBLE)",
        "predicted_height_m": "CAST(6 + i % 12 AS DOUBLE)",
        "latitude": f"{lat} + ((i * 7919) % 1000 - 500) / 1000.0 * {spread}",
        "longitude": f"{lon} + ((i * 104729) % 1000 - 500) / 1000.0 * {spread}",
        "submission_photo_url": "CAST(NULL AS VARCHAR)",
        "prediction_inputs_published_through": "TIMESTAMPTZ '2026-11-09 06:00:00+00'",
    }
    select = ", ".join(f"{expr} AS {name}" for name, expr in columns.items() if name not in drop)
    con.execute(f"COPY (SELECT {select} FROM range({rows}) t(i) {extra}) TO '{path.as_posix()}' (FORMAT parquet)")
    return path.as_posix()


@pytest.fixture()
def con():
    connection = duckdb.connect()
    yield connection
    connection.close()


def build(con, tmp_path: Path, sources: dict[str, str], name="out") -> tuple[dict, Path]:
    out = tmp_path / name
    pb.load_rows(con, sources)
    pb.build_world(con)
    blocks, vocab, notable = pb.write_files(con, out)
    manifest = pb.build_manifest(CITIES, blocks, vocab, notable, {code: 1 for code in sources}, AT)
    pb.validate(manifest, None)
    return manifest, out


@pytest.fixture()
def world(con, tmp_path):
    sources = {
        "USBOS": write_projection(con, tmp_path / "usbos.parquet", "USBOS", BOSTON, 5000),
        "USBTV": write_projection(con, tmp_path / "usbtv.parquet", "USBTV", BURLINGTON, 800, spread=0.05,
                                  species=("Ulmus americana", "Acer saccharum")),
    }
    manifest, out = build(con, tmp_path, sources)
    return manifest, out, sources


# ---------------------------------------------------------------------------
# The cut
# ---------------------------------------------------------------------------


def test_every_tree_lands_in_the_block_of_its_own_position(con, world):
    manifest, out, _ = world
    assert manifest["trees"] == 5800 == sum(b[1] for b in manifest["blocks"])
    for key, rows, digest, _cities in manifest["blocks"]:
        path = out / pb.block_name(key, digest)
        positions = con.execute(f"SELECT longitude::DOUBLE, latitude::DOUBLE FROM read_parquet('{path.as_posix()}')").fetchall()
        assert len(positions) == rows
        assert {block_key(lon, lat) for lon, lat in positions} == {key}


def test_a_blocks_position_is_the_projections_to_a_ten_millionth_of_a_degree(con, world):
    manifest, out, sources = world
    files = ", ".join(f"'{(out / pb.block_name(key, digest)).as_posix()}'" for key, _r, digest, _c in manifest["blocks"])
    worst = con.execute(f"""
        SELECT max(abs(CAST(b.latitude AS DOUBLE) - p.latitude)),
               max(abs(CAST(b.longitude AS DOUBLE) - p.longitude)),
               count(*)
        FROM read_parquet([{files}]) b
        JOIN read_parquet([{", ".join(f"'{path}'" for path in sources.values())}]) p USING (tree_id)
    """).fetchone()
    assert worst[2] == manifest["trees"]
    assert worst[0] <= 0.5e-7 and worst[1] <= 0.5e-7


def test_a_blocks_crown_width_is_the_projections_to_the_centimetre(con, tmp_path):
    path = write_projection(con, tmp_path / "usbos.parquet", "USBOS", BOSTON, 50)
    widened = tmp_path / "widened.parquet"
    # An imagery estimate as the projections carry it: a float32's value widened to a double.
    con.execute(
        f"COPY (SELECT * REPLACE (CAST(CAST(3.0 + hash(tree_id) % 1000 / 7.0 AS FLOAT) AS DOUBLE) AS crown_width_m) "
        f"FROM read_parquet('{path}')) TO '{widened.as_posix()}' (FORMAT parquet)"
    )
    manifest, out = build(con, tmp_path, {"USBOS": widened.as_posix()})
    files = ", ".join(f"'{(out / pb.block_name(b[0], b[2])).as_posix()}'" for b in manifest["blocks"])
    rows = con.execute(f"""
        SELECT b.crown_width_m, p.crown_width_m
        FROM read_parquet([{files}]) b JOIN read_parquet('{widened.as_posix()}') p USING (tree_id)
    """).fetchall()
    assert len(rows) == 50
    assert any(projected != round(projected, 2) for _, projected in rows)
    for written, projected in rows:
        assert written == round(projected, 2)


def test_a_blocks_position_is_delta_encoded(con, world):
    """Parquet v2: the DECIMAL position as delta-packed scaled integers, the
    encoding that makes it a few bits a tree in Morton order."""
    manifest, out, _ = world
    key, _rows, digest, _ = manifest["blocks"][0]
    stored = {name: (kind, encodings) for name, kind, encodings in con.execute(
        "SELECT path_in_schema, type, encodings FROM parquet_metadata(?) WHERE path_in_schema IN ('latitude', 'longitude')",
        [(out / pb.block_name(key, digest)).as_posix()],
    ).fetchall()}
    assert {name: kind for name, (kind, _) in stored.items()} == {"latitude": "INT32", "longitude": "INT64"}
    assert all("DELTA_BINARY_PACKED" in encodings for _, encodings in stored.values()), stored


def test_a_block_is_the_projection_columns_without_the_watermark(con, world):
    manifest, out, _ = world
    key, _rows, digest, _ = manifest["blocks"][0]
    described = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{(out / pb.block_name(key, digest)).as_posix()}')").fetchall()
    assert [(name, kind) for name, kind, *_ in described] == list(pb.BLOCK_COLUMNS)
    assert manifest["columns"] == [name for name, _ in pb.COLUMNS]
    assert "prediction_inputs_published_through" not in manifest["columns"]
    # The text stays out of the blocks and the vocabulary: it is the notable
    # file's, and a block row carries only the bit.
    assert not {"tree_name", "significance", "significance_source"} & set(manifest["columns"])
    assert "tree_name" not in pb.VOCAB_COLUMNS
    assert {name for name, _ in pb.NOTABLE_COLUMNS} >= {"tree_name", "significance", "significance_source"}


def test_blocks_from_different_inventories_sit_side_by_side_and_the_manifest_says_whose(world):
    manifest, _, _ = world
    codes = [c["code"] for c in manifest["cities"]]
    # Registry order, and only cities with trees: the unpublished one is not a bookmark yet.
    assert codes == ["USBOS", "USBTV"]
    assert {c["code"]: c["trees"] for c in manifest["cities"]} == {"USBOS": 5000, "USBTV": 800}
    by_key = {b[0]: b for b in manifest["blocks"]}
    assert by_key[block_key(*BOSTON)][3][0] == codes.index("USBOS")
    assert by_key[block_key(*BURLINGTON)][3][0] == codes.index("USBTV")
    for city in manifest["cities"]:
        assert city["blocks"] == sum(1 for b in manifest["blocks"] if codes.index(city["code"]) in b[3][0::2])


def test_rows_are_in_cell_order_so_a_phone_cell_is_one_run(con, world):
    manifest, out, _ = world
    key, _rows, digest, _ = max(manifest["blocks"], key=lambda b: b[1])
    path = (out / pb.block_name(key, digest)).as_posix()
    x, y = pb.tile_sql("longitude", "latitude", 14)
    cells = [row[0] for row in con.execute(
        f"SELECT {x} * 16384 + {y} FROM read_parquet('{path}', file_row_number = true) ORDER BY file_row_number"
    ).fetchall()]
    runs = 1 + sum(1 for a, b in zip(cells, cells[1:]) if a != b)
    assert runs == len(set(cells)), "a z14 cell's rows are split across the file"


def test_a_tree_two_cities_publish_is_written_once(con, tmp_path):
    boston = write_projection(con, tmp_path / "usbos.parquet", "USBOS", BOSTON, 100, spread=0.01)
    neighbour = tmp_path / "ussto.parquet"
    con.execute(
        f"COPY (SELECT * REPLACE ('USSTO' AS city) FROM read_parquet('{boston}') WHERE tree_id IN ('usbos-1', 'usbos-2')) "
        f"TO '{neighbour.as_posix()}' (FORMAT parquet)"
    )
    manifest, out = build(con, tmp_path, {"USBOS": boston, "USSTO": neighbour.as_posix()})
    assert manifest["trees"] == 100
    files = ", ".join(f"'{(out / pb.block_name(b[0], b[2])).as_posix()}'" for b in manifest["blocks"])
    kept = con.execute(f"SELECT tree_id, city FROM read_parquet([{files}]) WHERE tree_id IN ('usbos-1', 'usbos-2')").fetchall()
    # The first city by code keeps it, so a rebuild keeps the same row.
    assert sorted(kept) == [("usbos-1", "USBOS"), ("usbos-2", "USBOS")]
    assert [c["code"] for c in manifest["cities"]] == ["USBOS"]


def test_the_vocabulary_holds_every_value_of_every_enum_column(con, world):
    manifest, out, _ = world
    files = ", ".join(f"'{(out / pb.block_name(b[0], b[2])).as_posix()}'" for b in manifest["blocks"])
    vocab = (out / manifest["vocab"]).as_posix()
    for column in pb.VOCAB_COLUMNS:
        in_blocks = {row[0] for row in con.execute(
            f"SELECT DISTINCT {column} FROM read_parquet([{files}]) WHERE {column} IS NOT NULL").fetchall()}
        in_vocab = {row[0] for row in con.execute(
            f"SELECT value FROM read_parquet('{vocab}') WHERE kind = '{column}'").fetchall()}
        assert in_vocab == in_blocks, column
    assert "Ulmus americana" in {row[0] for row in con.execute(
        f"SELECT value FROM read_parquet('{vocab}') WHERE kind = 'species'").fetchall()}


def test_a_rebuild_of_the_same_trees_names_every_file_the_same(con, tmp_path, world):
    manifest, _, sources = world
    again, _ = build(con, tmp_path, sources, name="again")
    assert again["blocks"] == manifest["blocks"]
    assert again["vocab"] == manifest["vocab"]
    assert notable_files(again) == notable_files(manifest)
    assert pb.content_of(again) == pb.content_of(manifest)


def test_the_strips_the_world_is_sorted_in_do_not_change_a_file(con, tmp_path, world, monkeypatch):
    """Sorting a strip at a time is how the build fits the worker's disk; the files are the same bytes."""
    manifest, _, sources = world
    monkeypatch.setattr(pb, "STRIP_ROWS", 1)  # every block its own strip
    again, _ = build(con, tmp_path, sources, name="strips")
    assert len(again["blocks"]) > 1 and pb.content_of(again) == pb.content_of(manifest)


def test_a_strip_is_whole_blocks_and_every_block_is_in_one():
    blocks = [{"key": k, "rows": rows} for k, rows in enumerate([3, 3, 9, 1, 1, 2])]
    cut = pb.strips(blocks, 6)
    assert [[b["rows"] for b in run] for run in cut] == [[3, 3], [9], [1, 1, 2]]
    assert pb.strips([], 6) == []


def test_one_changed_tree_renames_only_its_block(con, tmp_path, world):
    manifest, _, sources = world
    moved = tmp_path / "usbtv-edited.parquet"
    con.execute(
        f"COPY (SELECT * REPLACE (CASE WHEN tree_id = 'usbtv-0' THEN 99.0 ELSE diameter_at_breast_height END "
        f"AS diameter_at_breast_height) FROM read_parquet('{sources['USBTV']}')) TO '{moved.as_posix()}' (FORMAT parquet)"
    )
    edited, _ = build(con, tmp_path, {**sources, "USBTV": moved.as_posix()}, name="edited")
    changed = [a[0] for a, b in zip(manifest["blocks"], edited["blocks"]) if a != b]
    assert len(changed) == 1
    assert edited["vocab"] == manifest["vocab"]
    assert notable_files(edited) == notable_files(manifest)


def test_a_projection_built_before_a_column_existed_reads_it_as_null(con, tmp_path):
    older = write_projection(con, tmp_path / "usbos.parquet", "USBOS", BOSTON, 50, spread=0.01,
                             drop=("height_m", "predicted_height_m", "cultivar", "notable", "significance",
                                   "significance_source"))
    manifest, out = build(con, tmp_path, {"USBOS": older})
    files = ", ".join(f"'{(out / pb.block_name(b[0], b[2])).as_posix()}'" for b in manifest["blocks"])
    assert con.execute(
        f"SELECT count(*), count(height_m), count(cultivar), count(notable) FROM read_parquet([{files}])"
    ).fetchone() == (50, 0, 0, 0)
    assert notable_files(manifest) == {"USBOS": None}


def test_a_projection_missing_a_required_column_fails_the_run(con, tmp_path):
    broken = write_projection(con, tmp_path / "usbos.parquet", "USBOS", BOSTON, 10, drop=("display_name",))
    with pytest.raises(PublishError, match="display_name"):
        pb.load_rows(con, {"USBOS": broken})


def test_rows_without_a_position_are_left_out(con, tmp_path):
    path = write_projection(con, tmp_path / "usbos.parquet", "USBOS", BOSTON, 20, spread=0.01)
    holed = tmp_path / "holed.parquet"
    con.execute(
        f"COPY (SELECT * REPLACE (CASE WHEN tree_id = 'usbos-3' THEN NULL ELSE latitude END AS latitude) "
        f"FROM read_parquet('{path}')) TO '{holed.as_posix()}' (FORMAT parquet)"
    )
    manifest, _ = build(con, tmp_path, {"USBOS": holed.as_posix()})
    assert manifest["trees"] == 19


# ---------------------------------------------------------------------------
# Notable trees: one bit in the blocks, the text in a file of its own
# ---------------------------------------------------------------------------


def blocks_of(manifest: dict, out: Path) -> str:
    return ", ".join(f"'{(out / pb.block_name(b[0], b[2])).as_posix()}'" for b in manifest["blocks"])


def notable_files(manifest: dict) -> dict:
    """Each listed city's notable file, None where it has no notable tree."""
    return {c["code"]: c["notable"] for c in manifest["cities"]}


def test_no_column_is_required_because_this_table_has_no_null_in_it(con, world):
    """DuckDB 2 takes REQUIRED from table statistics; a file's bytes may not depend on other rows."""
    manifest, out, _ = world
    files = [out / name for name in notable_files(manifest).values() if name]
    files += sorted((out / "blocks").glob("*.parquet"))
    assert len(files) > 2
    for file in files:
        required = {name for (name,) in con.execute(
            f"SELECT name FROM parquet_schema('{file.as_posix()}') WHERE repetition_type = 'REQUIRED' AND num_children IS NULL"
        ).fetchall()}
        assert required <= {"tree_id"}, file.name


def test_a_block_carries_the_notable_bit_true_or_null_never_false(con, world):
    manifest, out, _ = world
    flags = dict(con.execute(
        f"SELECT notable, count(*) FROM read_parquet([{blocks_of(manifest, out)}]) GROUP BY 1").fetchall())
    # Boston's 5,000 rows have ten notable trees, Burlington's 800 two.
    assert flags == {True: 12, None: 5788}


def test_each_city_has_its_own_notable_file_named_in_its_manifest_entry(con, world):
    manifest, out, _ = world
    files = notable_files(manifest)
    assert "notable" not in manifest, "no world-wide file: a city's text is its own"
    for code, name in files.items():
        assert re.fullmatch(rf"notable-{code.lower()}-[0-9a-f]{{16}}\.parquet", name)
        cities = {row[0] for row in con.execute(f"SELECT DISTINCT city FROM read_parquet('{(out / name).as_posix()}')").fetchall()}
        assert cities == {code}


def test_the_notable_files_hold_the_text_of_every_notable_block_row_and_nothing_else(con, world):
    manifest, out, _ = world
    paths = [(out / name).as_posix() for name in notable_files(manifest).values()]
    described = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{paths[0]}')").fetchall()
    assert [(name, kind) for name, kind, *_ in described] == list(pb.NOTABLE_COLUMNS)
    rows = con.execute(f"SELECT * FROM read_parquet({paths}) ORDER BY city, tree_id").fetchall()
    flagged = con.execute(
        f"SELECT tree_id, city FROM read_parquet([{blocks_of(manifest, out)}]) WHERE notable ORDER BY city, tree_id"
    ).fetchall()
    assert [(tree_id, city) for tree_id, city, *_ in rows] == flagged
    by_id = {row[0]: row for row in rows}
    assert by_id["usbos-1000"][2:] == ("Old Elm 1000", None, None)
    assert by_id["usbtv-500"][2:] == (None, "Planted for the centenary", "NOTABLE_USBTV")


def test_a_notable_tree_two_cities_publish_is_one_notable_row(con, tmp_path):
    boston = write_projection(con, tmp_path / "usbos.parquet", "USBOS", BOSTON, 1001, spread=0.01)
    neighbour = tmp_path / "ussto.parquet"
    con.execute(
        f"COPY (SELECT * REPLACE ('USSTO' AS city) FROM read_parquet('{boston}') WHERE tree_id = 'usbos-1000') "
        f"TO '{neighbour.as_posix()}' (FORMAT parquet)"
    )
    manifest, out = build(con, tmp_path, {"USBOS": boston, "USSTO": neighbour.as_posix()})
    rows = con.execute(f"SELECT tree_id, city FROM read_parquet('{(out / notable_files(manifest)['USBOS']).as_posix()}')").fetchall()
    assert sorted(rows) == [("usbos-0", "USBOS"), ("usbos-1000", "USBOS"), ("usbos-500", "USBOS")]
    assert set(notable_files(manifest)) == {"USBOS"}


def test_a_changed_blurb_renames_its_citys_notable_file_and_nothing_else(con, tmp_path, world):
    manifest, _, sources = world
    edited_path = tmp_path / "usbos-edited.parquet"
    con.execute(
        f"COPY (SELECT * REPLACE (CASE WHEN tree_id = 'usbos-500' THEN 'Planted in 1925' ELSE significance END "
        f"AS significance) FROM read_parquet('{sources['USBOS']}')) TO '{edited_path.as_posix()}' (FORMAT parquet)"
    )
    edited, _ = build(con, tmp_path, {**sources, "USBOS": edited_path.as_posix()}, name="edited")
    assert edited["blocks"] == manifest["blocks"]
    assert notable_files(edited)["USBOS"] != notable_files(manifest)["USBOS"]
    assert notable_files(edited)["USBTV"] == notable_files(manifest)["USBTV"]
    assert pb.content_of(edited) != pb.content_of(manifest)


# ---------------------------------------------------------------------------
# Rebuilding only what changed
# ---------------------------------------------------------------------------

EASTON = (-71.0, 42.36)  # the next block east of Boston's


def publish(con, out: Path, sources: dict[str, str], live: dict | None = None, live_out: Path | None = None,
            generations: dict[str, int] | None = None) -> tuple[dict, pb.Report]:
    """A run as `main` makes it: over *live* when given, else a full one. Unlisted generations are 1."""
    report = pb.Report()
    inputs = {code: (generations or {}).get(code, 1) for code in sources}
    if live is None:
        built = pb.build_all(con, out, sources, None, report)
    else:
        built = pb.build_changed(con, out, sources, inputs, live, lambda name: (live_out / name).as_posix(),
                                 None, None, report)
        assert built is not None
    manifest = pb.build_manifest(CITIES, built.blocks, built.vocab, built.notable, inputs, AT, built.state)
    pb.validate(manifest, live)
    return manifest, report


def copy_of(con, source: str, path: Path, select: str = "*", where: str = "true") -> str:
    con.execute(f"COPY (SELECT {select} FROM read_parquet('{source}') WHERE {where}) TO '{path.as_posix()}' (FORMAT parquet)")
    return path.as_posix()


@pytest.fixture()
def published(con, tmp_path, monkeypatch):
    """Three cities published by a full run: Boston and its neighbour share trees, Burlington is far away."""
    monkeypatch.setattr(pb, "FULL_SHARE", 1.0)
    boston = write_projection(con, tmp_path / "usbos.parquet", "USBOS", BOSTON, 3000)
    own = write_projection(con, tmp_path / "ussto-own.parquet", "USSTO", EASTON, 1500, spread=0.1, species=("Tilia cordata",))
    neighbour = tmp_path / "ussto.parquet"
    con.execute(
        f"COPY (SELECT * FROM read_parquet('{own}') UNION ALL "
        f"SELECT * REPLACE ('USSTO' AS city) FROM read_parquet('{boston}') WHERE hash(tree_id) % 5 = 0) "
        f"TO '{neighbour.as_posix()}' (FORMAT parquet)"
    )
    sources = {
        "USBOS": boston,
        "USSTO": neighbour.as_posix(),
        "USBTV": write_projection(con, tmp_path / "usbtv.parquet", "USBTV", BURLINGTON, 800, spread=0.05,
                                  species=("Ulmus americana", "Acer saccharum")),
    }
    out = tmp_path / "live"
    manifest, _ = publish(con, out, sources)
    return manifest, out, sources


def test_the_fingerprints_of_a_full_build_are_the_ones_read_from_the_projections(con, published):
    """Otherwise the run after every full one would find the whole world changed."""
    _, _, sources = published
    ordered = "SELECT * FROM state ORDER BY city, block"
    pb.load_rows(con, sources)
    pb.fingerprint_staged(con)
    staged = con.execute(ordered).fetchall()
    pb.fingerprint_sources(con, sources, set())
    assert staged and con.execute(ordered).fetchall() == staged


def test_projections_republished_with_the_same_trees_rebuild_nothing(con, tmp_path, published):
    live, live_out, sources = published
    again = {code: copy_of(con, path, tmp_path / f"{code}-again.parquet",
                           "* REPLACE (now() AS prediction_inputs_published_through)", "true ORDER BY hash(tree_id)")
             for code, path in sources.items()}
    manifest, report = publish(con, tmp_path / "next", again, live, live_out, {code: 2 for code in sources})
    assert report.facts["cities_read"] == 3 and report.facts["blocks_changed"] == report.facts["rows_read"] == 0
    assert pb.content_of(manifest) == pb.content_of(live)


@pytest.mark.parametrize("change", ["edited", "removed", "moved", "shared tree lost by its city", "blurb", "added"])
def test_an_incremental_run_publishes_what_a_full_one_would(con, tmp_path, published, change):
    live, live_out, sources = published
    code, select, where = {
        "edited": ("USBTV", "* REPLACE (CASE WHEN tree_id = 'usbtv-7' THEN 99 ELSE diameter_at_breast_height END "
                            "AS diameter_at_breast_height)", "true"),
        "removed": ("USBTV", "*", "tree_id NOT IN ('usbtv-0', 'usbtv-3')"),
        "moved": ("USBOS", "* REPLACE (CASE WHEN tree_id = 'usbos-500' THEN longitude + 0.09 ELSE longitude END AS longitude)",
                  "true"),
        "shared tree lost by its city": ("USBOS", "*", "hash(tree_id) % 10 <> 0"),
        "blurb": ("USBOS", "* REPLACE (CASE WHEN notable THEN 'Planted in 1925' END AS significance)", "true"),
        "added": ("USBTV", "* REPLACE (tree_id || CASE WHEN n = 1 THEN '-new' ELSE '' END AS tree_id)", "true"),
    }[change]
    source = sources[code]
    if change == "added":
        source = (tmp_path / "doubled.parquet").as_posix()
        con.execute(f"COPY (SELECT p.*, n FROM read_parquet('{sources[code]}') p, range(2) t(n)) TO '{source}' (FORMAT parquet)")
        select = select.replace("* REPLACE", "* EXCLUDE (n) REPLACE")
    edited = {**sources, code: copy_of(con, source, tmp_path / "edited.parquet", select, where)}
    manifest, report = publish(con, tmp_path / "next", edited, live, live_out, {code: 2})
    full, _ = publish(con, tmp_path / "full", edited)
    assert report.facts["cities_read"] == 1
    assert report.facts["blocks_rebuilt"] < len(full["blocks"])
    assert manifest["blocks"] == full["blocks"]
    assert notable_files(manifest) == notable_files(full)
    assert manifest["vocab"] == full["vocab"] and manifest["state"] == full["state"]
    assert manifest != live
    # Every file it names is one it wrote or one already published.
    assert all((tmp_path / "next" / name).exists() or (live_out / name).exists() for name in pb.referenced(manifest))


def test_a_city_that_joins_and_a_species_that_arrives_are_in_the_next_run(con, tmp_path, published):
    live, live_out, sources = published
    joined = {**sources, "USNEW": write_projection(con, tmp_path / "usnew.parquet", "USNEW", (-100.0, 40.0), 60,
                                                   species=("Ginkgo biloba",))}
    manifest, _ = publish(con, tmp_path / "next", joined, live, live_out)
    full, _ = publish(con, tmp_path / "full", joined)
    assert pb.content_of(manifest) == pb.content_of(full)


def test_a_species_no_tree_has_any_more_stays_in_the_vocabulary_until_a_full_rebuild(con, tmp_path, published):
    live, live_out, sources = published
    edited = {**sources, "USBTV": copy_of(con, sources["USBTV"], tmp_path / "edited.parquet",
                                          "* REPLACE ('Acer saccharum' AS species)")}
    manifest, _ = publish(con, tmp_path / "next", edited, live, live_out, {"USBTV": 2})
    full, _ = publish(con, tmp_path / "full", edited)
    assert manifest["blocks"] == full["blocks"]
    assert manifest["vocab"] == live["vocab"] != full["vocab"]


def test_a_run_that_would_load_most_of_the_world_is_left_to_a_full_one(con, tmp_path, published, monkeypatch):
    live, live_out, sources = published
    monkeypatch.setattr(pb, "FULL_SHARE", 0.5)
    edited = copy_of(con, sources["USBOS"], tmp_path / "edited.parquet", "* REPLACE (5.0 AS diameter_at_breast_height)")
    assert pb.build_changed(con, tmp_path / "next", {**sources, "USBOS": edited}, {"USBOS": 2, "USSTO": 1, "USBTV": 1}, live,
                            lambda name: (live_out / name).as_posix(), None, None, pb.Report()) is None


def test_a_full_rebuild_counts_the_repeats_an_incremental_one_cannot_see(con, tmp_path):
    boston = write_projection(con, tmp_path / "usbos.parquet", "USBOS", BOSTON, 50, spread=0.01)
    far = copy_of(con, boston, tmp_path / "ussto.parquet", "* REPLACE ('USSTO' AS city, latitude + 1 AS latitude)",
                  "tree_id = 'usbos-1'")
    near = copy_of(con, boston, tmp_path / "usbtv.parquet", "* REPLACE ('USBTV' AS city)", "tree_id = 'usbos-2'")
    pb.load_rows(con, {"USBOS": boston, "USSTO": far, "USBTV": near})
    assert pb.build_world(con) == 1


def test_when_a_run_rebuilds_everything(world):
    manifest = {**world[0], "state": "state-0123456789abcdef.parquet"}
    at = datetime.fromisoformat(AT)
    assert pb.full_reason(manifest, at + timedelta(days=1)) is None
    assert pb.full_reason(None, at)
    assert pb.full_reason({k: v for k, v in manifest.items() if k not in ("state", "build")}, at)
    assert pb.full_reason({**manifest, "build": {**manifest["build"], "version": "another"}}, at)
    assert pb.full_reason(manifest, at + pb.FULL_EVERY + timedelta(hours=1))


def test_the_fingerprints_are_kept_while_a_manifest_names_them(world):
    manifest = {**world[0], "state": "state-0123456789abcdef.parquet"}
    now = datetime(2026, 11, 9, 6, tzinfo=timezone.utc)
    old = {"generation": 1, "modified": now - timedelta(days=pb.RETAIN_DAYS + 1)}
    listed = {f"{pb.PREFIX}/{name}": old for name in (manifest["state"], "state-ffffffffffffffff.parquet")}
    assert pb.stale_objects(listed, pb.referenced(manifest), now) == [f"{pb.PREFIX}/state-ffffffffffffffff.parquet"]


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------


def test_a_candidate_that_loses_a_quarter_of_the_published_trees_is_refused(world):
    manifest, _, _ = world
    live = {**manifest, "trees": int(manifest["trees"] / 0.74)}
    with pytest.raises(PublishError, match="under 75%"):
        pb.validate(manifest, live)
    pb.validate(manifest, live, force=True)
    # A shrink inside the ratio is a day's churn.
    pb.validate(manifest, {**manifest, "trees": int(manifest["trees"] / 0.8)})


def test_a_published_city_missing_from_the_candidate_is_refused(world):
    manifest, _, _ = world
    live = {**manifest, "cities": [*manifest["cities"], {"code": "USSTO", "trees": 1, "blocks": 1}]}
    with pytest.raises(PublishError, match="USSTO"):
        pb.validate(manifest, live)


def test_a_manifest_that_does_not_add_up_is_refused(world):
    manifest, _, _ = world
    with pytest.raises(PublishError, match="add up"):
        pb.validate({**manifest, "trees": manifest["trees"] + 1}, None)
    with pytest.raises(PublishError, match="no blocks"):
        pb.validate({**manifest, "blocks": []}, None)
    doubled = {**manifest, "blocks": [*manifest["blocks"], manifest["blocks"][0]]}
    with pytest.raises(PublishError, match="twice"):
        pb.validate(doubled, None)


def test_rows_of_a_city_the_registry_does_not_list_fail_the_run(con, tmp_path):
    stray = write_projection(con, tmp_path / "xxabc.parquet", "XXABC", BOSTON, 5, spread=0.01)
    pb.load_rows(con, {"XXABC": stray})
    pb.build_world(con)
    blocks, vocab, notable = pb.write_files(con, tmp_path / "out")
    with pytest.raises(PublishError, match="XXABC"):
        pb.build_manifest(CITIES, blocks, vocab, notable, {}, AT)


def test_an_unchanged_world_is_not_a_new_manifest(world):
    manifest, _, _ = world
    later = {**manifest, "generated_at": "2026-11-10T06:00:00+00:00",
             "cities": [{**c, "generation": 99} for c in manifest["cities"]]}
    assert pb.content_of(later) == pb.content_of(manifest)
    assert pb.content_of({**manifest, "trees": 1}) != pb.content_of(manifest)


def test_only_files_no_manifest_names_and_older_than_the_retention_are_deleted(world):
    manifest, _, _ = world
    now = datetime(2026, 11, 9, 6, tzinfo=timezone.utc)
    old = now - timedelta(days=pb.RETAIN_DAYS + 1)
    kept_name = pb.block_name(manifest["blocks"][0][0], manifest["blocks"][0][2])
    listed = {
        f"{pb.PREFIX}/{kept_name}": {"generation": 1, "modified": old},
        f"{pb.PREFIX}/{manifest['vocab']}": {"generation": 2, "modified": old},
        **{f"{pb.PREFIX}/{name}": {"generation": 8, "modified": old} for name in notable_files(manifest).values()},
        f"{pb.PREFIX}/notable-usbos-3333333333333333.parquet": {"generation": 9, "modified": old},
        f"{pb.PREFIX}/notable-3333333333333333.parquet": {"generation": 10, "modified": old},
        f"{pb.PREFIX}/blocks/1-0000000000000000.parquet": {"generation": 3, "modified": old},
        f"{pb.PREFIX}/blocks/2-1111111111111111.parquet": {"generation": 4, "modified": now - timedelta(hours=5)},
        f"{pb.PREFIX}/vocab-2222222222222222.parquet": {"generation": 5, "modified": old},
        f"{pb.PREFIX}/manifest.json": {"generation": 6, "modified": old},
        f"{pb.PREFIX}/notes.txt": {"generation": 7, "modified": old},
    }
    assert pb.stale_objects(listed, pb.referenced(manifest), now) == [
        f"{pb.PREFIX}/blocks/1-0000000000000000.parquet",
        f"{pb.PREFIX}/notable-3333333333333333.parquet",
        f"{pb.PREFIX}/notable-usbos-3333333333333333.parquet",
        f"{pb.PREFIX}/vocab-2222222222222222.parquet",
    ]
    # The manifest being replaced keeps its files too: a tab that opened on it is still reading them.
    previous = {"blocks": [[1, 5, "0000000000000000", [0, 5]]], "vocab": "vocab-2222222222222222.parquet",
                "cities": [{"code": "USBOS", "notable": "notable-usbos-3333333333333333.parquet"}],
                # The manifest of 2026-11-16 named one world-wide file at the top level.
                "notable": "notable-3333333333333333.parquet"}
    assert pb.stale_objects(listed, pb.referenced(manifest) | pb.referenced(previous), now) == []
    # A manifest from before any notable file names none.
    before = {"blocks": previous["blocks"], "vocab": previous["vocab"], "cities": [{"code": "USBOS"}]}
    assert pb.referenced(before) == {"blocks/1-0000000000000000.parquet", "vocab-2222222222222222.parquet"}
    assert pb.referenced(None) == set()


# ---------------------------------------------------------------------------
# The contract with the map, and the job
# ---------------------------------------------------------------------------


def frontend(path: str) -> str:
    return (REPO / "src" / "src" / path).read_text(encoding="utf-8")


def test_the_blocks_carry_every_column_the_worker_reads():
    """The worker reads its columns by name, so a column the blocks add is
    harmless to a map that does not read it yet, and one they drop breaks
    every open tab. The blocks gain a column before the worker reads it, and
    lose one only once no released map reads it."""
    source = frontend("workers/cityTables.ts")
    listed = re.search(r"export const WORLD_BLOCK_COLUMNS = \[(.*?)\] as const", source, re.S).group(1)
    published = {name for name, _ in pb.COLUMNS}
    assert set(re.findall(r"'([a-z_]+)'", listed)) <= published
    kinds = re.search(r"export const VOCAB_KINDS[^=]*= \{(.*?)\n\}", source, re.S).group(1)
    assert set(re.findall(r": '([a-z_]+)'", kinds)) <= set(pb.VOCAB_COLUMNS)


def test_the_block_grid_is_the_maps_chunk_grid():
    assert f"export const BLOCK_ZOOM = {pb.BLOCK_ZOOM}" in frontend("workers/worldBlocks.ts")
    assert f"export const CHUNK_ZOOM = {pb.BLOCK_ZOOM}" in frontend("workers/cityPoints.ts")
    assert f"export const WORLD_MANIFEST_FORMAT = {pb.FORMAT}" in frontend("workers/worldBlocks.ts")
    assert f"export const TILE_INDEX_ZOOM = {pb.INDEX_ZOOM}" in frontend("workers/cityTables.ts")
    # Where the map looks for the manifest is where the job writes it.
    assert pb.PREFIX.endswith("/world/v1") and "/world/v1`" in frontend("workers/parquetUrls.ts")


def test_the_tile_of_a_point_matches_the_maps(con):
    for lon, lat in [BOSTON, BURLINGTON, (-122.4194, 37.7749), (144.9631, -37.8136), (-58.3816, -34.6037), (139.69, 35.68)]:
        for zoom in (pb.BLOCK_ZOOM, 14, pb.INDEX_ZOOM):
            x, y = pb.tile_sql(str(lon), str(lat), zoom)
            assert con.execute(f"SELECT {x}, {y}").fetchone() == tile(lon, lat, zoom)


def test_the_job_runs_in_the_cores_tick_every_day():
    """The projections are each city's own job's, on its own cron; the blocks
    take whatever is published, once a day after the rollup, whatever moved."""
    config = tomllib.loads((DATA / "trilogy.toml").read_text(encoding="utf-8"))
    jobs = {job["key"]: job for job in config["cloud"]["job"]}
    job = jobs["publish-world-blocks"]
    assert job["operation"] == "run"
    assert job["entrypoint"] == "world_tree_blocks.preql"
    assert job["schedule"] == jobs["publish-full"]["schedule"], "one cron, so the platform orders one tick"
    edge = config["dependencies"][job["entrypoint"]]
    assert jobs["publish-full"]["entrypoint"] in edge["after"]
    assert edge["when"] == "always", "a day the rollup did not move must still cut the blocks and clean up"
    statements = (DATA / job["entrypoint"]).read_text(encoding="utf-8")
    assert re.search(r"^call `\./world/publish_blocks\.py`;", statements, re.M)
    assert (DATA / "world" / "publish_blocks.py").exists()


# ---------------------------------------------------------------------------
# A city republished while the run reads
# ---------------------------------------------------------------------------


class Gone(Exception):
    """Stands in for DuckDB's HTTP 404 on a pinned generation the bucket no longer holds."""


def test_a_projection_replaced_during_the_run_is_read_at_its_live_generation(con, tmp_path, monkeypatch):
    live = write_projection(con, tmp_path / "usbtv.parquet", "USBTV", BURLINGTON, 80, spread=0.05)
    load_source = pb.load_source

    def flaky(con, code, source):
        if source == "listed":
            raise Gone()
        load_source(con, code, source)

    monkeypatch.setattr(pb, "load_source", flaky)
    monkeypatch.setattr(pb, "gone", lambda exc: isinstance(exc, Gone))
    asked = []
    read = pb.load_rows(con, {"USBTV": "listed"}, repin=lambda code: asked.append(code) or live)
    assert asked == ["USBTV"] and read == {"USBTV": 80}


def test_a_read_that_fails_part_way_leaves_no_rows_behind(con, tmp_path, monkeypatch):
    """The first attempt inserted its rows, then lost the file: the retry must not count them twice."""
    source = write_projection(con, tmp_path / "usbos.parquet", "USBOS", BOSTON, 50)
    load_source = pb.load_source
    calls = []

    def half_then_gone(con, code, src):
        load_source(con, code, src)
        calls.append(src)
        if len(calls) == 1:
            raise Gone()

    monkeypatch.setattr(pb, "load_source", half_then_gone)
    monkeypatch.setattr(pb, "gone", lambda exc: isinstance(exc, Gone))
    read = pb.load_rows(con, {"USBOS": source}, repin=lambda code: source)
    assert read == {"USBOS": 50}
    assert con.execute("SELECT count(*) FROM staged").fetchone()[0] == 50


def test_only_a_missing_generation_is_reread_and_not_forever(con, tmp_path, monkeypatch):
    broken = write_projection(con, tmp_path / "broken.parquet", "USBOS", BOSTON, 5, drop=("species",))
    asked = []
    with pytest.raises(PublishError, match="lacks"):  # any other failure fails the run as before
        pb.load_rows(con, {"USBOS": broken}, repin=lambda code: asked.append(code) or broken)
    assert asked == []

    monkeypatch.setattr(pb, "load_source", lambda con, code, source: (_ for _ in ()).throw(Gone()))
    monkeypatch.setattr(pb, "gone", lambda exc: isinstance(exc, Gone))
    with pytest.raises(Gone):
        pb.load_rows(con, {"USBOS": "listed"}, repin=lambda code: asked.append(code) or "listed")
    assert len(asked) == pb.REPIN_ATTEMPTS


def test_a_404_is_gone_and_other_http_errors_are_not():
    assert pb.gone(duckdb.HTTPException("HTTP GET error on 'x?generation=1' (HTTP 404 Not Found)"))
    assert not pb.gone(duckdb.HTTPException("HTTP GET error on 'x' (HTTP 503 Service Unavailable)"))
    assert not pb.gone(duckdb.IOException("No files found that match the pattern"))
