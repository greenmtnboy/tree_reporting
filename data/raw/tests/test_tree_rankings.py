"""The city rankings, built offline from fixture trees by the SQL a refresh runs."""
import re
import tomllib
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from shared.ingest import SPECIES_SENTINELS

RAW = Path(__file__).resolve().parents[1]
STAGES = {
    "tree_ranking_lookups.preql": (
        "ranking_cities", "ranking_city_species", "ranking_trunk_sizes", "ranking_canopy_sizes",
    ),
    "tree_rankings.preql": ("tree_rankings",),
}


@pytest.fixture(scope="module")
def refresh_sql() -> dict[str, str]:
    """Each target's build, planned as `trilogy refresh` plans it: the targets
    already built stay in scope, the ones still to come are hidden."""
    from trilogy import Dialects, Environment
    from trilogy.dialect.config import DuckDBConfig
    from trilogy.execution.state.isolation import hidden_datasources

    out = {}
    for stage, targets in STAGES.items():
        env = Environment(working_path=RAW)
        env.parse((RAW / stage).read_text(encoding="utf-8"))
        executor = Dialects.DUCK_DB.default_executor(
            environment=env, conf=DuckDBConfig(enable_python_datasources=True))
        for i, name in enumerate(targets):
            with hidden_datasources(env, set(targets[i + 1:])):
                out[name] = executor.update_datasource(env.datasources[name], dry_run=True)
    return out


def tree(tree_id, city="A", species="Unknown", dbh=None, crown=None, source="CITY"):
    return dict(tree_id=tree_id, city=city, species=species, data_source=source, latitude=42.0, longitude=-71.0,
                diameter_at_breast_height=dbh, crown_width_m=crown)


def fixture_trees() -> list[dict]:
    species = ["Rare species"] + ["Unusual species"] * 5 + ["Common species"] * 94
    trees = [tree(f"a-{i}", species=name, dbh=40.0 if i < 2 else 0.0, crown=20.0 if i < 2 else None)
             for i, name in enumerate(species)]
    trees.append(tree("a-small", species="Common species", dbh=10.0, crown=5.0))
    trees += [tree(f"a-{s}", species=s) for s in sorted(SPECIES_SENTINELS)]
    # C has only detections: one leads its canopy, two tie to the decimetre.
    trees += [tree("c-wide", "C", "Unknown deciduous", crown=9.04, source="PREDICTED_C"),
              tree("c-tied", "C", "Unknown", crown=8.96, source="PREDICTED_C"),
              tree("c-narrow", "C", "Unknown evergreen", crown=4.0, source="PREDICTED_C"),
              tree("c-named", "C", "Rare species", crown=3.0, source="PREDICTED_C")]
    trees.append(tree("b-1", "B", "Rare species", dbh=float("nan"), crown=-1.0))
    trees.append(tree("b-2", "B", "Rare species", dbh=float("inf"), crown=float("inf")))
    return trees


@pytest.fixture(scope="module")
def ranked(refresh_sql, tmp_path_factory) -> dict[str, dict]:
    files = tmp_path_factory.mktemp("rankings")
    # `Never planted` is a species no tree has: it must not become a row.
    enrichment = [{"species": "Rare species", "tree_form": "conifer"},
                  {"species": "Never planted", "tree_form": "palm"}]
    pq.write_table(pa.Table.from_pylist(fixture_trees()), files / "full_tree_info_v2.parquet")
    pq.write_table(pa.Table.from_pylist(enrichment), files / "tree_enrichment_v2.parquet")
    with duckdb.connect() as con:
        for name, sql in refresh_sql.items():
            select = sql[sql.index("WITH"):].strip().rstrip(";")
            select = re.sub(r"read_parquet\('https[^']*/(\w+)\.parquet'\)",
                            lambda m: f"read_parquet('{(files / m[1]).as_posix()}.parquet')", select)
            select = re.sub(r"uv_run\([^)]*\)", "(SELECT TIMESTAMP '2026-12-21' AS data_updated_through)", select)
            con.execute(f"COPY ({select}) TO '{(files / name).as_posix()}_v2.parquet' (FORMAT parquet)")
    rows = pq.read_table(files / "tree_rankings_v2.parquet").to_pylist()
    assert len({r["tree_id"] for r in rows}) == len(rows)
    return {r["tree_id"]: r for r in rows}


