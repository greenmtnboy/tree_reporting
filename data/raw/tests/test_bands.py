"""Cities built in latitude bands (tools/sync_bands.py): written, scheduled, ordered, whole."""

from __future__ import annotations

import re
import sys
import tomllib
from functools import cache
from pathlib import Path

import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = RAW_DIR.parent
sys.path.insert(0, str(RAW_DIR))
sys.path.insert(0, str(RAW_DIR / "tools"))

import sync_bands  # noqa: E402
from city_manifest import load_all  # noqa: E402

BANDED = [c for c in load_all() if c.bands]
BANDS = [(c, n) for c in BANDED for n in range(1, len(c.bands) + 2)]


def name(value) -> str:
    return getattr(value, "code", None) or str(value)


@cache
def parsed(path: Path):
    from trilogy import Environment

    env = Environment(working_path=path.parent)
    env.parse(path.read_text(encoding="utf-8"))
    return env


@cache
def jobs() -> dict[str, dict]:
    config = tomllib.loads((DATA_DIR / "trilogy.toml").read_text(encoding="utf-8"))
    return {job["key"]: job for job in config["cloud"]["job"]}


def managed(env) -> set[str]:
    return {name.split(".")[-1] for name, ds in env.datasources.items() if not ds.is_root}


def join_model(city) -> Path:
    return city.path.with_name(f"{city.slug}_tree_join.preql")


def test_the_generator_has_nothing_to_write():
    files = sync_bands.planned()
    stale = [p.name for p, text in files.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    assert not stale and not sync_bands.leftovers(files), f"run tools/sync_cities.py; {stale}"


@pytest.mark.parametrize("city", BANDED, ids=name)
def test_the_bands_cover_the_city_once(city):
    """Each cut ends one band and starts the next, and the outer two are open."""
    edges = [sync_bands.limits(city, n) for n in range(1, len(city.bands) + 2)]
    assert edges[0][0] is None and edges[-1][1] is None
    assert [high for _, high in edges[:-1]] == [low for low, _ in edges[1:]] == city.bands


@pytest.mark.parametrize("city, n", BANDS, ids=name)
def test_a_band_reads_past_its_cuts_and_publishes_inside_them(city, n):
    path = city.path.with_name(f"{city.slug}_band{n}.preql")
    text = path.read_text(encoding="utf-8")
    low, high = sync_bands.limits(city, n)
    sources = text.count("root partial datasource ")
    for cut, reads, keeps in ((low, ">=", -sync_bands.MARGIN), (high, "<", sync_bands.MARGIN)):
        if cut is None:
            continue
        assert len(re.findall(rf"raw_latitude {reads} {round(cut + keeps, 4)}\b", text)) == sources
        assert len(re.findall(rf"(?<!raw_)latitude {reads} {cut}\b", text)) == 1
    assert managed(parsed(path)) == {f"{city.slug}_band{n}_tree_info"}


@pytest.mark.parametrize("city", BANDED, ids=name)
def test_the_join_is_ordered_after_every_band_and_before_the_derived_job(city):
    """The platform orders a tick by datasource name: each band's output is a
    root here, and this job's output is the derived model's root."""
    numbers = range(1, len(city.bands) + 2)
    env = parsed(join_model(city))
    assert managed(env) == {f"{city.slug}_tree_info"}
    roots = {name.split(".")[-1] for name, ds in env.datasources.items() if ds.is_root}
    assert {f"{city.slug}_band{n}_tree_info" for n in numbers} <= roots
    table = jobs()
    main = table[f"city-{city.lc}"]
    assert main["entrypoint"] == join_model(city).relative_to(DATA_DIR).as_posix()
    for n in numbers:
        band = table[f"band{n}-{city.lc}"]
        assert band["entrypoint"] == f"raw/{city.lc}/{city.slug}_band{n}.preql"
        assert band["schedule"] == main["schedule"] == table[f"derived-{city.lc}"]["schedule"]
    assert f"band{len(city.bands) + 2}-{city.lc}" not in table


@pytest.mark.parametrize("city", BANDED, ids=name)
def test_the_join_reads_every_band_and_publishes_the_models_columns(city):
    text = join_model(city).read_text(encoding="utf-8")
    listed = text[text.index(f"root datasource {city.lc}_bands ("):]
    listed = listed[:listed.index("];")]
    assert re.findall(r"_band(\d+)_v", listed) == [str(n) for n in range(1, len(city.bands) + 2)]
    assert f"'{city.code}:{len(city.bands) + 1}'" in text, "the probe watches every band"

    def columns(path: Path) -> set[str]:
        env = parsed(path)
        (target,) = [ds for key, ds in env.datasources.items() if key.split(".")[-1] == f"{city.slug}_tree_info"]
        return {str(c.alias) for c in target.columns}

    assert columns(join_model(city)) == columns(city.path.with_name(f"{city.slug}_tree_info.preql"))


@pytest.mark.parametrize("city", BANDED, ids=name)
def test_a_cut_is_the_edge_of_a_map_block_row(city):
    """A band is whole rows of the world's z12 blocks: each cut is a row's north
    edge, a tree just south of it is in that row, and one just north is not."""
    from city_manifest import block_row

    for y, cut in zip(city.block_rows, reversed(city.bands)):
        assert block_row(cut - 1e-6) == y and block_row(cut + 1e-6) == y - 1


def test_rows_are_split_before_the_row_that_would_overflow():
    import split_city
    from collections import Counter

    counts = Counter({10: 3, 11: 3, 12: 1, 13: 4, 14: 2})
    assert split_city.split(counts, 7) == [13]
    assert split_city.split(counts, 6) == [12, 14]
    with pytest.raises(SystemExit):
        split_city.split(counts, 3)


def test_a_source_the_generator_cannot_cut_is_refused():
    city = BANDED[0]
    text = city.path.with_name(f"{city.slug}_tree_info.preql").read_text(encoding="utf-8")
    uncut = text + "\nroot partial datasource extra extends tree_partition ()\nfile `x.parquet`;\n"
    with pytest.raises(ValueError, match="does not know how to cut"):
        sync_bands.band(city, uncut, 1)
