import json
import math
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from tree_predictions import bulk_predict
from tree_predictions.bulk_predict import (
    STAGED_COLUMNS,
    dilate,
    prediction_id,
    tile_centre,
    tile_index,
    utm_epsg,
)
from tree_predictions.point_predict import grid_tile_origin
from tree_predictions.tile_store import TileStore, detection_table, write_part


def tile_records(out: Path) -> dict:
    """The run's records as every later step reads them, by plan tile."""
    return dict(TileStore(out / "tiles").records())


def test_refresh_imagery_is_explicit_and_resumable(tmp_path):
    from tree_predictions.point_predict import IMAGERY_CACHE_VERSION

    pending = lambda **flags: bulk_predict.prediction_pending(TileStore(tmp_path), (1, 2), **flags)  # noqa: E731
    as_json = lambda record: (tmp_path / "1_2.json").write_text(json.dumps(record))  # noqa: E731
    as_part = lambda record: write_part(tmp_path, {(1, 2): record})  # noqa: E731
    assert pending()
    for write in (as_json, as_part):  # a JSON record of an older run, then parts, which win over it
        write({"status": "ok"})
        assert not pending(retry_errors=True)
        assert pending(refresh_imagery=True)
        for status in ("ok", "skipped"):
            write({"status": status, "imageryCacheVersion": IMAGERY_CACHE_VERSION})
            assert not pending(refresh_imagery=True)
        write({"status": "error"})
        assert not pending()
        assert pending(retry_errors=True)
        assert pending(refresh_imagery=True)


def test_targeted_refresh_restricts_to_known_plan_tiles(tmp_path):
    tiles = [{"i": 1, "j": 2}, {"i": 3, "j": 4}]
    path = tmp_path / "selection.json"
    path.write_text('["3_4", "3_4"]')
    assert bulk_predict.selected_tiles(tiles, str(path)) == [tiles[1]]
    assert bulk_predict.selected_tiles(tiles, None) == tiles
    path.write_text('["99_99"]')
    with pytest.raises(ValueError, match="absent from plan"):
        bulk_predict.selected_tiles(tiles, str(path))
    path.write_text('{}')
    with pytest.raises(ValueError, match="JSON array"):
        bulk_predict.selected_tiles(tiles, str(path))


def test_a_failed_lookup_is_the_network_not_the_tile():
    # What pystac-client raised for 120 Boston tiles the minute after the machine woke.
    lookup = Exception("HTTPSConnectionPool(host='planetarycomputer.microsoft.com', port=443): Max retries "
                       "exceeded with url: /api/stac/v1 (Caused by NameResolutionError(\"Failed to resolve "
                       "'planetarycomputer.microsoft.com' ([Errno 11001] getaddrinfo failed)\"))")
    assert bulk_predict.network_failure(lookup)
    assert bulk_predict.network_failure(Exception("CURL error: Timeout was reached"))
    try:
        try:
            raise TimeoutError("read")
        except TimeoutError as cause:
            raise RuntimeError("tile failed") from cause
    except RuntimeError as wrapped:
        assert bulk_predict.network_failure(wrapped)
    assert not bulk_predict.network_failure(ValueError("no NAIP item covers 42.3,-71.1"))


def _plan(out: Path, tiles: int) -> None:
    (out / "plan.json").write_text(json.dumps({
        "city": "USBOS", "run": "run-v13", "runThreshold": 0.35, "epsg": 26919,
        "tiles": [{"i": i, "j": 1, "lat": 42.35, "lon": -71.08} for i in range(tiles)],
    }))


def _fake_predict(monkeypatch, outcomes):
    from tree_predictions import point_predict

    class Predictor:
        config = {"imagery": {}}

        def __init__(self, *args):
            pass

    calls = []

    def predict_tile(*args, **kwargs):
        calls.append(args[1:3])
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return {"bundle": bundle()}

    monkeypatch.setattr(point_predict, "Predictor", Predictor)
    monkeypatch.setattr(point_predict, "predict_tile", predict_tile)
    monkeypatch.setattr(bulk_predict, "city_boxes", lambda: ({}, {}))
    return calls


def test_profile_counts_only_successes_for_throughput_and_handles_resume(tmp_path, monkeypatch, capsys):
    _plan(tmp_path, 2)
    _fake_predict(monkeypatch, [None, ValueError("bad chip")])
    cmd = ["predict", "--out", str(tmp_path)]

    def run():
        assert bulk_predict.main([*cmd, "--profile"]) == 0
        return json.loads(capsys.readouterr().err.split("predict profile ")[1])

    profile = run()
    assert profile["tiles"] == {"ok": 1, "error": 1}
    assert profile["elapsed_s"] >= profile["loop_s"] > 0
    assert profile["tiles_per_s"] == 1 / profile["elapsed_s"]
    assert profile["loop_tiles_per_s"] == 1 / profile["loop_s"]
    assert profile["gpu_3d_pct"] is None and profile["min_local_headroom_mib"] is None
    assert profile["stage_s"].keys() == {"records", "write"}
    assert len(tile_records(tmp_path)) == 2
    empty = run()
    assert empty["tiles"] == {} and empty["loop_tiles_per_s"] == 0
    assert bulk_predict.main(cmd) == 0
    assert "predict profile" not in capsys.readouterr().err


def test_predict_waits_out_a_network_failure_and_predicts_the_same_tile(tmp_path, monkeypatch):
    _plan(tmp_path, 1)
    calls = _fake_predict(monkeypatch, [OSError("getaddrinfo failed"), None])
    sleeps = []
    monkeypatch.setattr(bulk_predict.time, "sleep", sleeps.append)
    assert bulk_predict.main(["predict", "--out", str(tmp_path)]) == 0
    assert len(calls) == 2 and sleeps == [bulk_predict.NETWORK_RETRY_S]
    record = tile_records(tmp_path)[(0, 1)]
    assert record["status"] == "ok" and record["context"] is True


@pytest.mark.parametrize("message", [
    "Request rate limited or blocked. Slow down, or contact planetarycomputer@microsoft.com",
    "HREF: 'https://planetarycomputer.microsoft.com/api/stac/v1/' does not resolve to a STAC object",
])
def test_predict_waits_out_a_throttled_imagery_service(tmp_path, monkeypatch, message):
    _plan(tmp_path, 1)
    calls = _fake_predict(monkeypatch, [RuntimeError(message), None])
    sleeps = []
    monkeypatch.setattr(bulk_predict.time, "sleep", sleeps.append)
    assert bulk_predict.main(["predict", "--out", str(tmp_path)]) == 0
    assert len(calls) == 2 and sleeps == [bulk_predict.NETWORK_RETRY_S]
    assert tile_records(tmp_path)[(0, 1)]["status"] == "ok"


def test_predict_ends_the_batch_without_records_when_the_network_outlasts_it(tmp_path, monkeypatch):
    _plan(tmp_path, 2)
    _fake_predict(monkeypatch, [OSError("getaddrinfo failed")])
    monkeypatch.setattr(bulk_predict.time, "sleep", lambda s: pytest.fail("slept past the deadline"))
    assert bulk_predict.main(["predict", "--out", str(tmp_path), "--max-minutes", "0.1"]) == 0
    assert not list((tmp_path / "tiles").iterdir())


def test_predict_records_a_tile_that_fails_on_its_own(tmp_path, monkeypatch):
    _plan(tmp_path, 1)
    _fake_predict(monkeypatch, [ValueError("bad chip")])
    assert bulk_predict.main(["predict", "--out", str(tmp_path)]) == 0
    record = tile_records(tmp_path)[(0, 1)]
    assert record == {"status": "error", "error": "ValueError: bad chip"}


def bundle(tile="USBOS-naip2023-abc-p1", chip="p1", predictions=(), run="run-v13", city="USBOS"):
    return {
        "tileId": tile, "chipId": chip, "city": city, "imageryVersion": "naip2023-abc",
        "predictionLayer": {"runId": run, "predictions": list(predictions)},
    }