def test_rarity_boundaries(ranked):
    # 101 identified trees in A, so one is under 1% and five under 5%.
    assert ranked["a-0"]["identified_city_count"] == 101
    assert ranked["a-0"]["rarity_tier"] == "rare"
    assert ranked["a-0"]["species_city_share"] == 1 / 101
    assert ranked["a-1"]["rarity_tier"] == "unusual"
    assert ranked["a-1"]["species_city_count"] == 5
    assert ranked["a-6"]["rarity_tier"] == "common"
    assert ranked["b-1"]["rarity_tier"] == "common"
    assert ranked["a-0"]["tree_form"] == "conifer"
    assert ranked["a-1"]["tree_form"] is None


def test_sentinels_have_no_rarity(ranked):
    for sentinel in SPECIES_SENTINELS:
        assert ranked[f"a-{sentinel}"]["rarity_tier"] is None, sentinel
        assert ranked[f"a-{sentinel}"]["species_city_count"] is None, sentinel


def test_equal_sizes_share_a_rank_and_the_next_one_skips(ranked):
    for rank in ("trunk_rank", "canopy_rank"):
        assert [ranked[t][rank] for t in ("a-0", "a-1", "a-small")] == [1, 1, 3]


def test_missing_zero_negative_and_non_finite_sizes_are_unranked(ranked):
    for tree_id in ("a-2", "b-1", "b-2"):
        assert ranked[tree_id]["trunk_rank"] is None, tree_id
        assert ranked[tree_id]["canopy_rank"] is None, tree_id


def test_unnamed_detections_are_left_out_unless_they_lead_the_canopy(ranked):
    assert {t for t in ranked if t.startswith("c-")} == {"c-wide", "c-tied", "c-named"}
    assert ranked["c-wide"]["canopy_rank"] == ranked["c-tied"]["canopy_rank"] == 1
    # The one left out still counts: the named tree is fourth, not third.
    assert ranked["c-named"]["canopy_rank"] == 4


def test_every_other_tree_is_published(ranked):
    assert set(ranked) == {t["tree_id"] for t in fixture_trees()} - {"c-narrow"}


def test_the_trees_are_read_once_and_never_joined_to_themselves(refresh_sql):
    """Either one, over 107M rows, fills the worker's disk (December 2026)."""
    for name, sql in refresh_sql.items():
        assert sql.count("full_tree_info_v2.parquet") == 1, name
        assert not re.search(r'JOIN[^\n]*"tree_id" [^\n]*"tree_id"', sql), name
        assert "tree_id" not in "".join(re.findall(r" JOIN [^\n]*", sql)), name


def test_rankings_jobs_and_input_edges():
    config = tomllib.loads((RAW.parent / "trilogy.toml").read_text(encoding="utf-8"))
    jobs = {j["key"]: j for j in config["cloud"]["job"]}
    assert jobs["refresh-ranking-lookups"]["entrypoint"] == "raw/tree_ranking_lookups.preql"
    assert jobs["refresh-rankings"]["entrypoint"] == "raw/tree_rankings.preql"
    # The platform orders the stages by datasource name: what the first writes
    # the second must read as a root.
    second = (RAW / "tree_rankings.preql").read_text(encoding="utf-8")
    for name in STAGES["tree_ranking_lookups.preql"]:
        assert f"root datasource {name} (" in second, name


def test_the_published_table_is_not_partial():
    """A `partial datasource` builds, but the refresh's staleness check reads
    through its `complete where` and could not plan it (pytrilogy 0.3.606)."""
    text = (RAW / "tree_rankings.preql").read_text(encoding="utf-8")
    assert "\ndatasource tree_rankings (" in text
    assert "partial datasource" not in text
