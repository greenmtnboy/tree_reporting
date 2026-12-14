#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Barendrecht's municipal trees, from the BAR register.

Barendrecht, Albrandswaard and Ridderkerk keep one asset register through
their joint BAR-organisatie, and publish it as one hosted layer
(`shared/bar_trees.py` documents the source, the columns and the licence).
This city's rows are those with `GEMCO` 0489: 23,810 on 2026-12-13, catalogued
on data.overheid.nl as `5539-bomen-barendrecht` under CC0 1.0.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.bar_trees import publish_town

if __name__ == "__main__":
    publish_town(city="Barendrecht", city_code="NLBRR", prefix="barendrecht", municipality="0489")