def prediction(pid, lat, lon, score, genus="Acer", species="Acer rubrum", crown=5.0, method="model_crown_head",
               species_conf=0.9, genus_conf=0.95):
    return {
        "predictionId": pid, "latitude": lat, "longitude": lon, "centerConfidence": score,
        "genus": genus, "species": species, "modelCrownWidthM": crown, "modelCrownWidthMethod": method,
        "speciesConfidence": species_conf, "genusConfidence": genus_conf,
    }


def test_boston_is_utm_19():
    assert utm_epsg(-71.06) == 26919
    assert utm_epsg(-122.42) == 26910


def test_a_planned_tile_is_the_tile_point_predict_cuts():
    """The centre sits on point_predict's half-tile lattice, so asking for it
    returns the planned tile, not a neighbour half a tile over."""
    tile_m = 153.6
    for index in [(2123, 30532), (-4, 7)]:
        cx, cy = tile_centre(index, tile_m)
        west, north = grid_tile_origin(cx, cy, tile_m)
        assert abs(west - index[0] * tile_m) < 1e-6
        assert abs(north - (index[1] + 1) * tile_m) < 1e-6
        assert tile_index(cx, cy, tile_m) == index


def test_dilate_adds_a_ring():
    assert dilate({(0, 0)}) == {(i, j) for i in (-1, 0, 1) for j in (-1, 0, 1)}
    assert len(dilate({(0, 0), (1, 0)})) == 12


def test_ids_name_the_model_the_imagery_and_the_place():
    a = prediction_id("run", "naip2023-abc", 42.3601, -71.0589)
    assert a == prediction_id("run", "naip2023-abc", 42.3601, -71.0589)
    assert a.startswith("pred-") and len(a) == 25  # the old ids' length: no bigger string heap
    assert a == f"pred-{bulk_predict.model_code('run')}n23-{a[-12:]}"
    # Another model, another year, another place: another id.  Another scene of
    # the same year is the same imagery.
    assert a != prediction_id("run-v14", "naip2023-abc", 42.3601, -71.0589)
    assert a != prediction_id("run", "naip2021-abc", 42.3601, -71.0589)
    assert a != prediction_id("run", "naip2023-abc", 42.3604, -71.0589)
    assert a == prediction_id("run", "naip2023-def", 42.3601, -71.0589)


def test_an_id_reads_back_to_its_cell():
    for lat, lon in ((42.3601, -71.0589), (37.7749, -122.4194), (-33.8688, 151.2093), (0.0, 0.0)):
        parsed = bulk_predict.parse_prediction_id(prediction_id("run", "naip2023-abc", lat, lon))
        assert parsed["model"] == bulk_predict.model_code("run") and parsed["imagery"] == "n23"
        # A z28 cell is 0.15 m across at the equator: its centre is within 0.11 m.
        assert abs(parsed["latitude"] - lat) * 111320 < 0.11
        assert abs(parsed["longitude"] - lon) * 111320 * math.cos(math.radians(lat)) < 0.11


def test_neighbouring_detections_share_an_id_prefix():
    """What makes the ids compress: the z-order code puts near trees on long common prefixes."""
    a, b = (prediction_id("run", "naip2023-abc", 42.3601, lon) for lon in (-71.0589, -71.05891))
    far = prediction_id("run", "naip2023-abc", 42.40, -71.0589)
    common = lambda x, y: next(i for i, (p, q) in enumerate(zip(x, y)) if p != q)
    assert common(a, b) >= 19 > common(a, far)


def test_two_detections_half_a_metre_apart_have_two_ids():
    """The closest two detections of one run in 14M staged rows were 0.61 m apart."""
    lat = 42.3601
    step = 0.4 / (111320 * math.cos(math.radians(lat)))
    ids = bulk_predict.prediction_ids(["r"] * 50, ["naip2023-x"] * 50, [lat] * 50,
                                      [-71.0589 + k * step for k in range(50)])
    assert len(set(ids)) == 50


def test_an_imagery_version_must_name_its_family_and_year():
    assert bulk_predict.imagery_code("naip2022-ada3b894f962") == "n22"
    assert bulk_predict.imagery_code("naip2025") == "n25"
    with pytest.raises(ValueError):
        bulk_predict.imagery_code("v")


def test_a_staged_write_refuses_two_rows_with_one_id(tmp_path):
    rows = [base_row("pred-a", 42.3601, -71.0589), base_row("pred-b", 42.3601, -71.0589 + 1e-8)]
    with pytest.raises(SystemExit, match="more than one row"):
        bulk_predict.write_masked(base_table(rows), tmp_path / "x.parquet", [], tmp_path)
    assert not (tmp_path / "x.parquet").exists()


def test_rows_carry_only_a_model_crown_head_width():
    tiles = [(None, bundle())]
    table = detection_table([((0, 0), [
        prediction("a", 42.3, -71.1, 0.5),
        prediction("b", 42.31, -71.1, 0.4, method="tallo_genus"),
        prediction("c", 42.32, -71.1, 0.4, crown=None, method=None),
    ])])
    rows = bulk_predict.staged_detections(tiles, table.append_column("tile", table["i"])).to_pylist()
    assert [r["crown_width_m"] for r in rows] == [5.0, None, None]
    assert rows[0]["genus"] == "Acer" and rows[0]["score"] == 0.5
    assert rows[0]["species_confidence"] == 0.9 and rows[0]["genus_confidence"] == 0.95
    assert (rows[0]["city"], rows[0]["run_id"], rows[0]["imagery_version"]) == ("USBOS", "run-v13", "naip2023-abc")


def test_assemble_from_bundles_writes_the_staged_contract(tmp_path):
    tiles = tmp_path / "tiles"
    tiles.mkdir()
    (tiles / "a.json").write_text(json.dumps(bundle(predictions=[
        prediction("keep", 42.33, -71.08, 0.5),
        prediction("low", 42.331, -71.08, 0.2),
        prediction("outside", 40.7, -73.9, 0.9),  # not in Boston's territory
    ])))
    (tiles / "a.png").write_bytes(b"")  # bundles sit beside their images
    out = tmp_path / "out"
    assert bulk_predict.main(["assemble", "--out", str(out), "--threshold", "0.35", "--from-bundles", str(tiles)]) == 0
    table = pq.read_table(out / "usbos_predicted_staging.parquet")
    assert tuple(table.column_names) == STAGED_COLUMNS
    rows = table.to_pylist()
    assert len(rows) == 1 and rows[0]["city"] == "USBOS"
    assert rows[0]["tree_id"] == prediction_id(rows[0]["run_id"], rows[0]["imagery_version"],
                                               rows[0]["latitude"], rows[0]["longitude"])


def test_assemble_refuses_tiles_predicted_in_context_and_alone(tmp_path):
    tiles = tmp_path / "out" / "tiles"
    tiles.mkdir(parents=True)
    for name, context in (("a", True), ("b", False)):
        record = {"status": "ok", "context": context, **bundle(tile=f"t-{name}", chip=name)}
        (tiles / f"{name}.json").write_text(json.dumps(record))
    import pytest

    with pytest.raises(SystemExit, match="in context and alone"):
        bulk_predict.main(["assemble", "--out", str(tmp_path / "out"), "--threshold", "0.35"])


def test_the_staged_contract_is_what_a_tile_reads():
    """data/raw/shared/tile_build.py documents the columns it reads."""
    reader = (Path(__file__).resolve().parents[2] / "data" / "raw" / "shared" / "tile_build.py").read_text(encoding="utf-8")
    for column in STAGED_COLUMNS:
        assert f"    {column} " in reader, column


def test_boston_merge_cell_is_ten_metres():
    cell_lat, cell_lon = bulk_predict.cell_degrees("USBOS")
    assert abs(cell_lat * 111320.0 - 10.0) < 1e-9
    assert cell_lon > cell_lat  # a degree of longitude is shorter at 42 N


def test_a_prediction_beside_a_published_tree_is_absorbed():
    cell_lat, cell_lon = bulk_predict.cell_degrees("USBOS")
    tree = (42.316, -71.115)
    near = (42.316 + 3 / 111320.0, -71.115)  # 3 m north
    far = (42.316 + 40 / 111320.0, -71.115)  # 40 m north
    assert bulk_predict.absorbed_flags([near, far], [tree], cell_lat, cell_lon) == [True, False]


