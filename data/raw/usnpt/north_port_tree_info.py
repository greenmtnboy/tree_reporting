#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""North Port's share of Sarasota County's tree inventory.

The county keeps one inventory over its whole ground, towns included; its
ingest (../ussrq/sarasota_tree_info.py, which documents the source, the licence and
the field mapping) runs here under USNPT: it reads the layer's rows inside
North Port's envelope and `validate_coordinates` keeps those inside its line.
Tree ids and the `SARASOTA_COUNTY_OPENDATA` label are the county's, unchanged.
"""
import sys
from pathlib import Path

from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from ussrq.sarasota_tree_info import tree_info as county_tree_info  # noqa: E402


def tree_info():
    return county_tree_info("USNPT", "North Port")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
