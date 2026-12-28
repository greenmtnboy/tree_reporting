"""A model's build SQL as `trilogy refresh` plans it, and an offline run of it.

A refresh builds a file's stale targets in the order the file declares them.
The targets it has already built stay in scope and may be read; the ones
still to come are hidden. A plain `select` over the model plans none of that:
it reads whatever published target covers the query, so a test built on one
has to guess which datasources to delete, and the guess goes wrong when the
planner's choice of cover changes (pytrilogy#1367).
"""

from __future__ import annotations

import re
from pathlib import Path


def declared_targets(path: Path) -> list[str]:
    """The file's own datasources, in the order a refresh builds them."""
    return re.findall(r"^datasource (\w+)", path.read_text(encoding="utf-8"), re.M)


def refresh_sql(path: Path, only: str | None = None) -> dict[str, str]:
    """Each target's build statement (or just one's), by target, in build order."""
    from trilogy import Dialects, Environment
    from trilogy.dialect.config import DuckDBConfig
    from trilogy.execution.state.isolation import hidden_datasources

    env = Environment(working_path=path.parent)
    env.parse(path.read_text(encoding="utf-8"))
    executor = Dialects.DUCK_DB.default_executor(environment=env, conf=DuckDBConfig(enable_python_datasources=True))
    targets = declared_targets(path)
    out = {}
    for i, name in enumerate(targets):
        if only in (None, name):
            with hidden_datasources(env, set(targets[i + 1:])):
                out[name] = executor.update_datasource(env.datasources[name], dry_run=True)
    assert out, f"{path.name} declares no target {only}"
    return out


def select_of(statement: str) -> str:
    """The query inside a build statement, without the table it writes."""
    return re.sub(r'^.*?INSERT INTO "[^"]*"\s*', "", statement, count=1, flags=re.S).strip().rstrip(";")


def build_offline(sql: dict[str, str], files: Path) -> dict[str, str]:
    """Run each build in order over the parquets in `files`, and write its own there.

    A published URL becomes the file of the same name in the folder; of a
    multi-file scan, the files the folder has. Every freshness probe answers
    one fixed time. Returns the selects that ran, by target.
    """
    import duckdb

    def local(scan: re.Match) -> str:
        names = re.findall(r"/([\w.-]+\.parquet)'", scan[0])
        held = [(files / n).as_posix() for n in names if (files / n).exists()]
        assert held, f"no fixture or earlier target for {names[:3]}"
        return f"read_parquet({held})"

    ran = {}
    with duckdb.connect() as con:
        for name, statement in sql.items():
            target = re.search(rf'/({name}_v\d+\.parquet)"', statement)
            assert target, f"{name}: no output file in its build statement"
            select = select_of(statement)
            select = re.sub(r"read_parquet\((?:'https[^']*'|\[[^\]]*\])", lambda m: local(m)[:-1], select)
            select = re.sub(r"uv_run\([^)]*\)", "(SELECT TIMESTAMPTZ '2026-12-21 00:00:00+00' AS data_updated_through)", select)
            assert "https://" not in select, f"{name} reads the network"
            con.execute(f"COPY ({select}) TO '{(files / target[1]).as_posix()}' (FORMAT PARQUET)")
            ran[name] = select
    return ran
