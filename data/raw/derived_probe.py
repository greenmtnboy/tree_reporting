#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb>=2", "pyarrow", "requests", "pytrilogy>=0.3.580"]
#
# [tool.trilogy]
# contract = 2
# ///
"""A city's derived-tables watermark; the city code is its argument.

    file `../derived_probe.py`('USBEL');

Referenced by the models tools/sync_city_derived.py writes; what it measures is
in shared/city_derived.py.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent))
from shared.city_derived import derived_freshness  # noqa: E402


def derived_inputs_freshness(args: tuple[str, ...]) -> pa.Table:
    (city_code,) = args
    return derived_freshness(city_code)


if __name__ == "__main__":
    raise SystemExit(run(derived_inputs_freshness))
