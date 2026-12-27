#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""One national register, read whole from its portal, for the staging models.

    file `./register_rows.py#rows`('rce');      every feature (shared/registers.py's columns)
    file `./register_rows.py#updated`('rce');   when the register last changed

`portals.py` holds the portals.  An unreachable one degrades to the epoch, so
the staged copy compares fresh and the firing no-ops.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent))
from portals import PORTALS, Portal  # noqa: E402
from shared.ingest import freshness_table  # noqa: E402


def portal_of(args: tuple[str, ...]) -> tuple[str, Portal]:
    if len(args) != 1 or args[0] not in PORTALS:
        raise ValueError(f"expected one register of {sorted(PORTALS)}, got {args!r}")
    return args[0], PORTALS[args[0]]


def rows(args: tuple[str, ...]) -> pa.Table:
    name, portal = portal_of(args)
    table = portal.rows()
    print(f"{name} register: {table.num_rows} features", file=sys.stderr)
    return table


def updated(args: tuple[str, ...]) -> pa.Table:
    name, portal = portal_of(args)
    return freshness_table(None, portal.updated, label=f"{name} register")


SOURCES = {"rows": rows, "updated": updated}


if __name__ == "__main__":
    raise SystemExit(run(SOURCES))
