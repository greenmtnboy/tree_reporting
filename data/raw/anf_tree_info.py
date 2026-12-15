#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Luxembourg's national tree layers (ANF), one commune per call.

Two sources, chosen by the address's `#name`; the commune's code is the
argument:

    file `../anf_tree_info.py#trees`('LUBAU');     the ANF_LUBAU partition
    file `../anf_tree_info.py#updated`('LUBAU');   its freshness probe

`shared/anf.py` documents the layers (the remarkable trees and the service-tree
survey, both CC0) and why they are a municipal partition.  Each call is its
own source to Trilogy, however many communes share this file.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent))
from shared.anf import anf_table, modified_at  # noqa: E402
from shared.ingest import freshness_table  # noqa: E402


def code_of(args: tuple[str, ...]) -> str:
    if len(args) != 1:
        raise ValueError(f"expected one commune code, got {args!r}")
    return args[0]


def trees(args: tuple[str, ...]) -> pa.Table:
    return anf_table(code_of(args))


def updated(args: tuple[str, ...]) -> pa.Table:
    code = code_of(args)
    return freshness_table(code, lambda: modified_at(60), label=f"{code} ANF trees")


SOURCES = {"trees": trees, "updated": updated}


if __name__ == "__main__":
    raise SystemExit(run(SOURCES))