def test_a_cell_boundary_does_not_split_a_close_pair():
    """Two points 1 m apart on either side of a grid-a boundary still share a
    staggered cell, as they do in the merge."""
    cell_lat, cell_lon = bulk_predict.cell_degrees("USBOS")
    edge = 471100 * cell_lat  # a grid-a latitude boundary, about 42.32 N
    lon = -71.115
    below, above = (edge - 0.5 / 111320.0, lon), (edge + 0.5 / 111320.0, lon)
    assert bulk_predict.dedup_cells(*below, cell_lat, cell_lon)[0] != bulk_predict.dedup_cells(*above, cell_lat, cell_lon)[0]
    assert bulk_predict.absorbed_flags([above], [below], cell_lat, cell_lon) == [True]


def test_in_boundary_handles_holes_and_parts():
    square = lambda x0, y0, x1, y1: [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]
    geometry = {"type": "MultiPolygon", "coordinates": [
        [square(0, 0, 10, 10), square(4, 4, 6, 6)],  # a square with a hole
        [square(20, 0, 30, 10)],
    ]}
    polygons = bulk_predict.boundary_polygons({"type": "Feature", "geometry": geometry})
    assert bulk_predict.in_boundary(2, 2, polygons)
    assert not bulk_predict.in_boundary(5, 5, polygons)  # in the hole
    assert bulk_predict.in_boundary(5, 25, polygons)  # the second part (lat 5, lon 25)
    assert not bulk_predict.in_boundary(5, 15, polygons)


def test_the_boston_metro_circle():
    path = Path(__file__).resolve().parents[1] / "bulk_areas" / "usbos-metro-circle.geojson"
    polygons = bulk_predict.boundary_polygons(json.loads(path.read_text(encoding="utf-8")))
    inside = {"downtown": (42.355, -71.060), "East Boston": (42.375, -71.030), "Logan": (42.365, -71.005),
              "Hyde Park": (42.230, -71.125), "West Roxbury": (42.283, -71.188), "Somerville": (42.417, -71.115),
              "Brookline": (42.320, -71.176), "Newton": (42.337, -71.209), "Milton": (42.250, -71.070)}
    outside = {"Quincy": (42.252, -71.002), "Lynn": (42.466, -70.950), "Needham": (42.280, -71.235)}
    assert [k for k, p in inside.items() if not bulk_predict.in_boundary(*p, polygons)] == []
    assert [k for k, p in outside.items() if bulk_predict.in_boundary(*p, polygons)] == []


def test_a_run_bundle_holds_what_predict_loads_and_one_checkpoint(tmp_path):
    run = tmp_path / "runs" / "r1"
    for cohort, dataset in (("validation-usbos", "d-usbos"), ("train-usnyc", "d-usnyc")):
        (run / "evaluation" / cohort).mkdir(parents=True)
        (run / "evaluation" / cohort / "evaluation-metadata.json").write_text(json.dumps(
            {"checkpoint": "/remote/runs/r1/checkpoints/000-0000282.ckpt", "config": {"dataset": dataset}}))
        (run / "evaluation" / cohort / "predictions.parquet").write_text("big")
    (run / "checkpoints").mkdir()
    for name in ("000-0000282.ckpt", "last.ckpt"):
        (run / "checkpoints" / name).write_text("weights")
    (run / "config-usbos.json").write_text("{}")
    (run / "COMPLETE").write_text("")

    files = bulk_predict.run_bundle_files(tmp_path, "r1")
    assert "runs/r1/checkpoints/000-0000282.ckpt" in files
    assert "runs/r1/checkpoints/last.ckpt" not in files
    assert {"runs/r1/COMPLETE", "runs/r1/config-usbos.json",
            "runs/r1/evaluation/validation-usbos/taxonomy.json",
            "chips/d-usbos/normalization.json", "chips/d-usnyc/normalization.json"} <= set(files)
    assert not any(f.endswith(".parquet") for f in files)


def _staged(tmp_path: Path) -> Path:
    """An assembled run of one plan tile, two rows in it."""
    (tmp_path / "plan.json").write_text(json.dumps({"city": "USBOS", "epsg": EPSG, "tileM": TILE_M}), encoding="utf-8")
    rows = [base_row("pred-a", *tile_lonlat(I0, J0, 0.3, 0.3)), base_row("pred-b", *tile_lonlat(I0, J0, 0.7, 0.7))]
    pq.write_table(base_table(rows), tmp_path / "usbos_predicted_staging.parquet")
    (tmp_path / "coverage.json").write_text(json.dumps(
        {"epsg": EPSG, "tileM": TILE_M, "seamRadiusM": 2.0, "tiles": [[I0, J0]]}), encoding="utf-8")
    return tmp_path


def _no_published_tiles(monkeypatch):
    monkeypatch.setattr(bulk_predict, "published_tile", lambda name, work: bulk_predict.staged_table([]))


def test_upload_freezes_confirmed_predictions_before_staging_the_tiles(tmp_path, monkeypatch):
    calls: list[tuple] = []
    _no_published_tiles(monkeypatch)
    monkeypatch.setattr(bulk_predict, "freeze_confirmed", lambda reviewer: calls.append(("freeze", reviewer)) or {"frozenNow": 2})
    monkeypatch.setattr(bulk_predict, "_gcloud", lambda *args: calls.append(("gcloud", *args)))

    assert bulk_predict.main(["upload", "--out", str(_staged(tmp_path)), "--masks", "none"]) == 0

    (tile,) = json.loads((tmp_path / "world-tiles.json").read_text())
    assert calls == [
        ("freeze", bulk_predict.DEFAULT_REVIEWER),
        # The run's imagery inventory first: no staged row is published without it.
        ("gcloud", "cp", str(tmp_path / "imagery_inventory.parquet"),
         f"{bulk_predict.DEFAULT_STAGING}/imagery_inventory/{tmp_path.name.lower()}.parquet"),
        ("gcloud", "cp", str(tmp_path / "world-tiles" / f"{tile}_predicted_staging.parquet"),
         f"{bulk_predict.DEFAULT_STAGING}/"),
    ]


def test_upload_refuses_when_the_reviewer_cannot_freeze(tmp_path, monkeypatch):
    def unreachable(reviewer):
        raise bulk_predict.urllib.error.URLError("connection refused")
    uploads: list[tuple] = []
    _no_published_tiles(monkeypatch)
    monkeypatch.setattr(bulk_predict, "freeze_confirmed", unreachable)
    monkeypatch.setattr(bulk_predict, "_gcloud", lambda *args: uploads.append(args))

    assert bulk_predict.main(["upload", "--out", str(_staged(tmp_path)), "--masks", "none"]) == 1
    assert uploads == []

    assert bulk_predict.main(["upload", "--out", str(tmp_path), "--no-freeze", "--masks", "none"]) == 0
    # The run's imagery inventory, then its tiles.
    assert [u[-1].rsplit("/", 2)[-2] for u in uploads] == ["imagery_inventory", "staging"]


def test_upload_needs_the_runs_coverage(tmp_path, monkeypatch):
    _no_published_tiles(monkeypatch)
    (_staged(tmp_path) / "coverage.json").unlink()
    with pytest.raises(SystemExit, match="coverage.json"):
        bulk_predict.main(["upload", "--out", str(tmp_path), "--dry-run"])


def test_world_tiles_are_z11_web_mercator():
    # tile.openstreetmap.org/11/619/757 holds Boston Common.
    assert bulk_predict.world_tiles([42.355], [-71.066]).tolist() == ["z11_619_757"]


