import json
from datetime import date
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from tree_predictions import bulk_predict, run_inventory
from tree_predictions.run_inventory import Source
from tree_predictions.tile_bundle_export import imagery_version

EPSG = 26918
TILE_M = 153.6
MD_30 = "md_m_3807708_se_18_030_20230901_20231018"
VA_60 = "va_m_3807708_se_18_060_20231113_20240103"


def version_of(ids, provider="naip", year=2023):
    return imagery_version({"collection": provider, "year": year, "sources": [{"item_id": i} for i in ids]})


def test_the_digest_is_the_one_imagery_version_mints():
    assert version_of([MD_30, VA_60]).endswith(run_inventory.version_digest([VA_60, MD_30]))
    assert run_inventory.parse_version(version_of([MD_30])) == ("naip", 2023, run_inventory.version_digest([MD_30]))
    with pytest.raises(ValueError):
        run_inventory.parse_version("naip-2023")


def test_naip_ids_name_their_resolution():
    assert run_inventory.naip_resolution_m(MD_30) == 0.3
    assert run_inventory.naip_resolution_m("ca_m_3712213_se_10_060_20220518") == 0.6
    assert run_inventory.naip_resolution_m("not-a-naip-id") is None
    assert run_inventory.source_resolution_m("pdok", "2025_102000_490000") == 0.25
    assert run_inventory.source_resolution_m("pdok", "x", {"resolution_m": 0.08}) == 0.08


def test_match_sources_finds_the_subset_that_digests_to_the_version():
    candidates = [Source(i, "2023-09-01", 0.3) for i in ("a", "b", "c", "d")]
    digest = run_inventory.version_digest(["d", "b"])
    assert [s.item_id for s in run_inventory.match_sources(digest, candidates)] == ["b", "d"]
    assert run_inventory.match_sources(run_inventory.version_digest(["z"]), candidates) is None


def write_run(out: Path, tiles: dict[tuple[int, int], dict], *, covered=None, imagery=None):
    (out / "tiles").mkdir(parents=True)
    plan = {"city": "USWAS", "run": "run-a", "epsg": EPSG, "tileM": TILE_M,
            "tiles": [{"i": i, "j": j} for i, j in tiles]}
    if imagery:
        plan["imagery"] = imagery
    (out / "plan.json").write_text(json.dumps(plan))
    if covered is not None:
        (out / "coverage.json").write_text(json.dumps({"epsg": EPSG, "tileM": TILE_M, "tiles": covered}))
    for (i, j), record in tiles.items():
        (out / "tiles" / f"{i}_{j}.json").write_text(json.dumps(record))


def record(version, *, sources=None, run="run-a", status="ok"):
    rec = {"status": status, "city": "USWAS", "imageryVersion": version,
           "predictionLayer": {"runId": run, "predictions": [{"latitude": 1.0}]}}
    if sources is not None:
        rec["imagery"] = {"provider": "naip", "sources": sources}
    return rec


def test_a_run_inventories_each_version_from_its_tile_records(tmp_path):
    mixed = version_of([MD_30, VA_60])
    sources = [{"item_id": MD_30, "acquisition_datetime": "2023-09-01T16:00:00+00:00"},
               {"item_id": VA_60, "acquisition_datetime": "2023-11-13T16:00:00+00:00"}]
    out = tmp_path / "uswas-v3"
    write_run(out, {
        (2100, 28000): record(mixed, sources=sources),
        (2101, 28000): record(mixed, sources=sources),
        (2102, 28000): record(None, status="skipped"),
        # Predicted but not what assemble covered: not the run's ground.
        (2200, 28000): record(version_of([MD_30]), sources=sources[:1]),
    }, covered=[[2100, 28000], [2101, 28000], [2102, 28000]])
    target = run_inventory.write_inventory(out)
    rows = pq.read_table(target).to_pylist()
    assert len(rows) == 1
    row = rows[0]
    assert (row["run_id"], row["imagery_version"], row["provider"], row["imagery_year"]) == ("run-a", mixed, "naip", 2023)
    assert row["source_item_ids"] == [MD_30, VA_60]
    assert (row["acquisition_start"], row["acquisition_end"]) == (date(2023, 9, 1), date(2023, 11, 13))
    # Maryland's 30 cm and Virginia's 60 cm in one mosaic.
    assert (row["source_resolution_cm_min"], row["source_resolution_cm_max"]) == (30.0, 60.0)
    assert row["model_resolution_cm"] == 30.0 and row["tiles"] == 2
    assert row["west"] < row["east"] and row["south"] < row["north"]
    # Two tiles side by side: the box is two tiles wide, one tall (in metres, roughly).
    assert (row["east"] - row["west"]) > 1.8 * (row["north"] - row["south"]) * 0.78
    assert row["licence"] == "Public domain" and row["run_name"] == "uswas-v3"


def test_a_legacy_record_is_recovered_from_the_catalog_or_reported(tmp_path):
    found, lost = version_of([MD_30]), version_of(["nowhere"])
    out = tmp_path / "old-run"
    write_run(out, {(2100, 28000): record(found), (2101, 28000): record(lost)})
    with pytest.raises(SystemExit, match="--recover"):
        run_inventory.write_inventory(out)

    def naip(bounds, year):
        assert year == 2023 and bounds["west"] < bounds["east"]
        return [Source(MD_30, "2023-09-01", 0.3), Source(VA_60, "2023-11-13", 0.6)]

    with pytest.raises(SystemExit, match="1 imagery versions"):
        run_inventory.write_inventory(out, recover=True, naip=naip)
    rows = pq.read_table(run_inventory.write_inventory(out, recover=True, naip=naip, allow_missing=True)).to_pylist()
    assert [(r["imagery_version"], r["source_item_ids"]) for r in rows] == [(found, [MD_30])]


