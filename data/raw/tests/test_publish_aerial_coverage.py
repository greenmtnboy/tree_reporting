"""The aerial coverage publisher, offline: folding run inventories, joining
them to the staged predictions and the reviewed export on (run, imagery
version), the fallback for a key no inventory names, the GeoJSON, and the
guards. The network side (listing, signed upload) is exercised by a dry run.
"""

from __future__ import annotations

import sys
import tomllib
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

RAW = Path(__file__).resolve().parents[1]
DATA = RAW.parent
REPO = DATA.parent
sys.path.insert(0, str(DATA / "world"))
sys.path.insert(0, str(DATA / "website"))

import publish_aerial_coverage as pac  # noqa: E402
from publish_homepage import PublishError  # noqa: E402

RUN_A = "sf-boston-nyc-fairfax-dc-swin-small-auto-curated-ft-v3"
RUN_B = "swin-small-expanded-ft-v7"
AT = "2026-12-18T07:30:00+00:00"

# What run_inventory.inventory_schema writes; the publisher must read it.
INVENTORY_SCHEMA = pa.schema([
    ("run_id", pa.string()), ("city", pa.string()), ("imagery_version", pa.string()),
    ("provider", pa.string()), ("imagery_year", pa.int32()),
    ("acquisition_start", pa.date32()), ("acquisition_end", pa.date32()),
    ("source_item_ids", pa.list_(pa.string())),
    ("source_resolution_cm_min", pa.float64()), ("source_resolution_cm_max", pa.float64()),
    ("model_resolution_cm", pa.float64()), ("model_release_sha256", pa.string()),
    ("tiles", pa.int32()),
    ("west", pa.float64()), ("south", pa.float64()), ("east", pa.float64()), ("north", pa.float64()),
    ("attribution", pa.string()), ("licence", pa.string()),
    ("run_name", pa.string()), ("inventoried_at", pa.timestamp("s", tz="UTC")),
])


def staged(path: Path, rows: list[tuple[str, str, str, float, float]]) -> str:
    """A staged prediction tile: (city, run, version, lat, lon) rows."""
    table = pa.table({
        "tree_id": [f"pred-{k}" for k in range(len(rows))],
        "city": [r[0] for r in rows],
        "latitude": [r[3] for r in rows],
        "longitude": [r[4] for r in rows],
        "run_id": [r[1] for r in rows],
        "imagery_version": [r[2] for r in rows],
    })
    pq.write_table(table, path)
    return path.as_posix()


def inventory(path: Path, rows: list[dict]) -> str:
    base = {
        "city": "USWAS", "provider": "naip", "imagery_year": 2023,
        "acquisition_start": date(2023, 9, 1), "acquisition_end": date(2023, 9, 1),
        "source_item_ids": ["md_m_3807708_se_18_030_20230901_20231018"],
        "source_resolution_cm_min": 30.0, "source_resolution_cm_max": 30.0, "model_resolution_cm": 30.0,
        "model_release_sha256": None, "tiles": 4,
        "west": -77.07, "south": 38.87, "east": -77.0, "north": 38.94,
        "attribution": "USDA", "licence": "Public domain", "run_name": "uswas-v3",
        "inventoried_at": datetime(2026, 12, 18, tzinfo=timezone.utc),
    }
    pq.write_table(pa.Table.from_pylist([{**base, **r} for r in rows], schema=INVENTORY_SCHEMA), path)
    return path.as_posix()


@pytest.fixture
def con():
    connection = pac.register(duckdb.connect())
    yield connection
    connection.close()


def build(con, tiles, inventories, reviewed=()):
    pac.load_detections(con, tiles, list(reviewed))
    pac.load_inventories(con, inventories)
    pac.build_coverage(con, AT)
    return {
        (r[0], r[1], r[2]): dict(zip([d[0] for d in con.description][3:], r[3:]))
        for r in con.execute("select label_status, run_id, imagery_version, * exclude "
                             "(label_status, run_id, imagery_version) from coverage").fetchall()
    }