def test_a_run_patches_each_world_tile_it_touches(tmp_path):
    """Each tile keeps its published rows off the run's ground, and the run's
    rows replace them on it; rows of the run outside its coverage (an older
    run patched into the staged file) are not staged again."""
    inside = base_row("pred-in", *tile_lonlat(I0, J0, 0.2, 0.2))
    beside = base_row("pred-beside", *tile_lonlat(I0 + 3, J0))
    new = {**base_row("pred-new", *tile_lonlat(I0, J0, 0.5, 0.5)), "run_id": "new"}
    stray = base_row("pred-stray", *tile_lonlat(I0 + 6, J0))
    (tile,) = bulk_predict.world_tiles([new["latitude"]], [new["longitude"]]).tolist()
    published = {tile: base_table([inside, beside])}
    coverage = {"epsg": EPSG, "tileM": TILE_M, "seamRadiusM": 2.0, "tiles": {(I0, J0)}}

    counts = bulk_predict.stage_world_tiles(
        base_table([new, stray]), coverage, [], tmp_path,
        base=lambda name, work: published.get(name, bulk_predict.staged_table([])),
    )
    assert counts[tile] == {"published": 2, "replaced": 1, "new": 1, "rows": 2}
    rows = pq.read_table(tmp_path / f"{tile}_predicted_staging.parquet").to_pylist()
    assert sorted(r["run_id"] for r in rows) == ["new", "old"]
    assert all(r["tree_id"] == prediction_id(r["run_id"], r["imagery_version"], r["latitude"], r["longitude"])
               for r in rows)
    assert all(bulk_predict.world_tiles([r["latitude"]], [r["longitude"]]).tolist() == [tile] for r in rows)


def test_a_tile_masks_the_published_rows_it_keeps(tmp_path):
    far = tile_lonlat(I0 + 3, J0)
    keep = tile_lonlat(I0 + 3, J0 + 3)
    new = {**base_row("pred-new", *tile_lonlat(I0, J0, 0.5, 0.5)), "run_id": "new"}
    (tile,) = bulk_predict.world_tiles([new["latitude"]], [new["longitude"]]).tolist()
    published = base_table([base_row("pred-far", *far), base_row("pred-keep", *keep)])
    masks = bulk_predict.load_masks(_square_mask(tmp_path / "masks", *far, half=0.0002))
    coverage = {"epsg": EPSG, "tileM": TILE_M, "tiles": {(I0, J0)}}
    counts = bulk_predict.stage_world_tiles(base_table([new]), coverage, masks, tmp_path / "w",
                                            base=lambda name, work: published)
    rows = pq.read_table(tmp_path / "w" / f"{tile}_predicted_staging.parquet").to_pylist()
    assert sorted((r["latitude"], r["longitude"]) for r in rows if r["run_id"] == "old") == [keep]
    assert counts[tile]["rows"] == 2


# ---------------------------------------------------------------------------
# Leaf habit
# ---------------------------------------------------------------------------

HABIT_ROWS = [
    ("Acer rubrum", False, "broadleaf"), ("Acer platanoides", False, "broadleaf"),
    ("Tilia cordata", False, "broadleaf"), ("Larix decidua", False, "conifer"),
    ("Pinus strobus", True, "conifer"), ("Picea abies", True, "conifer"),
    ("Quercus rubra", False, "broadleaf"), ("Quercus agrifolia", True, "broadleaf"),
    ("Magnolia grandiflora", True, "broadleaf"), ("Malus domestica", False, "broadleaf"),
    ("Unknown", None, "default"),
]


def habits():
    return bulk_predict.habit_lookup(HABIT_ROWS)


def test_a_genus_has_a_habit_only_when_its_species_agree():
    species, genera = habits()
    assert species["Larix decidua"] == "deciduous"  # a conifer that drops its needles
    assert species["Pinus strobus"] == "conifer" and species["Magnolia grandiflora"] == "evergreen"
    assert genera["Acer"] == "deciduous" and genera["Pinus"] == "conifer"
    assert "Quercus" not in genera and "Unknown" not in genera


@pytest.mark.parametrize("candidates, expected", [
    ([("Acer rubrum", .5), ("Tilia cordata", .2), ("Malus genus", .1), ("Larix decidua", .1)], "deciduous"),
    ([("Pinus strobus", .6), ("Picea abies", .2)], "conifer"),
    ([("Pinus strobus", .5), ("Acer rubrum", .1), ("Tilia cordata", .1)], "conifer"),  # a broadleaf tail
    ([("Pinus strobus", .4), ("Magnolia grandiflora", .4)], "evergreen"),  # evergreen, not conifer enough
    ([("Acer rubrum", .5), ("Pinus strobus", .5)], None),  # an even split
    ([("Quercus rubra", .5), ("Quercus agrifolia", .5)], None),  # a mixed genus is no vote
    ([("Acer rubrum", .6), ("__vegetation_copse__", .4)], None),  # a candidate without a habit counts against
    ([("Acer rubrum", .8), ("Zelkova serrata", .2)], "deciduous"),  # one the table lacks, outweighed
    ([], None),  # a tile predicted before candidates were recorded
])
def test_leaf_habit_is_the_habit_holding_most_of_the_probability(candidates, expected):
    assert habit_of([candidates]) == [expected]


def habit_of(rows, **kwargs):
    table = detection_table([((0, 0), [
        {**prediction("p", 42.3, -71.1, 0.5), "speciesTop": [n for n, _ in row],
         "speciesTopConfidence": [w for _, w in row]} for row in rows])])
    return bulk_predict.leaf_habits(table, *habits(), **kwargs).to_pylist()


def test_the_habit_share_is_a_threshold():
    mostly = [("Acer rubrum", .6), ("Pinus strobus", .4)]
    assert habit_of([mostly], min_share=0.6) == ["deciduous"]
    assert habit_of([mostly], min_share=0.7) == [None]


def test_candidates_pair_names_with_probabilities():
    # A rank without a name is no candidate, and its probability is nobody's.
    assert habit_of([[("Acer rubrum", .3), (None, .5), ("Tilia cordata", .1)],
                     [("Acer rubrum", .3), ("Pinus strobus", .5)]]) == ["deciduous", None]
    # An older record without probabilities weighs its candidates equally.
    old = {**prediction("p", 42.3, -71.1, 0.5), "speciesTop": ["Pinus strobus", "Picea abies", "Acer rubrum"]}
    table = detection_table([((0, 0), [old])])
    assert bulk_predict.leaf_habits(table, *habits(), min_share=0.6).to_pylist() == ["conifer"]
    assert bulk_predict.leaf_habits(table, *habits(), min_share=0.7).to_pylist() == [None]


def test_assemble_stages_the_leaf_habit(tmp_path, monkeypatch):
    monkeypatch.setattr(bulk_predict, "load_habits", lambda source: habits())
    tiles = tmp_path / "tiles"
    tiles.mkdir()
    deciduous = {**prediction("d", 42.33, -71.08, 0.5), "speciesTop": ["Acer rubrum", "Tilia cordata", None]}
    mixed = {**prediction("m", 42.34, -71.08, 0.5), "speciesTop": ["Acer rubrum", "Pinus strobus"],
             "speciesTopConfidence": [0.5, 0.5]}
    (tiles / "a.json").write_text(json.dumps(bundle(predictions=[deciduous, mixed, prediction("old", 42.35, -71.08, 0.5)])))
    out = tmp_path / "out"
    assert bulk_predict.main(["assemble", "--out", str(out), "--threshold", "0.35", "--from-bundles", str(tiles)]) == 0
    rows = pq.read_table(out / "usbos_predicted_staging.parquet").to_pylist()
    assert sorted((r["latitude"], r["leaf_habit"]) for r in rows) == [
        (42.33, "deciduous"), (42.34, None), (42.35, None),
    ]


def test_a_tile_record_keeps_the_species_candidates():
    pred = {**prediction("p", 42.33, -71.08, 0.5), "speciesTop": ["Acer rubrum"], "speciesTopConfidence": [0.4]}
    record = bulk_predict.tile_record({"bundle": bundle(predictions=[pred])}, context=True)
    kept = record["predictionLayer"]["predictions"][0]
    assert kept["speciesTop"] == ["Acer rubrum"] and kept["speciesTopConfidence"] == [0.4]


# ---------------------------------------------------------------------------
# Patching
# ---------------------------------------------------------------------------

TILE_M = 153.6
EPSG = 26919


def tile_lonlat(i, j, fx=0.5, fy=0.5):
    """A point inside tile (i, j) of the patch grid, fx/fy of the way across."""
    from pyproj import Transformer

    back = Transformer.from_crs(f"EPSG:{EPSG}", "EPSG:4326", always_xy=True)
    lon, lat = back.transform((i + fx) * TILE_M, (j + fy) * TILE_M)
    return lat, lon


