#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
#
# [tool.trilogy]
# contract = 2
# ///

"""When a tile's inputs, or a city's tiles, last published.

    file `../tile_probe.py`('z11_1171_1566|USMGC,USPGC|USWAS')   a tile
    file `../tile_probe.py`('USMGC:z11_1171_1566,z11_1172_1566')  a city

A tile's watermark is the newest of the source files, the staged predictions
and the canopy tables it reads (an input with no object yet is skipped), and
of the register of individual trees where one stands on its ground; a
city's is the newest of its tiles. Written into the models by
tools/sync_tiles.py, which writes the argument from the same list as the
datasources that order the jobs.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent))
from shared.ingest import freshness_table  # noqa: E402
from shared.tile_build import TileInputs, newest_input, newest_tile  # noqa: E402


def tile_freshness(args: tuple[str, ...]) -> pa.Table:
    argument = args[0]
    if ":" in argument and "|" not in argument:
        code, _, tiles = argument.partition(":")
        return freshness_table(code, lambda: newest_tile(tiles.split(",")), label=f"{code} tiles")
    inputs = TileInputs.parse(argument)
    return freshness_table(None, lambda: newest_input(inputs), label=f"tile {inputs.name}")


if __name__ == "__main__":
    raise SystemExit(run(tile_freshness))