def test_a_legacy_record_is_recovered_from_the_window_cache(tmp_path):
    version = version_of([MD_30])
    cache = tmp_path / "point-tiles" / "coverage-v3" / "naip2023"
    cache.mkdir(parents=True)
    (cache / "p26918_e1_n2_30cm.manifest.json").write_text(json.dumps({
        "collection": "naip", "year": "2023",
        "sources": [{"item_id": MD_30, "acquisition_datetime": "2023-09-01T16:00:00+00:00"}],
    }))
    out = tmp_path / "old-run"
    write_run(out, {(2100, 28000): record(version)})

    def naip(bounds, year):
        raise AssertionError("the cache answers first")

    rows, missing = run_inventory.inventory_rows(out, recover=True, cache_root=tmp_path / "point-tiles", naip=naip)
    assert not missing and rows[0]["source_item_ids"] == [MD_30]


def test_a_local_catalog_run_recovers_its_sheets(tmp_path):
    catalog = {"collection": "pdok", "epsg": 28992, "year": 2025, "resolution_m": 0.25,
               "attribution": "Beeldmateriaal Nederland / Het Waterschapshuis; PDOK, CC BY 4.0",
               "items": [{"id": "2025_102000_490000", "href": "a.vrt", "datetime": "2025-05-13",
                          "bbox": [102000, 486000, 106000, 490000]},
                         {"id": "2025_106000_490000", "href": "b.vrt", "datetime": "2025-05-13",
                          "bbox": [106000, 486000, 110000, 490000]}]}
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(catalog))
    version = version_of(["2025_102000_490000"], provider="pdok", year=2025)
    out = tmp_path / "nlams"
    (out / "tiles").mkdir(parents=True)
    i, j = int(104000 // TILE_M), int(488000 // TILE_M)
    (out / "plan.json").write_text(json.dumps({"city": "NLAMS", "run": "v7", "epsg": 28992, "tileM": TILE_M,
                                               "resolutionM": 0.3, "imagery": f"local:{path}", "tiles": []}))
    (out / "tiles" / f"{i}_{j}.json").write_text(json.dumps(record(version, run="v7")))
    rows, missing = run_inventory.inventory_rows(out, recover=True)
    assert not missing
    row = rows[0]
    assert row["provider"] == "pdok" and row["source_item_ids"] == ["2025_102000_490000"]
    assert row["source_resolution_cm_min"] == 25.0 and row["licence"] == "CC BY 4.0"
    assert row["attribution"].startswith("Beeldmateriaal")
    assert 52.0 < row["south"] < 52.5 and 4.5 < row["west"] < 5.0


def test_a_tile_record_keeps_its_mosaic_sources():
    bundle = {"tileId": "t", "chipId": "c", "city": "USWAS", "imageryVersion": "naip2023-0123456789ab",
              "provider": "naip", "predictionLayer": {"runId": "run-a", "predictions": []}}
    sources = [{"item_id": MD_30, "acquisition_datetime": "2023-09-01T16:00:00+00:00"}]
    rec = bulk_predict.tile_record({"bundle": bundle, "sources": sources}, context=True)
    assert rec["imagery"] == {"provider": "naip", "sources": sources}
    assert "imagery" not in bulk_predict.tile_record({"bundle": bundle}, context=True)


def test_upload_publishes_the_inventory_before_the_tiles(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bulk_predict, "_gcloud", lambda *args: calls.append(args))
    monkeypatch.setattr(bulk_predict, "run_coverage", lambda out: {"tiles": set(), "epsg": EPSG, "tileM": TILE_M})
    monkeypatch.setattr(bulk_predict, "stage_world_tiles", lambda *a, **k: {"z11_1_2": {"new": 1, "replaced": 0}})
    monkeypatch.setattr(bulk_predict, "load_masks", lambda masks: [])
    out = tmp_path / "USWAS-Run"
    out.mkdir()
    (out / "uswas_predicted_staging.parquet").write_bytes(b"")
    (out / "imagery_inventory.parquet").write_bytes(b"")
    monkeypatch.setattr("pyarrow.parquet.read_table", lambda path: None)
    assert bulk_predict.main(["upload", "--out", str(out), "--city", "USWAS", "--no-freeze"]) == 0
    assert calls[0][-1].endswith("/imagery_inventory/uswas-run.parquet")
    assert calls[1][-1].endswith("/staging/")


def test_a_hand_replaced_scene_names_its_own_provider(tmp_path):
    """DC's NAIP 2023 white fill, replaced in the cache by DC GIS Ortho 2023:
    the version still says naip2023, the row says who the pixels are from."""
    version = version_of(["dcgis-ortho-2023"])
    out = tmp_path / "uswas-fix"
    write_run(out, {(2100, 28000): record(version, sources=[
        {"item_id": "dcgis-ortho-2023", "acquisition_datetime": "2023-05-01T00:00:00+00:00"}])})
    (row,), missing = run_inventory.inventory_rows(out)
    assert not missing
    assert row["provider"] == "dcgis" and row["imagery_version"] == version
    assert row["source_resolution_cm_min"] == 8.0
    assert row["attribution"].startswith("District of Columbia") and row["licence"] == "CC BY 4.0"