def base_row(tree_id, lat, lon, score=0.5, **extra):
    return {"tree_id": tree_id, "city": "USBOS", "latitude": lat, "longitude": lon, "genus": "Acer",
            "species": "Acer rubrum", "score": score, "crown_width_m": None, "run_id": "old",
            "imagery_version": "naip2021-old", "species_confidence": 0.5, "genus_confidence": 0.5, **extra}


def base_table(rows, *, with_habit=False):
    """An older staged file: without the leaf_habit column unless asked."""
    import pyarrow as pa

    table = bulk_predict.staged_table(rows)
    return table if with_habit else table.drop_columns(["leaf_habit"])


I0, J0 = 2140, 30560  # a tile in Boston's UTM grid
GROUND = bulk_predict.covered_codes({(I0, J0)})


def test_a_patch_replaces_only_rows_inside_its_tiles():
    inside = base_row("pred-in", *tile_lonlat(I0, J0))
    beside = base_row("pred-beside", *tile_lonlat(I0 + 1, J0))  # the ring, far from any new row
    far = base_row("pred-far", *tile_lonlat(I0 + 5, J0))
    new = {**base_row("pred-new", *tile_lonlat(I0, J0, 0.3, 0.3)), "run_id": "new", "leaf_habit": "conifer"}
    table, stats = bulk_predict.patch_onto(base_table([inside, beside, far]), base_table([new], with_habit=True), GROUND, EPSG, TILE_M, 2.0)
    rows = {r["tree_id"]: r for r in table.to_pylist()}
    assert set(rows) == {"pred-beside", "pred-far", "pred-new"}
    assert rows["pred-far"]["run_id"] == "old" and rows["pred-far"]["leaf_habit"] is None
    assert rows["pred-new"]["leaf_habit"] == "conifer"
    assert tuple(table.column_names) == STAGED_COLUMNS
    assert stats == {"base": 3, "replaced": 1, "edgeBaseDropped": 0, "newDroppedAtEdge": 0, "new": 1, "rows": 3}


def test_a_crown_on_the_patch_edge_is_kept_once_with_the_higher_score():
    # Two detections of one crown, 0.6 m apart either side of the tile edge.
    old = base_row("pred-old", *tile_lonlat(I0 + 1, J0, 0.002, 0.5), score=0.6)
    new = {**base_row("pred-new", *tile_lonlat(I0, J0, 0.998, 0.5), score=0.3)}
    table, stats = bulk_predict.patch_onto(base_table([old]), base_table([new]), GROUND, EPSG, TILE_M, 2.0)
    assert [r["tree_id"] for r in table.to_pylist()] == ["pred-old"]
    assert stats["newDroppedAtEdge"] == 1

    better = {**new, "score": 0.9}
    table, stats = bulk_predict.patch_onto(base_table([old]), base_table([better]), GROUND, EPSG, TILE_M, 2.0)
    assert [r["tree_id"] for r in table.to_pylist()] == ["pred-new"]
    assert stats["edgeBaseDropped"] == 1


def test_assemble_records_the_ground_the_run_covered(tmp_path):
    out = tmp_path / "out"
    (out / "tiles").mkdir(parents=True)
    (out / "plan.json").write_text(json.dumps({"city": "USBOS", "run": "run-v19", "epsg": EPSG, "tileM": TILE_M}))
    lat, lon = tile_lonlat(I0, J0)
    record = {"status": "ok", "context": True, **bundle(predictions=[prediction("n", lat, lon, 0.5)], run="run-v19")}
    (out / "tiles" / f"{I0}_{J0}.json").write_text(json.dumps(record))
    assert bulk_predict.main(["assemble", "--out", str(out), "--threshold", "0.35", "--masks", "none"]) == 0
    assert len(pq.read_table(out / "usbos_predicted_staging.parquet")) == 1
    coverage = json.loads((out / "coverage.json").read_text())
    assert coverage == {"epsg": EPSG, "tileM": TILE_M, "seamRadiusM": 2.0, "tiles": [[I0, J0]]}


def test_a_city_trained_on_named_flights_takes_its_own_cohort_and_config(tmp_path):
    """DC's cohorts are named by flight (validation-uswas-naip-2025); a suffix
    match missed them and predicted with the run's first cohort, Boston's."""
    from tree_predictions.point_predict import city_cohort

    names = ["train-usbos-naip-2021-review-4d8f", "train-uswas-naip-2025-review-ff66",
             "validation-usbos", "validation-usbos-naip-2025", "validation-uswas-naip-2023",
             "validation-uswas-naip-2023-review-d03c", "validation-uswas-naip-2025"]
    cohorts = [tmp_path / name / "evaluation-metadata.json" for name in names]
    assert city_cohort(cohorts, "USWAS").parent.name == "validation-uswas-naip-2025"
    assert city_cohort(cohorts, "USBOS").parent.name == "validation-usbos"
    assert city_cohort(cohorts, "USNYC") is None
    assert city_cohort(cohorts, None) is None

    run = tmp_path / "runs" / "r"
    run.mkdir(parents=True)
    for year, pixels in ((2023, 256), (2025, 512)):
        (run / f"config-uswas-naip-{year}.json").write_text(json.dumps(
            {"imagery": {"chip_pixels": pixels, "resolution_m": 0.3}, "evaluation": {"confidence_threshold": 0.13}}))
    assert bulk_predict.run_config_path(tmp_path, "r", "USWAS").name == "config-uswas-naip-2025.json"
    assert bulk_predict.run_chip_pixels(tmp_path, "r", "USWAS") == 512
    with pytest.raises(SystemExit):
        bulk_predict.run_config_path(tmp_path, "r", "USNYC")
    with pytest.raises(SystemExit):
        bulk_predict.run_chip_pixels(tmp_path, "r", "USNYC")


def test_a_city_the_run_only_evaluated_plans_with_that_cohorts_config(tmp_path):
    """Baltimore has no config-usbal*.json in the run, only a review cohort the
    run scored; plan takes that cohort's config, as the Predictor does, and
    never another city's or the parent's."""
    run = tmp_path / "runs" / "r"
    for cohort, checkpoint, pixels in (("parent-validation-usbal-naip-2023", "/runs/parent/checkpoints/1.ckpt", 128),
                                       ("validation-usbal-naip-2023", "/runs/r/checkpoints/5.ckpt", 512),
                                       ("validation-usbos", "/runs/r/checkpoints/5.ckpt", 256)):
        (run / "evaluation" / cohort).mkdir(parents=True)
        (run / "evaluation" / cohort / "evaluation-metadata.json").write_text(json.dumps({
            "checkpoint": checkpoint,
            "config": {"imagery": {"chip_pixels": pixels, "resolution_m": 0.3},
                       "evaluation": {"confidence_threshold": 0.13}}}))
    assert bulk_predict.run_chip_pixels(tmp_path, "r", "USBAL") == 512
    assert bulk_predict.run_geometry(tmp_path, "r", "USBAL") == pytest.approx((153.6, 0.13))
    with pytest.raises(SystemExit):
        bulk_predict.run_chip_pixels(tmp_path, "r", "USNYC")


def test_a_fine_tune_predicts_with_its_own_checkpoint_not_its_parents(tmp_path):
    """v19 evaluates its parent too (parent-validation-usbos names v17's
    checkpoint) and that cohort sorts first; neither predict nor the run bundle
    may pick it."""
    from tree_predictions.point_predict import own_cohorts

    run = tmp_path / "runs" / "r19"
    for cohort, owner, ckpt in (("parent-validation-usbos", "r17", "000-0000282.ckpt"),
                                ("validation-usbos", "r19", "002-0001701.ckpt")):
        (run / "evaluation" / cohort).mkdir(parents=True)
        (run / "evaluation" / cohort / "evaluation-metadata.json").write_text(json.dumps(
            {"checkpoint": f"/remote/runs/{owner}/checkpoints/{ckpt}", "config": {"dataset": "d"}}))
        (run / "evaluation" / cohort / "taxonomy.json").write_text("{}")
    assert [p.parent.name for p in own_cohorts(run)] == ["validation-usbos"]
    files = bulk_predict.run_bundle_files(tmp_path, "r19")
    assert "runs/r19/checkpoints/002-0001701.ckpt" in files
    assert not any("000-0000282" in f or "parent-validation" in f for f in files)


