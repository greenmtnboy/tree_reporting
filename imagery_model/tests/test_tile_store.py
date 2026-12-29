import json

import duckdb
import pyarrow.parquet as pq
import pytest

from tree_predictions import bulk_predict, tile_store
from tree_predictions.tile_store import DETECTIONS, TILES, PartWriter, TileStore, compact, write_part


def detection(score=0.5, species="Acer rubrum", **extra):
    return {
        "latitude": 52.106007824307056, "longitude": 4.2702570060904295, "genus": (species or "").split(" ")[0],
        "species": species, "speciesConfidence": 0.1726786196231842, "genusConfidence": 0.18497149646282196,
        "speciesTop": [species, "Malus genus"], "speciesTopConfidence": [0.1726786196231842, 0.04709123820066452],
        "centerConfidence": score, "modelCrownWidthM": 4.309672832489014, "modelCrownWidthMethod": "model_crown_head",
        **extra,
    }


def record(*predictions):
    return {
        "status": "ok", "context": True, "contextMarginPx": 64, "imageryCacheVersion": "coverage-v3",
        "tileId": "NLAMS-t", "chipId": "t", "city": "NLAMS", "imageryVersion": "pdok2025-1",
        "imagery": {"provider": "pdok", "sources": [{"item_id": "s", "acquisition_datetime": "2025-05-13"}]},
        "predictionLayer": {"runId": "v7", "checkpointSha256": "c", "predictions": list(predictions)},
    }


def test_a_part_gives_back_its_records_rounded(tmp_path):
    bare = detection(0.2, genus=None, species=None, speciesConfidence=None, genusConfidence=None, speciesTop=[],
                     speciesTopConfidence=[], modelCrownWidthM=None, modelCrownWidthMethod=None)
    error = {"status": "error", "error": "ValueError: bad chip"}
    write_part(tmp_path, {(3, -4): record(detection(), bare), (1, 1): error, (2, 1): record()})
    records = dict(TileStore(tmp_path).records())
    assert list(records) == [(1, 1), (2, 1), (3, -4)]
    assert records[(1, 1)] == error and records[(2, 1)] == record()
    read = records[(3, -4)]
    named, unnamed = sorted(read["predictionLayer"]["predictions"], key=lambda p: -p["centerConfidence"])
    assert named == {
        "latitude": 52.1060078, "longitude": 4.270257, "genus": "Acer", "species": "Acer rubrum",
        "speciesConfidence": 0.1727, "genusConfidence": 0.185, "speciesTop": ["Acer rubrum", "Malus genus"],
        "speciesTopConfidence": [0.1727, 0.0471], "centerConfidence": 0.5,
        "modelCrownWidthM": 4.31, "modelCrownWidthMethod": "model_crown_head",
    }
    assert unnamed == {**bare, "latitude": 52.1060078, "longitude": 4.270257}
    assert {k: v for k, v in read.items() if k != "predictionLayer"} == {
        k: v for k, v in record().items() if k != "predictionLayer"}


def test_rounding_never_lifts_a_score_over_a_threshold(tmp_path):
    scores = [0.16999, 0.17, 0.1700001, 0.29, 0.58]
    write_part(tmp_path, {(0, 0): record(*map(detection, scores))})
    store = TileStore(tmp_path)
    read = lambda **k: sorted(p["centerConfidence"] for _, r in store.records(**k)  # noqa: E731
                              for p in r["predictionLayer"]["predictions"])
    assert read() == [0.1699, 0.17, 0.17, 0.29, 0.58]
    assert read(min_score=0.17) == [0.17, 0.17, 0.29, 0.58]
    assert "predictions" not in next(store.records(detections=False))[1]["predictionLayer"]


def test_the_last_part_wins_and_a_part_wins_over_json(tmp_path):
    (tmp_path / "0_0.json").write_text(json.dumps({"status": "error", "error": "json"}))
    (tmp_path / "0_1.json").write_text(json.dumps(record(detection(0.3), detection(0.1))))
    write_part(tmp_path, {(0, 0): record(detection(0.4)), (0, 2): record(detection(0.6))}, stamp_ns=1)
    write_part(tmp_path, {(0, 0): record(detection(0.7))}, stamp_ns=2)
    store = TileStore(tmp_path)
    scores = {k: [p["centerConfidence"] for p in r["predictionLayer"]["predictions"]]
              for k, r in store.records(min_score=0.2)}
    assert scores == {(0, 0): [0.7], (0, 1): [0.3], (0, 2): [0.6]}
    assert store.state((0, 0)).status == "ok" and store.state((0, 1)).status == "ok"
    assert store.state((9, 9)) is None and (9, 9) not in store


