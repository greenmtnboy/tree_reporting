#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
#
# [tool.trilogy]
# contract = 2
# ///
"""Freshness probe for a city's OSM staging parquet; the city code is its argument.

    file `../osm_probe.py`('USBEL');

Emits the GCS publication time of `{code}_osm_staging.parquet`, which only moves
when an extraction is republished -- that is the moment the city's Parquet
becomes stale.  For a city of a country staged whole it is the country's
object (`shared.osm.staging_name`).  Never Overpass's own `osm_base` timestamp: it advances every
minute and would rebuild the city on every tick.  A missing object emits the
epoch (sits out the run) rather than raising.  Each city's call is its own
source to Trilogy (its own watermark), however many share this file.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent))
from shared.ingest import freshness_table, staging_modified_at  # noqa: E402
from shared.osm import staging_name  # noqa: E402


def osm_staging_freshness(args: tuple[str, ...]) -> pa.Table:
    (city_code,) = args
    name = staging_name(city_code)
    return freshness_table(city_code, lambda: staging_modified_at(name), label=f"{city_code} OSM staging")


if __name__ == "__main__":
    raise SystemExit(run(osm_staging_freshness))
