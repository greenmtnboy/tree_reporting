"""A bulk run's tile records on disk: ``<out>/tiles``.

``bulk_predict predict`` writes *parts*, each about a thousand tiles and never
changed once written:

* ``{part}.detections.parquet``: a row per detection, with its tile's ``i``, ``j``;
* ``{part}.tiles.parquet``: a row per tile, with its status, how many
  detections it has and the rest of its record as JSON. It is written last, so
  a part without one was interrupted and is ignored.

A tile predicted again (``--retry-errors``) is in a later part too, and the last
part wins: part names start with the time they were written.

Runs started before parts have one ``{i}_{j}.json`` per tile. Those are still
read, a run may hold both, and a part wins over a JSON file. ``bulk_predict
compact`` rewrites them.

Size, on Dutch tiles: a detection was ~620 bytes of JSON and is ~21 here.
Values are rounded to what the model can tell apart and stored as decimals, so
they delta-encode (data page v2); species names are dictionaries; and a tile's
detections are sorted by their species candidates, which puts equal names
together. The numbers do not repeat, so a dictionary only makes them larger.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

Key = tuple[int, int]

#: A part is written at this many tiles, or after this long: what a crash loses.
PART_TILES = 1000
PART_SECONDS = 300.0
#: The species candidates a detection keeps, each its own pair of columns.
CANDIDATES = 5
POSITION_DECIMALS = 7  # ~1 cm
SHARE_DECIMALS = 4
CROWN_DECIMALS = 2

DETECTIONS = ".detections.parquet"
TILES = ".tiles.parquet"


class TileState(NamedTuple):
    status: str
    imagery_cache_version: str | None


def legacy_key(path: Path) -> Key | None:
    """The plan tile of a ``{i}_{j}.json`` record, or None for another name."""
    i, _, j = path.stem.partition("_")
    try:
        return int(i), int(j)
    except ValueError:
        return None


def _schemas():
    import pyarrow as pa

    share, position = pa.decimal128(5, SHARE_DECIMALS), pa.decimal128(10, POSITION_DECIMALS)
    detections = pa.schema([
        ("i", pa.int32()), ("j", pa.int32()),
        ("latitude", position), ("longitude", position), ("score", share),
        ("genus", pa.string()), ("genus_confidence", share),
        ("species", pa.string()), ("species_confidence", share),
        ("crown_width_m", pa.decimal128(7, CROWN_DECIMALS)), ("crown_width_method", pa.string()),
        *(field for k in range(1, CANDIDATES + 1)
          for field in ((f"candidate_{k}", pa.string()), (f"candidate_{k}_confidence", share))),
    ])
    tiles = pa.schema([
        ("i", pa.int32()), ("j", pa.int32()), ("status", pa.string()), ("imagery_cache_version", pa.string()),
        ("detections", pa.int32()), ("record", pa.string()),
    ])
    return detections, tiles


def _decimals(column, field_type, *, down: bool = False):
    """*column* (doubles) rounded to the column's scale; *down* never rounds up, so a score
    just under a threshold stays under it."""
    import pyarrow as pa

    floats = column.to_numpy(zero_copy_only=False)
    scale = 10 ** field_type.scale
    # The inner round absorbs the product's own error (0.29 * 100 is 28.999...).
    scaled = np.floor(np.round(floats * scale, 6)) if down else np.round(floats * scale)
    return pa.array(scaled / scale, pa.float64(), from_pandas=True).cast(field_type)


def _doubles(column, scale: int) -> np.ndarray:
    """A decimal column as the nearest doubles, null as NaN (arrow's own cast is an ulp off)."""
    import pyarrow as pa

    return np.round(column.cast(pa.float64()).to_numpy(zero_copy_only=False), scale)


def _as_doubles(table):
    import pyarrow as pa

    for k, field in enumerate(table.schema):
        if pa.types.is_decimal(field.type):
            values = pa.array(_doubles(table[field.name], field.type.scale), pa.float64(), from_pandas=True)
            table = table.set_column(k, field.name, values)
    return table


def detection_table(tiles: Iterable[tuple[Key, list[dict[str, Any]]]]):
    """Detections as ``predict`` records them, in a part's columns with plain doubles for numbers."""
    import pyarrow as pa

    keys: list[Key] = []
    found: list[dict[str, Any]] = []
    for key, predictions in tiles:
        if any(len(p.get("speciesTop") or []) > CANDIDATES for p in predictions):
            raise ValueError(f"tile {key} has detections with more than {CANDIDATES} species candidates")
        keys += [key] * len(predictions)
        found += predictions

    def candidate(prediction: dict[str, Any], field: str, k: int) -> Any:
        names, values = prediction.get("speciesTop") or [], prediction.get(field) or []
        return values[k] if len(values) == len(names) > k else None

    values: dict[str, list[Any]] = {
        "i": [i for i, _ in keys], "j": [j for _, j in keys],
        "latitude": [p["latitude"] for p in found], "longitude": [p["longitude"] for p in found],
        "score": [p["centerConfidence"] for p in found],
        "genus": [p.get("genus") for p in found], "genus_confidence": [p.get("genusConfidence") for p in found],
        "species": [p.get("species") for p in found],
        "species_confidence": [p.get("speciesConfidence") for p in found],
        "crown_width_m": [p.get("modelCrownWidthM") for p in found],
        "crown_width_method": [p.get("modelCrownWidthMethod") for p in found],
    }
    for k in range(CANDIDATES):
        values[f"candidate_{k + 1}"] = [candidate(p, "speciesTop", k) for p in found]
        values[f"candidate_{k + 1}_confidence"] = [candidate(p, "speciesTopConfidence", k) for p in found]
    return pa.table({
        f.name: pa.array(values[f.name], pa.float64() if pa.types.is_decimal(f.type) else f.type)
        for f in _schemas()[0]
    })


def _write(table, target: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    names = [f.name for f in table.schema if pa.types.is_string(f.type)]
    # Outside tiles/ until whole, so neither a reader nor a sync sees half a file.
    partial = target.parent.parent / f".{target.name}.partial"
    pq.write_table(
        table, partial, version="2.6", data_page_version="2.0", compression="zstd", compression_level=9,
        store_decimal_as_integer=True, use_dictionary=names,
        column_encoding={f.name: "DELTA_BINARY_PACKED" for f in table.schema if f.name not in names},
    )
    os.replace(partial, target)


def _sort_key(prediction: dict[str, Any]) -> tuple:
    return (tuple(str(n or "") for n in prediction.get("speciesTop") or [prediction.get("species")]),
            -float(prediction["centerConfidence"]))


def write_part(directory: Path, records: dict[Key, dict[str, Any]], stamp_ns: int | None = None) -> str:
    """Write *records* (tile -> record, as ``bulk_predict.tile_record`` makes them) as one part."""
    import pyarrow as pa

    detection_schema, tile_schema = _schemas()
    sorted_tiles, tiles = [], []
    for key in sorted(records):
        record = dict(records[key])
        layer = record.get("predictionLayer")
        predictions = sorted((layer or {}).get("predictions") or [], key=_sort_key)
        if layer is not None:
            record["predictionLayer"] = {k: v for k, v in layer.items() if k != "predictions"}
        sorted_tiles.append((key, predictions))
        tiles.append({
            "i": key[0], "j": key[1], "status": record["status"],
            "imagery_cache_version": record.get("imageryCacheVersion"), "detections": len(predictions),
            "record": json.dumps(record, separators=(",", ":")),
        })
    doubles = detection_table(sorted_tiles).combine_chunks()
    arrays = [
        _decimals(doubles[f.name], f.type, down=f.name == "score") if pa.types.is_decimal(f.type) else doubles[f.name]
        for f in detection_schema
    ]
    directory.mkdir(parents=True, exist_ok=True)
    part = f"{stamp_ns if stamp_ns is not None else time.time_ns():020d}-{uuid.uuid4().hex[:8]}"
    _write(pa.table(arrays, schema=detection_schema), directory / f"{part}{DETECTIONS}")
    _write(pa.Table.from_pylist(tiles, schema=tile_schema), directory / f"{part}{TILES}")
    return part


class PartWriter:
    """Collects tile records and writes them as parts. Use as a context manager:
    what is still in hand is written however the block ends."""

    def __init__(self, directory: Path, *, write=write_part):
        self.directory = directory
        self.write = write
        self.records: dict[Key, dict[str, Any]] = {}
        self.since = time.monotonic()

    def add(self, key: Key, record: dict[str, Any]) -> None:
        if not self.records:
            self.since = time.monotonic()
        self.records[key] = record

    def flush_if_due(self) -> None:
        if len(self.records) >= PART_TILES or time.monotonic() - self.since >= PART_SECONDS:
            self.flush()

    def flush(self) -> None:
        if self.records:
            self.write(self.directory, self.records)
            self.records = {}

    def __enter__(self) -> PartWriter:
        return self

    def __exit__(self, *_: object) -> None:
        self.flush()


class TileStore:
    """The tile records under *directory* as they are now: parts and older JSON files."""

    def __init__(self, directory: Path):
        import pyarrow.parquet as pq

        self.directory = Path(directory)
        self.parts = sorted(p.name.removesuffix(TILES) for p in self.directory.glob(f"*{TILES}"))
        self.states: dict[Key, TileState] = {}
        self._part_of: dict[Key, str] = {}
        for part in self.parts:
            table = pq.read_table(self.directory / f"{part}{TILES}",
                                  columns=["i", "j", "status", "imagery_cache_version"])
            for i, j, status, version in zip(*(c.to_pylist() for c in table.columns)):
                self.states[(i, j)] = TileState(status, version)
                self._part_of[(i, j)] = part
        #: JSON records no part has replaced. Only reviewer exports have names that are no tile.
        self.legacy: list[tuple[Key | None, Path]] = [
            (key, path) for path in sorted(self.directory.glob("*.json"))
            if (key := legacy_key(path)) is None or key not in self._part_of
        ]
        self._legacy_keys = {key for key, _ in self.legacy}

    def __contains__(self, key: Key) -> bool:
        return key in self._part_of or key in self._legacy_keys

    def state(self, key: Key) -> TileState | None:
        """A tile's status, or None when it has no record. Reads the file of a JSON record."""
        if key in self.states:
            return self.states[key]
        if key not in self._legacy_keys:
            return None
        record = json.loads((self.directory / f"{key[0]}_{key[1]}.json").read_text(encoding="utf-8"))
        return TileState(record.get("status"), record.get("imageryCacheVersion"))

    def records(self, *, detections: bool = True, min_score: float | None = None,
                ) -> Iterator[tuple[Key | None, dict[str, Any]]]:
        """Every tile's record, one part in memory at a time. *detections* False
        leaves them out; *min_score* keeps those at or above it."""
        for key, path in self.legacy:
            record = json.loads(path.read_text(encoding="utf-8"))
            layer = record.get("predictionLayer") or {}
            if not detections:
                layer.pop("predictions", None)
            elif min_score is not None and "predictions" in layer:
                layer["predictions"] = [p for p in layer["predictions"] if float(p["centerConfidence"]) >= min_score]
            yield key, record
        for part in self.parts:
            current = self._part_records(part)
            if detections and current:
                for record in current.values():
                    if "predictionLayer" in record:
                        record["predictionLayer"]["predictions"] = []
                for key, prediction in self._predictions(part, min_score):
                    if key in current:
                        current[key]["predictionLayer"]["predictions"].append(prediction)
            yield from current.items()

    def tables(self, *, min_score: float | None = None) -> Iterator[tuple[list[tuple[Key | None, dict[str, Any]]], Any]]:
        """The detections as tables, a part (or a thousand JSON records) at a time:
        (the tiles' keys and records without detections, their detections in
        ``detection_table``'s columns plus ``tile``, the row's place in that list)."""
        import pyarrow as pa

        for start in range(0, len(self.legacy), PART_TILES):
            tiles, found = [], []
            for key, path in self.legacy[start:start + PART_TILES]:
                record = json.loads(path.read_text(encoding="utf-8"))
                predictions = (record.get("predictionLayer") or {}).pop("predictions", None) or []
                found.append(((len(tiles), 0), [
                    p for p in predictions if min_score is None or float(p["centerConfidence"]) >= min_score]))
                tiles.append((key, record))
            table = detection_table(found)
            yield tiles, table.append_column("tile", table["i"])
        for part in self.parts:
            tiles = [(key, record) for key, record in self._part_records(part).items()]
            if not tiles:
                continue
            table = self._detections(part, min_score)
            code = lambda i, j: (np.asarray(i, dtype=np.int64) << 32) + np.asarray(j, dtype=np.int64)  # noqa: E731
            known = code(*zip(*(key for key, _ in tiles)))
            order = np.argsort(known)
            rows = code(table["i"].to_numpy(), table["j"].to_numpy())
            place = np.minimum(np.searchsorted(known[order], rows), len(known) - 1)
            table = table.append_column("tile", pa.array(order[place], pa.int32()))
            yield tiles, table.filter(pa.array(known[order][place] == rows))  # a later part has the other tiles

    def _part_records(self, part: str) -> dict[Key, dict[str, Any]]:
        """The records of the tiles this part is the last to hold."""
        import pyarrow.parquet as pq

        tiles = pq.read_table(self.directory / f"{part}{TILES}", columns=["i", "j", "record"])
        return {
            (i, j): json.loads(record) for i, j, record in zip(*(c.to_pylist() for c in tiles.columns))
            if self._part_of[(i, j)] == part
        }

    def _detections(self, part: str, min_score: float | None):
        import pyarrow as pa
        import pyarrow.parquet as pq

        table = _as_doubles(pq.read_table(self.directory / f"{part}{DETECTIONS}"))
        if min_score is not None:
            table = table.filter(pa.array(table["score"].to_numpy() >= min_score))
        return table

    def _predictions(self, part: str, min_score: float | None) -> Iterable[tuple[Key, dict[str, Any]]]:
        table = self._detections(part, min_score)
        c = {name: table[name].to_pylist() for name in table.column_names}
        names = [c[f"candidate_{k}"] for k in range(1, CANDIDATES + 1)]
        shares = [c[f"candidate_{k}_confidence"] for k in range(1, CANDIDATES + 1)]
        for n in range(table.num_rows):
            yield (c["i"][n], c["j"][n]), {
                "latitude": c["latitude"][n], "longitude": c["longitude"][n],
                "genus": c["genus"][n], "species": c["species"][n],
                "speciesConfidence": c["species_confidence"][n], "genusConfidence": c["genus_confidence"][n],
                "speciesTop": [v[n] for v in names if v[n] is not None],
                "speciesTopConfidence": [v[n] for v in shares if v[n] is not None],
                "centerConfidence": c["score"][n],
                "modelCrownWidthM": c["crown_width_m"][n], "modelCrownWidthMethod": c["crown_width_method"][n],
            }


def compact(directory: Path, *, delete: bool = False) -> tuple[int, int, int]:
    """Rewrite the JSON records as parts: (tiles, bytes read, bytes written).
    *delete* removes each JSON file once its part is written and read back."""
    import pyarrow.parquet as pq

    # Stamped before every part predict writes, so a tile predicted since keeps its newer record.
    store = TileStore(directory)
    legacy = [(key, path) for key, path in store.legacy if key is not None]
    legacy.sort()
    if delete:  # left by an earlier compact without --delete, or predicted again since
        for path in directory.glob("*.json"):
            if legacy_key(path) in store.states:
                path.unlink()
    before = after = 0
    for start in range(0, len(legacy), PART_TILES):
        chunk = legacy[start:start + PART_TILES]
        records = {key: json.loads(path.read_text(encoding="utf-8")) for key, path in chunk}
        part = write_part(directory, records, stamp_ns=start)
        written = pq.read_table(directory / f"{part}{TILES}", columns=["detections"])["detections"].to_pylist()
        rows = pq.read_table(directory / f"{part}{DETECTIONS}").num_rows
        expected = sum(len((r.get("predictionLayer") or {}).get("predictions") or []) for r in records.values())
        if len(written) != len(chunk) or not sum(written) == rows == expected:
            raise ValueError(f"{part} does not hold what its {len(chunk)} JSON records do")
        before += sum(path.stat().st_size for _, path in chunk)
        after += sum((directory / f"{part}{kind}").stat().st_size for kind in (DETECTIONS, TILES))
        if delete:
            for _, path in chunk:
                path.unlink()
    return len(legacy), before, after