def test_an_interrupted_part_is_not_read(tmp_path):
    part = write_part(tmp_path, {(0, 0): record(detection())})
    (tmp_path / f"{part}{TILES}").unlink()  # died between its two files
    assert not list(TileStore(tmp_path).records()) and (0, 0) not in TileStore(tmp_path)


def test_a_writer_keeps_what_it_holds_when_the_batch_dies(tmp_path, monkeypatch):
    monkeypatch.setattr(tile_store, "PART_TILES", 2)
    with pytest.raises(KeyboardInterrupt), PartWriter(tmp_path / "tiles") as parts:
        for j in range(5):
            parts.add((0, j), record(detection()))
            parts.flush_if_due()
        assert len(TileStore(tmp_path / "tiles").parts) == 2
        raise KeyboardInterrupt
    assert len(TileStore(tmp_path / "tiles").states) == 5
    assert [p.name for p in tmp_path.iterdir()] == ["tiles"]  # no partial file left


def test_parts_are_v2_delta_encoded_and_sorted_by_species(tmp_path):
    part = write_part(tmp_path, {(0, 0): record(*(
        detection(0.3 + n / 100, species) for n, species in enumerate(["Tilia cordata", "Acer rubrum"] * 4)))})
    path = tmp_path / f"{part}{DETECTIONS}"
    group = pq.ParquetFile(path).metadata.row_group(0)
    encodings = {group.column(k).path_in_schema: group.column(k).encodings for k in range(group.num_columns)}
    assert "DELTA_BINARY_PACKED" in encodings["latitude"] and "DELTA_BINARY_PACKED" in encodings["score"]
    assert "RLE_DICTIONARY" in encodings["candidate_1"]
    # What an analyst reads with, and the order names compress in.
    rows = duckdb.sql(f"select species, score::double from read_parquet('{path.as_posix()}')").fetchall()
    assert rows == sorted(rows, key=lambda r: (r[0], -r[1])) and len(rows) == 8


def test_compact_rewrites_json_and_deletes_it_only_when_asked(tmp_path, capsys):
    tiles = tmp_path / "tiles"
    tiles.mkdir()
    for j in range(3):
        (tiles / f"0_{j}.json").write_text(json.dumps(record(detection(), detection(0.2))))
    (tiles / "0_3.json").write_text(json.dumps({"status": "skipped"}))
    write_part(tiles, {(0, 2): record(detection(0.9))})  # predicted again since: must stay the newest
    before = {k: r["status"] for k, r in TileStore(tiles).records()}
    assert bulk_predict.main(["compact", "--out", str(tmp_path)]) == 0
    assert len(list(tiles.glob("*.json"))) == 4 and not TileStore(tiles).legacy
    assert compact(tiles, delete=True)[0] == 0
    assert not list(tiles.glob("*.json"))
    after = dict(TileStore(tiles).records())
    assert {k: r["status"] for k, r in after.items()} == before
    assert [p["centerConfidence"] for p in after[(0, 2)]["predictionLayer"]["predictions"]] == [0.9]
    assert len(after[(0, 0)]["predictionLayer"]["predictions"]) == 2


def test_tables_hold_what_records_do(tmp_path):
    """The columnar read: JSON and parts alike, each tile once, from its last part."""
    (tmp_path / "0_1.json").write_text(json.dumps(record(detection(0.3), detection(0.1))))
    (tmp_path / "0_5.json").write_text(json.dumps({"status": "skipped"}))
    write_part(tmp_path, {(0, 0): record(detection(0.4)), (-1, 2): record(detection(0.6))}, stamp_ns=1)
    write_part(tmp_path, {(0, 0): record(detection(0.7), detection(0.8))}, stamp_ns=2)
    store = TileStore(tmp_path)
    found = {}
    for tiles, table in store.tables(min_score=0.2):
        for key, _ in tiles:
            assert key not in found
            found[key] = []
        for tile, score in zip(table["tile"].to_pylist(), table["score"].to_pylist()):
            found[tiles[tile][0]].append(score)
    assert {k: sorted(v) for k, v in found.items()} == {
        (0, 1): [0.3], (0, 5): [], (-1, 2): [0.6], (0, 0): [0.7, 0.8]}