def test_a_key_joins_its_inventory_and_counts_its_staged_trees(tmp_path, con):
    tiles = [
        staged(tmp_path / "a.parquet", [("USWAS", RUN_A, "naip2023-aaaaaaaaaaaa", 38.9, -77.03)] * 3),
        staged(tmp_path / "b.parquet", [("USWAS", RUN_A, "naip2023-aaaaaaaaaaaa", 38.91, -77.02)]),
    ]
    inv = [inventory(tmp_path / "i.parquet", [{"run_id": RUN_A, "imagery_version": "naip2023-aaaaaaaaaaaa"}])]
    rows = build(con, tiles, inv)
    row = rows[("predicted", RUN_A, "naip2023-aaaaaaaaaaaa")]
    assert row["trees"] == 4
    assert row["provider"] == "naip" and row["imagery_year"] == 2023
    assert row["source_resolution_cm_min"] == 30.0 and row["model_resolution_cm"] == 30.0
    assert row["bounds_source"] == "imagery_tiles"
    # The box is the imagery tiles', not the detections'.
    assert (row["west"], row["north"]) == (-77.07, 38.94)
    assert row["detection_west"] == pytest.approx(-77.03)
    assert row["model_code"] == pac.model_code(RUN_A)
    assert row["cities"] == ["USWAS"]


def test_two_run_directories_over_one_mosaic_fold_into_one_row(tmp_path, con):
    """A county predicted in batches: one model, one mosaic, two run directories."""
    key = {"run_id": RUN_A, "imagery_version": "naip2021-bbbbbbbbbbbb"}
    inv = [
        inventory(tmp_path / "1.parquet", [{**key, "tiles": 2, "west": -77.2, "east": -77.1, "run_name": "dc1",
                                            "acquisition_start": date(2021, 6, 1), "acquisition_end": date(2021, 6, 1)}]),
        inventory(tmp_path / "2.parquet", [{**key, "tiles": 3, "west": -77.1, "east": -77.0, "run_name": "dc2",
                                            "acquisition_start": date(2021, 6, 1), "acquisition_end": date(2021, 7, 2),
                                            "source_resolution_cm_max": 60.0}]),
    ]
    tiles = [staged(tmp_path / "t.parquet", [("USWAS", RUN_A, "naip2021-bbbbbbbbbbbb", 38.9, -77.1)])]
    row = build(con, tiles, inv)[("predicted", RUN_A, "naip2021-bbbbbbbbbbbb")]
    assert row["plan_tiles"] == 5
    assert (row["west"], row["east"]) == (-77.2, -77.0)
    assert row["acquisition_end"] == date(2021, 7, 2)
    assert row["source_resolution_cm_max"] == 60.0
    assert row["run_names"] == ["dc1", "dc2"]


def test_a_key_no_inventory_names_publishes_from_its_version_and_detections(tmp_path, con):
    tiles = [staged(tmp_path / "t.parquet", [("NLAMS", RUN_B, "pdok2025-cccccccccccc", 52.37, 4.89),
                                             ("NLAMS", RUN_B, "pdok2025-cccccccccccc", 52.38, 4.90)])]
    row = build(con, tiles, [])[("predicted", RUN_B, "pdok2025-cccccccccccc")]
    assert row["provider"] == "pdok" and row["imagery_year"] == 2025
    assert row["bounds_source"] == "detections"
    assert (row["west"], row["south"], row["east"], row["north"]) == pytest.approx((4.89, 52.37, 4.90, 52.38))
    assert row["source_item_ids"] is None and row["source_resolution_cm_min"] is None


def test_an_inventory_without_staged_trees_is_not_coverage(tmp_path, con):
    """A run a later one replaced everywhere: its inventory stays in staging, its trees do not."""
    tiles = [staged(tmp_path / "t.parquet", [("USWAS", RUN_A, "naip2023-aaaaaaaaaaaa", 38.9, -77.03)])]
    inv = [inventory(tmp_path / "i.parquet", [{"run_id": RUN_A, "imagery_version": "naip2023-aaaaaaaaaaaa"},
                                              {"run_id": "old-run", "imagery_version": "naip2021-dddddddddddd"}])]
    assert set(build(con, tiles, inv)) == {("predicted", RUN_A, "naip2023-aaaaaaaaaaaa")}