def test_shards_split_a_plan_into_disjoint_sets_that_cover_it():
    tiles = [{"i": i, "j": j} for i in range(2070, 2100) for j in range(30500, 30530)]
    assert all(bulk_predict.in_shard(t, None) for t in tiles)
    shards = [[t for t in tiles if bulk_predict.in_shard(t, (k, 3))] for k in (1, 2, 3)]
    assert sum(len(s) for s in shards) == len(tiles)
    assert all(len(s) > len(tiles) // 4 for s in shards)
    keys = [{(t["i"], t["j"]) for t in s} for s in shards]
    assert not (keys[0] & keys[1] or keys[0] & keys[2] or keys[1] & keys[2])
    # Neighbours mostly share a shard, so a process reuses the imagery it holds.
    together = sum(bulk_predict.in_shard({"i": t["i"] + 1, "j": t["j"]}, (1, 3)) for t in shards[0])
    assert together >= len(shards[0]) * 0.7


def test_a_shard_is_k_of_n():
    assert bulk_predict.parse_shard("2/3") == (2, 3)
    for bad in ("0/3", "4/3", "2", "a/b"):
        with pytest.raises(Exception):
            bulk_predict.parse_shard(bad)


def test_predict_takes_only_its_shards_tiles(tmp_path, monkeypatch):
    from tree_predictions import point_predict

    tiles = [{"i": i, "j": 0, "lat": 42.3, "lon": -71.0 + i * 0.001} for i in range(8)]
    (tmp_path / "plan.json").write_text(json.dumps({
        "city": "USBOS", "run": "run", "epsg": 26919, "tileM": 153.6, "runThreshold": 0.35, "tiles": tiles,
    }))
    monkeypatch.setattr(point_predict, "Predictor", lambda *a, **k: type("P", (), {"config": {"imagery": {}}})())
    monkeypatch.setattr(point_predict, "predict_tile", lambda *a, **k: None)
    args = bulk_predict.argparse.Namespace(
        out=str(tmp_path), artifacts=str(tmp_path), sync=False, retry_errors=False, near=None, limit=None,
        device="cpu", max_minutes=1.0, year=None, min_score=0.1, no_context=False, shard=(2, 2), threads=None,
    )
    assert bulk_predict.predict(args) == 0
    assert sorted(tile_records(tmp_path)) == [(4, 0), (5, 0), (6, 0), (7, 0)]


def test_a_plan_without_a_margin_keeps_the_one_it_was_started_with():
    assert bulk_predict.plan_blocks({}) == (128, 1)
    assert bulk_predict.plan_blocks({"contextMarginPx": 64, "blockTiles": 3}) == (64, 3)


def test_a_tile_knows_its_place_in_its_block():
    assert bulk_predict.block_of({"i": 2084, "j": 30525}, 3) == (694, 10175)
    assert bulk_predict.block_position({"i": 2082, "j": 30527}, 3) == (0, 0)  # north-west: j grows north
    assert bulk_predict.block_position({"i": 2084, "j": 30525}, 3) == (2, 2)
    assert bulk_predict.block_position({"i": -1, "j": -1}, 3) == (2, 0)
    todo = [{"i": 3, "j": 0}, {"i": 0, "j": 0}, {"i": 4, "j": 2}, {"i": 2, "j": 1}]
    assert bulk_predict.block_units(todo, 3) == [[todo[0], todo[2]], [todo[1], todo[3]]]
    assert bulk_predict.block_units(todo, 1) == [[t] for t in todo]


def test_a_shard_never_splits_a_block():
    tiles = [{"i": i, "j": j} for i in range(2070, 2100) for j in range(30500, 30530)]
    for block in (1, 3, 5):
        owners: dict[tuple[int, int], set[int]] = {}
        for tile in tiles:
            (shard,) = [k for k in (1, 2, 3) if bulk_predict.in_shard(tile, (k, 3), block)]
            owners.setdefault(bulk_predict.block_of(tile, block), set()).add(shard)
        assert all(len(shards) == 1 for shards in owners.values())
        assert {k for shards in owners.values() for k in shards} == {1, 2, 3}


def test_predict_works_a_planned_block_at_a_time(tmp_path, monkeypatch):
    from tree_predictions import point_predict

    tiles = [{"i": i, "j": j, "lat": 42.0 + j, "lon": -71.0 + i} for i in range(3) for j in range(3)]
    tiles.append({"i": 3, "j": 0, "lat": 42.0, "lon": -68.0})
    (tmp_path / "plan.json").write_text(json.dumps({
        "city": "USBOS", "run": "run", "epsg": 26919, "tileM": 153.6, "runThreshold": 0.35,
        "contextMarginPx": 64, "blockTiles": 3, "tiles": tiles,
    }))
    (tmp_path / "tiles").mkdir()
    (tmp_path / "tiles" / "1_1.json").write_text(json.dumps({"status": "ok"}))  # done earlier
    predictor = type("P", (), {"config": {"imagery": {}}, "chip_pixels": 512})
    monkeypatch.setattr(point_predict, "Predictor", lambda *a, **k: predictor())
    monkeypatch.setattr(bulk_predict, "city_boxes", lambda: ({}, {}))
    calls = []

    def predict_block(predictor, wanted, *, tiles, margin, fetched=None, **kwargs):
        calls.append((dict(wanted), tiles, margin, kwargs["render"]))
        fetches.append(fetched)
        if len(wanted) == 1:
            raise ValueError("bad block")
        return {position: (None if position == (0, 0) else {"bundle": bundle()}) for position in wanted}

    fetches = []

    def fetch_block(predictor, wanted, **kwargs):
        if len(wanted) == 1:
            raise OSError("read failed")  # the block is fetched again, synchronously, by predict_block
        return ("fetched", tuple(sorted(wanted)))

    monkeypatch.setattr(point_predict, "predict_block", predict_block)
    monkeypatch.setattr(point_predict, "fetch_block", fetch_block)
    monkeypatch.setattr(point_predict, "predict_tile", lambda *a, **k: pytest.fail("predicted a tile alone"))

    assert bulk_predict.main(["predict", "--out", str(tmp_path)]) == 0

    (first, block, margin, render), (second, *_) = calls
    assert (block, margin, render) == (3, 64, False)
    assert len(first) == 8 and (1, 1) not in first           # the tile already written is not asked for
    assert first[(0, 2)] == (42.0, -71.0) and first[(2, 0)] == (44.0, -69.0)
    assert second == {(0, 2): (42.0, -68.0)}                 # the next block's only planned tile
    read = tile_records(tmp_path).__getitem__
    assert read((0, 0))["status"] == "ok" and read((0, 0))["contextMarginPx"] == 64
    assert read((0, 2))["status"] == "skipped"           # position (0, 0): no imagery
    assert read((1, 1)) == {"status": "ok"}
    assert read((3, 0)) == {"status": "error", "error": "ValueError: bad block"}
    # The first block's imagery was read ahead; the second's read failed and
    # predict_block was left to fetch it itself.
    assert fetches == [("fetched", tuple(sorted(first))), None]


@pytest.mark.parametrize("fails", ["fetch", "predict", None])
def test_workers_overlap_blocks_and_try_a_failed_one_again(tmp_path, monkeypatch, capsys, fails):
    """Three blocks are in hand at once, every tile is written, and a block
    that failed on its worker is fetched and predicted again."""
    import threading

    from tree_predictions import point_predict

    tiles = [{"i": i, "j": j, "lat": 42.0 + j, "lon": -71.0 + i} for i in range(12) for j in range(3)]
    (tmp_path / "plan.json").write_text(json.dumps({
        "city": "USBOS", "run": "run", "epsg": 26919, "tileM": 153.6, "runThreshold": 0.35,
        "contextMarginPx": 64, "blockTiles": 3, "tiles": tiles,
    }))
    predictor = type("P", (), {"config": {"imagery": {}}, "chip_pixels": 512})
    monkeypatch.setattr(point_predict, "Predictor", lambda *a, **k: predictor())
    monkeypatch.setattr(bulk_predict, "city_boxes", lambda: ({}, {}))
    together = threading.Barrier(3, timeout=20)
    first = threading.Lock()
    started = []

    def fetch_block(predictor, wanted, **kwargs):
        if fails == "fetch" and min(lon for _, lon in wanted.values()) == -68.0:
            raise OSError("bad read")
        return "fetched"

    def predict_block(predictor, wanted, *, fetched=None, **kwargs):
        with first:
            started.append(fetched)
            n = len(started)
        if fails is None and n <= 3:
            together.wait()  # breaks unless three blocks run side by side
        if fails == "predict" and fetched is not None and min(lon for _, lon in wanted.values()) == -68.0:
            raise ValueError("bad block")
        return {position: {"bundle": bundle()} for position in wanted}

    monkeypatch.setattr(point_predict, "fetch_block", fetch_block)
    monkeypatch.setattr(point_predict, "predict_block", predict_block)
    assert bulk_predict.main(["predict", "--out", str(tmp_path), "--workers", "3", "--profile"]) == 0
    profile = json.loads(capsys.readouterr().err.split("predict profile ")[1])
    assert profile["tiles"] == {"ok": len(tiles)}
    assert profile["stage_s"].keys() == {"prefetch", "image_wait", "records", "write"}
    records = list(tile_records(tmp_path).values())
    assert len(records) == len(tiles) and {r["status"] for r in records} == {"ok"}
    assert started.count(None) == (0 if fails is None else 1)


def test_predict_without_prefetch_fetches_in_predict_block(tmp_path, monkeypatch):
    from tree_predictions import point_predict

    tiles = [{"i": i, "j": j, "lat": 42.0 + j, "lon": -71.0 + i} for i in range(3) for j in range(3)]
    (tmp_path / "plan.json").write_text(json.dumps({
        "city": "USBOS", "run": "run", "epsg": 26919, "tileM": 153.6, "runThreshold": 0.35,
        "contextMarginPx": 64, "blockTiles": 3, "tiles": tiles,
    }))
    predictor = type("P", (), {"config": {"imagery": {}}, "chip_pixels": 512})
    monkeypatch.setattr(point_predict, "Predictor", lambda *a, **k: predictor())
    monkeypatch.setattr(bulk_predict, "city_boxes", lambda: ({}, {}))
    monkeypatch.setattr(point_predict, "fetch_block", lambda *a, **k: pytest.fail("read ahead with --prefetch 0"))
    seen = []

    def predict_block(predictor, wanted, *, fetched=None, **kwargs):
        seen.append(fetched)
        return {position: {"bundle": bundle()} for position in wanted}

    monkeypatch.setattr(point_predict, "predict_block", predict_block)
    assert bulk_predict.main(["predict", "--out", str(tmp_path), "--prefetch", "0"]) == 0
    assert seen == [None]


def test_a_plan_records_its_margin_and_refuses_one_that_tiles_nothing_small(tmp_path, monkeypatch):
    run = tmp_path / "runs" / "run"
    run.mkdir(parents=True)
    (run / "config-usbos.json").write_text(json.dumps({
        "imagery": {"chip_pixels": 512, "resolution_m": 0.3}, "evaluation": {"confidence_threshold": 0.35},
    }))
    monkeypatch.setattr(bulk_predict, "published_points", lambda city: [(42.35, -71.06)])
    monkeypatch.setattr(bulk_predict, "city_boxes", lambda: ({"USBOS": (42.0, 43.0, -72.0, -70.0)}, {}))
    base = ["--artifacts", str(tmp_path), "plan", "--city", "USBOS", "--run", "run"]

    assert bulk_predict.main([*base, "--out", str(tmp_path / "a")]) == 0
    planned = json.loads((tmp_path / "a" / "plan.json").read_text())
    assert (planned["contextMarginPx"], planned["blockTiles"]) == (64, 3) and planned["tiles"]

    assert bulk_predict.main([*base, "--out", str(tmp_path / "b"), "--margin", "128"]) == 0
    assert json.loads((tmp_path / "b" / "plan.json").read_text())["blockTiles"] == 1

    with pytest.raises(SystemExit):
        bulk_predict.main([*base, "--out", str(tmp_path / "c"), "--margin", "100"])


def test_a_run_keeps_the_ground_of_every_predicting_city(tmp_path):
    from tree_predictions.point_predict import predicted_cities

    ingest = tmp_path / "ingest.py"
    ingest.write_text('PREDICTED_DATA_SOURCES: dict[str, str] = {"USBOS": "PREDICTED_USBOS", "USNWT": "PREDICTED_USNWT"}\n')
    assert predicted_cities(ingest) == {"USBOS", "USNWT"}
    # The real registry: Boston's run covers its towns.
    assert {"USBOS", "USNWT", "USCAN"} <= predicted_cities()


def test_assemble_keeps_the_rows_of_towns_staged_with_the_city(tmp_path):
    """Newton and Canton are cities of their own, staged in Boston's file:
    their detections stay (each town's ingest keeps its own)."""
    tiles = tmp_path / "tiles"
    tiles.mkdir()
    (tiles / "a.json").write_text(json.dumps(bundle(predictions=[
        prediction("boston", 42.33, -71.08, 0.5),
        prediction("newton", 42.337, -71.209, 0.5),
        prediction("canton", 42.158, -71.145, 0.5),
        prediction("nyc", 40.7, -73.9, 0.9),
    ])))
    out = tmp_path / "out"
    assert bulk_predict.main(["assemble", "--out", str(out), "--threshold", "0.35", "--from-bundles", str(tiles)]) == 0
    rows = pq.read_table(out / "usbos_predicted_staging.parquet").to_pylist()
    assert len(rows) == 3 and {row["city"] for row in rows} == {"USBOS"}


def _plan_run(tmp_path, monkeypatch):
    run = tmp_path / "runs" / "run"
    run.mkdir(parents=True)
    (run / "config-usbos.json").write_text(json.dumps({
        "imagery": {"chip_pixels": 512, "resolution_m": 0.3}, "evaluation": {"confidence_threshold": 0.35},
    }))
    monkeypatch.setattr(bulk_predict, "published_points", lambda city: [(42.35, -71.06)])
    # All of the box is the town's, none of it Boston's.
    monkeypatch.setattr(bulk_predict, "city_boxes", lambda: ({"USNWT": (42.30, 42.32, -71.22, -71.19)}, {}))
    monkeypatch.setattr(bulk_predict, "predicted_cities", lambda: frozenset({"USBOS", "USNWT"}))
    boundary = tmp_path / "town.geojson"
    boundary.write_text(json.dumps({"type": "Polygon", "coordinates": [[
        [-71.215, 42.302], [-71.195, 42.302], [-71.195, 42.318], [-71.215, 42.318], [-71.215, 42.302],
    ]]}))
    return ["--artifacts", str(tmp_path), "plan", "--city", "USBOS", "--run", "run",
            "--fill", "--boundary", str(boundary)]


def test_a_fill_plan_covers_town_ground_and_skips_tiles_already_planned(tmp_path, monkeypatch):
    base = _plan_run(tmp_path, monkeypatch)

    assert bulk_predict.main([*base, "--out", str(tmp_path / "all")]) == 0
    everything = json.loads((tmp_path / "all" / "plan.json").read_text())
    assert len(everything["tiles"]) > 10  # the town's ground, though Boston owns none of it

    earlier = dict(everything, tiles=everything["tiles"][::2])
    (tmp_path / "earlier.json").write_text(json.dumps(earlier))
    assert bulk_predict.main([*base, "--out", str(tmp_path / "gap"), "--skip-plan", str(tmp_path / "earlier.json")]) == 0
    gap = json.loads((tmp_path / "gap" / "plan.json").read_text())
    key = lambda t: (t["i"], t["j"])  # noqa: E731
    assert {key(t) for t in gap["tiles"]} == {key(t) for t in everything["tiles"][1::2]}
    assert gap["skipPlans"] == [str(tmp_path / "earlier.json")]

    (tmp_path / "other-grid.json").write_text(json.dumps(dict(earlier, tileM=76.8)))
    with pytest.raises(SystemExit):
        bulk_predict.main([*base, "--out", str(tmp_path / "bad"), "--skip-plan", str(tmp_path / "other-grid.json")])


def _square_mask(directory, lat, lon, half=0.0005, city="USBOS", name="site"):
    """A GeoJSON mask: a square of side 2*half degrees around (lat, lon)."""
    directory.mkdir(parents=True, exist_ok=True)
    ring = [[lon - half, lat - half], [lon + half, lat - half], [lon + half, lat + half],
            [lon - half, lat + half], [lon - half, lat - half]]
    (directory / f"{name}.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [{
        "type": "Feature", "properties": {"city": city, "name": name, "reason": "test", "source": "test"},
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }]}))
    return directory


