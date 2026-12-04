"""What a city build publishes once approved tree reports are applied.

The SF model's own build SQL -- planned by pytrilogy exactly as `trilogy
refresh` plans a stale target, the way test_satellite_reconciliation.py does
-- run against fixture rows for its python sources, with
tree_modification_info.py's output repointed at a fixture of resolved reports.
The reports land after the cluster merge, on the tree the reporter saw:

* a corrected species or DBH replaces the merged value;
* a DBH reported unknown publishes as null;
* a corrected position moves the tree;
* a tree reported gone is not published, and neither is anything its cluster
  absorbed;
* a report for a tree this city does not have adds nothing (the partial merge
  is a LEFT join, not a FULL one).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))

MODEL = RAW_DIR / "ussfo" / "sf_tree_info.preql"

P1 = (37.7700, -122.4200)
P2 = (37.7750, -122.4250)
P3 = (37.7800, -122.4300)
P4 = (37.7850, -122.4350)
P5 = (37.7900, -122.4400)
P6 = (37.7950, -122.4450)
NUDGE = 0.000012  # ~1.3 m of latitude
MOVED = (P2[0] + 0.00003, P2[1])  # ~3 m north of where the city put sf-2

# (tree_id, data_source, species, dbh, point)
MUNICIPAL = [
    ("sf-1", "SF_OPENDATA", "Quercus agrifolia", 20.0, P1),
    ("sf-2", "SF_OPENDATA", "Unknown", None, P2),
    ("sf-3", "SF_OPENDATA", "Acer rubrum", 9.0, P3),
    ("sf-4", "SF_OPENDATA", "Pinus radiata", 12.0, P4),
    ("sf-5", "SF_OPENDATA", "Ficus microcarpa", 50.0, P6),
]
COMMUNITY = [("community-x", "COMMUNITY_USSFO", "Acer rubrum", None, P5)]
OSM = [("osm-1", "OSM_USSFO", None, None, (P3[0] + NUDGE, P3[1]))]  # absorbed by sf-3
# A tree's own name, as an ingest that declares proper names would emit it.
SOURCE_NAMES = {"sf-2": "Lone Pine", "sf-5": "Big Fig"}
# (tree_id, species, dbh, dbh_unknown, latitude, longitude, missing,
#  tree_name, significance, significance_source), as tree_modification_info.py
# emits them; '' is a cleared field.
REPORTS = [
    ("sf-1", "Quercus lobata", 22.5, False, None, None, False,
     "The Senator", "Planted at the city's founding.", "https://example.org/register"),
    ("sf-2", None, None, False, MOVED[0], MOVED[1], False, None, None, None),
    ("sf-3", None, None, False, None, None, True, None, None, None),
    ("community-x", "Acer saccharum", None, False, None, None, False, None, "Survived the 1906 fire.", None),
    ("sf-5", None, None, True, None, None, False, "", None, None),
    ("nyc-999", "Ulmus americana", 4.0, False, 40.7, -74.0, False, "Elsewhere Elm", None, None),
]


def write_rows(conn, path: Path, rows) -> None:
    conn.execute("DROP TABLE IF EXISTS src")
    conn.execute(
        """CREATE TABLE src (tree_id VARCHAR, city VARCHAR, data_source VARCHAR, species VARCHAR,
        tree_name VARCHAR, plant_date DATE, diameter_at_breast_height DOUBLE, latitude DOUBLE,
        longitude DOUBLE, submission_photo_url VARCHAR, cultivar VARCHAR, crown_width_m DOUBLE)"""
    )
    if rows:
        conn.executemany(
            "INSERT INTO src VALUES (?, 'USSFO', ?, ?, ?, NULL, ?, ?, ?, NULL, NULL, NULL)",
            [(tree_id, source, species, SOURCE_NAMES.get(tree_id), dbh, *point)
             for tree_id, source, species, dbh, point in rows],
        )
    conn.execute(f"COPY src TO '{path.as_posix()}' (FORMAT PARQUET)")


def write_reports(conn, path: Path, rows) -> None:
    conn.execute("DROP TABLE IF EXISTS mods")
    conn.execute(
        "CREATE TABLE mods (tree_id VARCHAR, species VARCHAR, diameter_at_breast_height DOUBLE, "
        "dbh_unknown BOOLEAN, latitude DOUBLE, longitude DOUBLE, missing BOOLEAN, "
        "tree_name VARCHAR, significance VARCHAR, significance_source VARCHAR)"
    )
    conn.executemany("INSERT INTO mods VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    conn.execute(f"COPY mods TO '{path.as_posix()}' (FORMAT PARQUET)")


@pytest.fixture(scope="module")
def published(tmp_path_factory) -> dict[str, dict]:
    import duckdb
    from trilogy import Dialects, Environment
    from trilogy.dialect.config import DuckDBConfig

    tmp = tmp_path_factory.mktemp("modifications")
    conn = duckdb.connect()
    fixtures = {
        "sf_tree_info.py": tmp / "municipal.parquet",
        "community_tree_info.py": tmp / "community.parquet",
        "satellite_tree_info.py": tmp / "satellite.parquet",
        "predicted_tree_info.py": tmp / "predicted.parquet",
        "ussfo_osm_staging.parquet": tmp / "osm.parquet",
        "tree_modification_info.py": tmp / "reports.parquet",
    }
    write_rows(conn, fixtures["sf_tree_info.py"], MUNICIPAL)
    write_rows(conn, fixtures["community_tree_info.py"], COMMUNITY)
    write_rows(conn, fixtures["satellite_tree_info.py"], [])
    write_rows(conn, fixtures["predicted_tree_info.py"], [])
    write_rows(conn, fixtures["ussfo_osm_staging.parquet"], OSM)
    write_reports(conn, fixtures["tree_modification_info.py"], REPORTS)

    env = Environment(working_path=MODEL.parent)
    env.parse(MODEL.read_text(encoding="utf-8"))
    executor = Dialects.DUCK_DB.default_executor(
        environment=env, conf=DuckDBConfig(enable_python_datasources=True)
    )
    sql = executor.update_datasource(env.datasources["sf_tree_info"], dry_run=True)
    sql = re.sub(r'^.*?INSERT INTO "[^"]*"\s*', "", sql, count=1, flags=re.S)
    assert sql.lstrip().upper().startswith("WITH"), sql[:200]
    probe = (
        "(SELECT TIMESTAMPTZ '2026-01-01 00:00:00+00' AS data_updated_through, "
        "TIMESTAMPTZ '2026-01-01 00:00:00+00' AS ussfo_community_data_updated_through, "
        "TIMESTAMPTZ '2026-01-01 00:00:00+00' AS ussfo_satellite_data_updated_through, "
        "TIMESTAMPTZ '2026-01-01 00:00:00+00' AS ussfo_predicted_data_updated_through)"
    )

    def repoint(match: re.Match) -> str:
        script = Path(match.group(1)).name
        if script in fixtures:
            return f"read_parquet('{fixtures[script].as_posix()}')"
        assert script.endswith(("_update_time.py", "_probe.py")), script
        return probe

    sql = re.sub(r"uv_run\('([^']+)'(?:,\s*args := '(?:[^']|'')*')?\)", repoint, sql)
    sql = re.sub(
        r"read_parquet\('[^']*ussfo_osm_staging\.parquet[^']*'\)",
        f"read_parquet('{fixtures['ussfo_osm_staging.parquet'].as_posix()}')",
        sql,
    )
    assert "uv_run" not in sql and "storage.googleapis.com" not in sql, sql
    result = conn.execute(sql)
    columns = [d[0] for d in result.description]
    return {row["tree_id"]: row for row in (dict(zip(columns, r)) for r in result.fetchall())}


def test_only_the_trees_still_standing_publish(published):
    assert set(published) == {"sf-1", "sf-2", "sf-4", "sf-5", "community-x"}, (
        "sf-3 was reported gone and osm-1 was its duplicate; nyc-999 is not an SF tree"
    )


def test_a_corrected_species_and_dbh_replace_the_merged_values(published):
    row = published["sf-1"]
    assert row["species"] == "Quercus lobata"
    assert row["diameter_at_breast_height"] == 22.5
    assert (float(row["latitude"]), float(row["longitude"])) == P1


def test_a_dbh_reported_unknown_publishes_as_null(published):
    row = published["sf-5"]
    assert row["diameter_at_breast_height"] is None
    assert row["species"] == "Ficus microcarpa", "clearing the DBH leaves the rest of the row alone"


def test_a_corrected_position_moves_the_tree(published):
    row = published["sf-2"]
    assert (float(row["latitude"]), float(row["longitude"])) == MOVED
    assert row["species"] == "Unknown", "a report that leaves the species alone keeps the source's"


def test_a_report_corrects_a_community_tree_too(published):
    assert published["community-x"]["species"] == "Acer saccharum"


def test_an_unreported_tree_is_untouched(published):
    row = published["sf-4"]
    assert (row["species"], row["diameter_at_breast_height"], float(row["latitude"])) == ("Pinus radiata", 12.0, P4[0])
    assert (row["tree_name"], row["significance"], row["significance_source"]) == (None, None, None)


def test_a_report_names_a_tree_and_says_why(published):
    row = published["sf-1"]
    assert row["tree_name"] == "The Senator"
    assert row["significance"] == "Planted at the city's founding."
    assert row["significance_source"] == "https://example.org/register"


def test_a_significance_without_a_name(published):
    row = published["community-x"]
    assert (row["tree_name"], row["significance"]) == (None, "Survived the 1906 fire.")


def test_a_cleared_name_publishes_none_over_the_sources(published):
    assert published["sf-5"]["tree_name"] is None, "'' clears the name the source gave"


def test_a_source_name_publishes_without_a_report(published):
    """Only a source that declares proper names emits one; a report that leaves it alone keeps it."""
    assert published["sf-2"]["tree_name"] == "Lone Pine"


def test_the_stored_column_is_false_on_every_published_row(published):
    """The gate leaves no published row with reported_missing true."""
    assert all(row["reported_missing"] is False for row in published.values())
    assert all(row["tree_id"] == row["cluster_id"] for row in published.values())