def test_reviewed_detections_are_their_own_label_status(tmp_path, con):
    tiles = [staged(tmp_path / "t.parquet", [("USBOS", RUN_A, "naip2023-eeeeeeeeeeee", 42.36, -71.06)])]
    reviewed = [
        {"city": "USBOS", "runId": RUN_A, "imageryVersion": "naip2023-eeeeeeeeeeee", "latitude": 42.36,
         "longitude": -71.06, "acquisitionDate": "2023-07-07"},
        {"city": "USBOS", "runId": RUN_A, "imageryVersion": "naip2023-eeeeeeeeeeee", "latitude": 42.37,
         "longitude": -71.05, "acquisitionDate": "2023-07-07"},
        # A detection folded into another tree is not a second tree.
        {"city": "USBOS", "runId": RUN_A, "imageryVersion": "naip2023-eeeeeeeeeeee", "latitude": 42.37,
         "longitude": -71.05, "duplicateOfTreeId": "sat-1"},
    ]
    rows = build(con, tiles, [], reviewed)
    row = rows[("reviewed", RUN_A, "naip2023-eeeeeeeeeeee")]
    assert row["trees"] == 2
    assert row["acquisition_start"] == date(2023, 7, 7)
    assert rows[("predicted", RUN_A, "naip2023-eeeeeeeeeeee")]["trees"] == 1