def test_assemble_drops_detections_inside_a_mask(tmp_path):
    """A construction site the imagery still shows as trees: its detections never stage."""
    tiles = tmp_path / "tiles"
    tiles.mkdir()
    (tiles / "a.json").write_text(json.dumps(bundle(predictions=[
        prediction("site", 42.33, -71.08, 0.5), prediction("street", 42.34, -71.08, 0.5),
    ])))
    masks = _square_mask(tmp_path / "masks", 42.33, -71.08)
    out = tmp_path / "out"
    assert bulk_predict.main(["assemble", "--out", str(out), "--threshold", "0.35", "--from-bundles", str(tiles),
                              "--masks", str(masks)]) == 0
    rows = pq.read_table(out / "usbos_predicted_staging.parquet").to_pylist()
    assert [(r["latitude"], r["longitude"]) for r in rows] == [(42.34, -71.08)]
    assert json.loads((out / "mask.json").read_text())["dropped"] == {"site#site": 1}

    # A mask is ground: one drawn for another city masks these rows too.
    _square_mask(tmp_path / "other", 42.33, -71.08, city="USWAS")
    assert bulk_predict.main(["assemble", "--out", str(out), "--threshold", "0.35",
                              "--from-bundles", str(tiles), "--masks", str(tmp_path / "other")]) == 0
    assert len(pq.read_table(out / "usbos_predicted_staging.parquet")) == 1
    assert bulk_predict.main(["assemble", "--out", str(out), "--threshold", "0.35",
                              "--from-bundles", str(tiles), "--masks", "none"]) == 0
    assert len(pq.read_table(out / "usbos_predicted_staging.parquet")) == 2


