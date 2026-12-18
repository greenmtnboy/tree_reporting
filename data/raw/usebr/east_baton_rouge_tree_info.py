#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""East Baton Rouge Parish's share of East Baton Rouge Parish's tree inventory.

The county keeps one inventory over its whole ground, towns included; its
ingest (../usbtr/batonrouge_tree_info.py, which documents the source, the licence and
the field mapping) runs here under USEBR: it reads the layer's rows inside
East Baton Rouge Parish's envelope and `validate_coordinates` keeps those inside its line.
Tree ids and the `BATON_ROUGE_OPENDATA` label are the county's, unchanged.
"""
import sys
from pathlib import Path

from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from usbtr.batonrouge_tree_info import tree_info as county_tree_info  # noqa: E402


def tree_info():
    return county_tree_info("USEBR", "East Baton Rouge Parish")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