def test_geojson_is_one_closed_box_per_row(tmp_path, con):
    tiles = [staged(tmp_path / "t.parquet", [("USWAS", RUN_A, "naip2023-aaaaaaaaaaaa", 38.9, -77.03)])]
    build(con, tiles, [inventory(tmp_path / "i.parquet", [{"run_id": RUN_A, "imagery_version": "naip2023-aaaaaaaaaaaa"}])])
    doc = pac.geojson(con)
    assert doc["type"] == "FeatureCollection" and len(doc["features"]) == 1
    feature = doc["features"][0]
    ring = feature["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1] and len(ring) == 5
    assert feature["bbox"] == [-77.07, 38.87, -77.0, 38.94]
    props = feature["properties"]
    assert props["labelStatus"] == "predicted" and props["provider"] == "naip"
    assert props["acquisitionStart"] == "2023-09-01" and props["sourceResolutionCmMax"] == 30.0


def test_the_guards(tmp_path, con):
    with pytest.raises(PublishError, match="no rows"):
        pac.validate({"rows": 0, "trees": 0, "invalid": 0}, None)
    with pytest.raises(PublishError, match="no provider"):
        pac.validate({"rows": 1, "trees": 1, "invalid": 1}, None)
    with pytest.raises(PublishError, match="under 75%"):
        pac.validate({"rows": 1, "trees": 70, "invalid": 0}, 100)
    pac.validate({"rows": 1, "trees": 70, "invalid": 0}, 100, force=True)
    pac.validate({"rows": 1, "trees": 80, "invalid": 0}, 100)


def test_an_unparseable_version_is_refused(tmp_path, con):
    tiles = [staged(tmp_path / "t.parquet", [("USWAS", RUN_A, "mystery", 38.9, -77.03)])]
    build(con, tiles, [])
    assert pac.summary(con)["invalid"] == 1


def test_model_code_is_the_prediction_ids():
    """The code a prediction id carries (bulk_predict.model_code), so a reader can match ids to rows."""
    assert pac.model_code("sf-boston-nyc-fairfax-dc-swin-small-auto-curated-ft-v3") == \
        __import__("hashlib").sha1(b"sf-boston-nyc-fairfax-dc-swin-small-auto-curated-ft-v3").hexdigest()[:4]


def test_staged_inputs_pick_tiles_and_inventories():
    listing = {
        "duckdb/staging/z11_1050_672_predicted_staging.parquet": 1,
        "duckdb/staging/usbos_osm_staging.parquet": 2,
        "duckdb/staging/imagery_inventory/uswas-v3.parquet": 3,
        "duckdb/staging/imagery_inventory/notes.txt": 4,
    }
    tiles, inventories = pac.staged_inputs(listing)
    assert pac.reviewed_input(listing) is None
    assert pac.reviewed_input({pac.REVIEWED_OBJECT: 7}).endswith(f"/{pac.REVIEWED_OBJECT}?generation=7")
    assert tiles == [f"{pac.PUBLIC_HOST}/{pac.STAGING_BUCKET}/duckdb/staging/z11_1050_672_predicted_staging.parquet?generation=1"]
    assert inventories == [f"{pac.PUBLIC_HOST}/{pac.STAGING_BUCKET}/duckdb/staging/imagery_inventory/uswas-v3.parquet?generation=3"]


def test_the_inventory_prefix_is_the_one_bulk_predict_uploads_to():
    source = (REPO / "imagery_model" / "src" / "tree_predictions" / "run_inventory.py").read_text(encoding="utf-8")
    assert 'INVENTORY_PREFIX = "imagery_inventory"' in source
    assert pac.INVENTORY_PREFIX == pac.STAGING_PREFIX + "imagery_inventory/"


def test_the_job():
    config = tomllib.loads((DATA / "trilogy.toml").read_text(encoding="utf-8"))
    job = {j["key"]: j for j in config["cloud"]["job"]}["publish-aerial-coverage"]
    assert job["operation"] == "run" and job.get("schedule")
    assert job["entrypoint"] == "world_aerial_coverage.preql"
    assert "./world/publish_aerial_coverage.py" in (DATA / job["entrypoint"]).read_text(encoding="utf-8")


def test_the_inputs_key_moves_with_any_input_generation_or_the_output_version():
    urls = ["https://x/a.parquet?generation=1", "https://x/b.parquet?generation=2"]
    key = pac.inputs_key(urls)
    assert pac.inputs_key(list(reversed(urls))) == key  # order does not matter
    assert pac.inputs_key(["https://x/a.parquet?generation=3", urls[1]]) != key  # a re-upload
    assert pac.inputs_key(urls[:1]) != key  # a tile withdrawn
    assert pac.inputs_key([*urls, "https://x/c.parquet?generation=1"]) != key  # a new run
    assert pac.inputs_key(urls, pac.OUTPUT_VERSION + 1) != key  # the published rows changed meaning


def test_the_inputs_key_is_not_the_code():
    """A refactor that publishes the same rows does not republish them, and a
    checkout's line endings do not change the key."""
    assert not hasattr(pac, "code_digest")
    assert "__file__" not in __import__("inspect").getsource(pac.inputs_key)


def test_the_published_files_carry_their_inputs_key(tmp_path, con):
    tiles = [staged(tmp_path / "t.parquet", [("USWAS", RUN_A, "naip2023-aaaaaaaaaaaa", 38.9, -77.03)])]
    build(con, tiles, [])
    path = (tmp_path / "out.parquet").as_posix()
    con.execute(f"copy coverage to '{path}' (format parquet, kv_metadata {{{pac.INPUTS_KEY}: 'k1'}})")
    assert pac.parquet_key(con, path) == "k1"
    assert pac.geojson(con, "k1")[pac.INPUTS_KEY] == "k1"
    unkeyed = (tmp_path / "old.parquet").as_posix()
    con.execute(f"copy coverage to '{unkeyed}' (format parquet)")
    assert pac.parquet_key(con, unkeyed) is None


def test_a_run_rebuilds_unless_both_live_files_carry_its_key():
    live = {"parquet_key": "k1", "geojson_key": "k1"}
    assert pac.unchanged(live, "k1")
    assert not pac.unchanged(live, "k2")
    # The GeoJSON upload failed after the parquet's: publish both again.
    assert not pac.unchanged({"parquet_key": "k1", "geojson_key": "k0"}, "k1")
    assert not pac.unchanged({"parquet_key": None, "geojson_key": None}, "k1")


def test_an_unchanged_run_reads_no_rows(monkeypatch):
    listings = {
        pac.STAGING_BUCKET: {"duckdb/staging/z11_1_2_predicted_staging.parquet": 5},
        pac.REVIEWED_BUCKET: {pac.REVIEWED_OBJECT: 9},
    }
    monkeypatch.setattr(pac, "list_public", lambda bucket, prefix: listings.get(bucket, {}))
    monkeypatch.setattr(pac, "connect", lambda workdir: pac.register(duckdb.connect()))
    tiles, _ = pac.staged_inputs(listings[pac.STAGING_BUCKET])
    key = pac.inputs_key([*tiles, pac.reviewed_input(listings[pac.REVIEWED_BUCKET])])
    monkeypatch.setattr(pac, "live_state", lambda con: {"parquet_key": key, "geojson_key": key, "trees": 1,
                                                       "parquet_generation": 1, "geojson_generation": 1})

    def refuse(*args, **kwargs):
        raise AssertionError("an unchanged run must not read inputs")

    monkeypatch.setattr(pac, "load_detections", refuse)
    monkeypatch.setattr(pac, "read_reviewed", refuse)
    assert pac.main(["--dry-run"]) == 0
    with pytest.raises(AssertionError, match="must not read"):
        pac.main(["--dry-run", "--rebuild"])
