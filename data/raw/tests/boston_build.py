"""Boston's own build SQL, planned by pytrilogy and run against fixture rows.

A helper for the merge tests (test_notable_reconciliation.py): every python
source and the staged OSM parquet are repointed at fixture parquets, so a test
sees what Boston's source target would publish. Predictions and heights are
the world tiles' (test_tile_build.py), not this build's.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))

MODEL = RAW_DIR / "usbos" / "boston_tree_info.preql"

# Well-separated points in Boston; partners sit ~1.3 m away, inside the 5 m
# Boston's 10 m cell guarantees.
P1 = (42.3000, -71.0800)
P2 = (42.3050, -71.0850)
P3 = (42.3100, -71.0900)
P4 = (42.3150, -71.0950)
P5 = (42.3200, -71.1000)
P6 = (42.3250, -71.1050)
P7 = (42.3300, -71.1100)
NUDGE = 0.000012  # ~1.3 m of latitude


def near(point, times: int = 1):
    return (point[0] + NUDGE * times, point[1])


COLUMNS = (
    "tree_id", "city", "data_source", "species", "tree_name", "plant_date",
    "diameter_at_breast_height", "latitude", "longitude", "submission_photo_url",
    "cultivar", "crown_width_m", "significance", "significance_source", "linked_tree_id",
)
# Boston's own script emits the portal's spelling for four columns.
BOSTON_RENAME = {
    "tree_id": "id", "species": "spp_bot", "plant_date": "date_plant",
    "diameter_at_breast_height": "dbh",
}

# (tree_id, data_source, species, dbh, crown, point)
MUNICIPAL = [
    # An inventory row with no species (the ingest's Unknown sentinel) and no
    # crown.  A genus outranks Unknown in the species contest, so before the
    # predicted class this is exactly the gap a prediction would have filled.
    ("bos-1", "CITY_OF_BOSTON", "Unknown", 12.0, None, P1),
    ("bos-2", "CITY_OF_BOSTON", "Quercus rubra", 20.0, None, P6),
]
SATELLITE = [("sat-x", "SATELLITE_USBOS", "Tilia cordata", None, 7.0, P5)]
OSM = [
    ("osm-1", "OSM_USBOS", "Unknown", None, None, P3),
    ("osm-2", "OSM_USBOS", "Unknown", None, None, near(P6)),
    # Two OSM nodes a metre apart: they stay two trees.
    ("osm-3", "OSM_USBOS", "Unknown", None, None, P7),
    ("osm-4", "OSM_USBOS", "Unknown", None, None, near(P7)),
]


def write_rows(conn, path: Path, rows, *, rename: dict[str, str] | None = None) -> None:
    conn.execute("DROP TABLE IF EXISTS src")
    conn.execute(
        """
        CREATE TABLE src (
            tree_id VARCHAR, city VARCHAR, data_source VARCHAR, species VARCHAR,
            tree_name VARCHAR, plant_date DATE, diameter_at_breast_height DOUBLE,
            latitude DOUBLE, longitude DOUBLE, submission_photo_url VARCHAR, cultivar VARCHAR,
            crown_width_m DOUBLE, significance VARCHAR, significance_source VARCHAR,
            linked_tree_id VARCHAR
        )
        """
    )
    if rows:
        conn.executemany(
            "INSERT INTO src VALUES (?, 'USBOS', ?, ?, NULL, NULL, ?, ?, ?, NULL, NULL, ?, NULL, NULL, NULL)",
            [(tid, source, species, dbh, *point, crown) for tid, source, species, dbh, crown, point in rows],
        )
    select = ", ".join(f"{col} AS {(rename or {}).get(col, col)}" for col in COLUMNS)
    conn.execute(f"COPY (SELECT {select} FROM src) TO '{path.as_posix()}' (FORMAT PARQUET)")


def run_boston(
    tmp: Path,
    *,
    municipal=None,
    satellite=None,
    osm=None,
    writers: dict | None = None,
) -> dict[str, dict]:
    """Boston's build SQL over fixture rows, keyed by published tree_id.

    The rows default to this file's; `writers` maps a script name to a
    function `(conn, path)` that writes its fixture parquet instead
    (test_notable_reconciliation.py writes the Tree Boston registry that way).
    """
    import duckdb
    from trilogy import Dialects, Environment
    from trilogy.dialect.config import DuckDBConfig

    from test_satellite_reconciliation import write_modifications

    conn = duckdb.connect()
    # The spatial extension, as a cloud refresh loads it (`enable_spatial`).
    conn.execute("INSTALL spatial; LOAD spatial;")
    by_script = {
        "boston_tree_info.py": (MUNICIPAL if municipal is None else municipal, BOSTON_RENAME),
        "arboretum_tree_info.py": ([], None),
        "northeastern_tree_info.py": ([], None),
        "treeboston_big_old_trees.py": ([], None),
        "community_tree_info.py": ([], None),
        "satellite_tree_info.py": (SATELLITE if satellite is None else satellite, None),
        "usbos_osm_staging.parquet": (OSM if osm is None else osm, None),
    }
    fixtures = {}
    for script, (rows, rename) in by_script.items():
        fixtures[script] = tmp / f"{script}.parquet"
        if writers and script in writers:
            writers[script](conn, fixtures[script])
        else:
            write_rows(conn, fixtures[script], rows, rename=rename)
    fixtures["tree_modification_info.py"] = tmp / "modifications.parquet"
    write_modifications(conn, fixtures["tree_modification_info.py"], [])

    env = Environment(working_path=MODEL.parent)
    env.parse(MODEL.read_text(encoding="utf-8"))
    executor = Dialects.DUCK_DB.default_executor(
        environment=env, conf=DuckDBConfig(enable_python_datasources=True)
    )
    sql = executor.update_datasource(env.datasources["boston_tree_source"], dry_run=True)
    assert sql is not None
    sql = re.sub(r'^.*?INSERT INTO "[^"]*"\s*', "", sql, count=1, flags=re.S)
    assert sql.lstrip().upper().startswith("WITH"), sql[:200]

    stamp = "TIMESTAMPTZ '2026-01-01 00:00:00+00'"
    probe = "(SELECT " + ", ".join(
        f"{stamp} AS {col}"
        for col in (
            "data_updated_through",
            "usbos_community_data_updated_through",
            "usbos_satellite_data_updated_through",
        )
    ) + ")"

    def repoint(match: re.Match) -> str:
        script = Path(match.group(1)).name
        if script in fixtures:
            return f"read_parquet('{fixtures[script].as_posix()}')"
        assert script.endswith(("_update_time.py", "_probe.py")), script
        return probe

    sql = re.sub(r"uv_run\('([^']+)'(?:,\s*args := '(?:[^']|'')*')?\)", repoint, sql)
    sql = re.sub(
        r"read_parquet\('[^']*usbos_osm_staging\.parquet[^']*'\)",
        f"read_parquet('{fixtures['usbos_osm_staging.parquet'].as_posix()}')",
        sql,
    )
    assert "uv_run" not in sql and "storage.googleapis.com" not in sql, sql
    cursor = conn.execute(sql)
    columns = [d[0] for d in cursor.description]
    return {row["tree_id"]: row for row in (dict(zip(columns, r)) for r in cursor.fetchall())}


