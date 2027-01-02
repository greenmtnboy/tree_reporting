#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb", "pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""One country's OSM trees, every city's at once, for the staging models.

    file `./osm_country_rows.py#rows`('NL');      its cities' trees (shared/osm.py)
    file `./osm_country_rows.py#updated`('NL');   when Geofabrik last published the country

An unreachable Geofabrik degrades to the epoch, so the staged copy compares
fresh and the firing no-ops.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent / "raw"))
from shared.ingest import freshness_table  # noqa: E402
from shared.osm import OSM_COUNTRY_EXTRACTS, country_updated_at, stage_country_rows  # noqa: E402


def country_of(args: tuple[str, ...]) -> str:
    if len(args) != 1 or args[0] not in OSM_COUNTRY_EXTRACTS:
        raise ValueError(f"expected one country of {sorted(OSM_COUNTRY_EXTRACTS)}, got {args!r}")
    return args[0]


def rows(args: tuple[str, ...]) -> pa.Table:
    return stage_country_rows(country_of(args))


def updated(args: tuple[str, ...]) -> pa.Table:
    country = country_of(args)
    return freshness_table(None, lambda: country_updated_at(country), label=f"{country} OSM extract")


SOURCES = {"rows": rows, "updated": updated}


if __name__ == "__main__":
    raise SystemExit(run(SOURCES))
