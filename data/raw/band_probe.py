#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
#
# [tool.trilogy]
# contract = 2
# ///
"""When a banded city's bands last published; the argument is `CODE:bands`.

    file `../band_probe.py`('USPGC:3');

Referenced by the joins tools/sync_bands.py writes. The newest of the band
parquets' publication times, so the join runs when any band moved.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent))
from shared.city_derived import band_freshness  # noqa: E402


def band_files_freshness(args: tuple[str, ...]) -> pa.Table:
    code, _, bands = args[0].partition(":")
    return band_freshness(code, int(bands))


if __name__ == "__main__":
    raise SystemExit(run(band_files_freshness))