def test_mask_step_masks_a_staged_file_as_it_is(tmp_path):
    base = tmp_path / "staged.parquet"
    pq.write_table(base_table([base_row("pred-site", 42.33, -71.08), base_row("pred-street", 42.34, -71.08)]), base)
    masks = _square_mask(tmp_path / "masks", 42.33, -71.08)
    out = tmp_path / "out"
    assert bulk_predict.main(["mask", "--out", str(out), "--city", "USBOS", "--staged", str(base),
                              "--masks", str(masks)]) == 0
    rows = pq.read_table(out / "usbos_predicted_staging.parquet").to_pylist()
    assert [(r["latitude"], r["longitude"]) for r in rows] == [(42.34, -71.08)]
    assert [r["tree_id"] for r in rows] == [prediction_id("old", "naip2021-old", 42.34, -71.08)]
    assert (out / "mask-base.parquet").exists()
    with pytest.raises(SystemExit):  # nothing to mask is a mistake, not a no-op upload
        bulk_predict.main(["mask", "--out", str(out), "--city", "USBOS", "--staged", str(base), "--masks", "none"])


def test_remint_rewrites_only_the_ids(tmp_path):
    base = tmp_path / "staged.parquet"
    old = [base_row("pred-0123456789abcdef0123", 42.33, -71.08), base_row("pred-fedcba98765432100123", 42.34, -71.08)]
    pq.write_table(base_table(old, with_habit=True), base)
    out = tmp_path / "out"
    assert bulk_predict.main(["remint", "--out", str(out), "--city", "USBOS", "--staged", str(base),
                              "--masks", "none"]) == 0
    before = pq.read_table(base).to_pylist()
    after = pq.read_table(out / "usbos_predicted_staging.parquet").to_pylist()
    before.sort(key=lambda r: [a["latitude"] for a in after].index(r["latitude"]))  # rows move to their map tile
    assert [{**r, "tree_id": None} for r in after] == [{**r, "tree_id": None} for r in before]
    assert [r["tree_id"] for r in after] == [prediction_id("old", "naip2021-old", r["latitude"], r["longitude"])
                                             for r in before]
    assert (out / "remint-base.parquet").exists()
    # Idempotent: a file already in the format comes back unchanged.
    again = tmp_path / "again"
    assert bulk_predict.main(["remint", "--out", str(again), "--city", "USBOS", "--staged",
                              str(out / "usbos_predicted_staging.parquet"), "--masks", "none"]) == 0
    assert pq.read_table(again / "usbos_predicted_staging.parquet").to_pylist() == after


def _spread(n=60):
    """Rows over about 30 km, in no geographic order."""
    return [base_row(f"pred-{k}", 42.2 + (k * 37 % n) * 0.005, -71.2 + (k * 23 % n) * 0.005) for k in range(n)]


def _group_tiles(path):
    """The map tiles each row group holds rows of."""
    file = pq.ParquetFile(path)
    return [set(bulk_predict.table_tiles(file.read_row_group(i)).tolist()) for i in range(file.num_row_groups)]


def test_map_tiles_are_the_web_mercator_grid():
    # tile.openstreetmap.org/13/2478/3030: Boston Common.
    assert bulk_predict.map_tiles([42.355], [-71.066]).tolist() == [3030 * 8192 + 2478]


def test_a_staged_file_holds_one_row_group_per_map_tile(tmp_path):
    """A town reads the row groups that reach it, so each must be one piece of ground."""
    target = tmp_path / "staged.parquet"
    bulk_predict.write_masked(base_table(_spread()), target, [], tmp_path)
    groups = _group_tiles(target)
    assert len(groups) > 5 and all(len(tiles) == 1 for tiles in groups)
    assert len(set.union(*groups)) == len(groups)  # no tile is in two groups


@pytest.mark.parametrize("bucket_rows", [7, 2_000_000])
def test_retile_moves_rows_and_changes_none(tmp_path, bucket_rows):
    base, target = tmp_path / "base.parquet", tmp_path / "new.parquet"
    pq.write_table(base_table(_spread(), with_habit=True), base, row_group_size=11)
    assert bulk_predict.retile_file(base, target, bucket_rows) == 60
    groups = _group_tiles(target)
    assert all(len(tiles) == 1 for tiles in groups) and len(set.union(*groups)) == len(groups)
    by_id = lambda path: sorted(pq.read_table(path).to_pylist(), key=lambda r: r["tree_id"])  # noqa: E731
    assert by_id(target) == by_id(base)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["base.parquet", "new.parquet"]  # no spill left
    with pytest.raises(ValueError):
        bulk_predict.retile_file(base, base)


def test_the_retile_step_keeps_the_base(tmp_path):
    base, out = tmp_path / "staged.parquet", tmp_path / "out"
    pq.write_table(base_table(_spread()), base)
    assert bulk_predict.main(["retile", "--out", str(out), "--city", "USBOS", "--staged", str(base)]) == 0
    assert pq.ParquetFile(out / "usbos_predicted_staging.parquet").metadata.num_rows == 60
    assert (out / "retile-base.parquet").exists()


def test_repo_masks_are_polygons_with_a_reason_and_a_source():
    paths = sorted(bulk_predict.MASKS_DIR.glob("*.geojson"))
    assert paths, "prediction_masks/ is empty"
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        for feature in data["features"]:
            props = feature["properties"]
            assert props.get("reason") and props.get("source"), path.name
            assert bulk_predict.boundary_polygons(feature), path.name
    masks = bulk_predict.load_masks()
    assert any(m["id"].startswith("uswas-rfk-stadium-bowl") for m in masks)
    lat0, lat1, lon0, lon1 = next(m["bbox"] for m in masks if m["id"].startswith("uswas-rfk"))
    assert lat0 < 38.8897 < lat1 and lon0 < -76.9719 < lon1  # the old stadium's centre
