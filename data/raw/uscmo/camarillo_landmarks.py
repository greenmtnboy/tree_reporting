#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Camarillo, California's National Register listings.

The City of Camarillo publishes no landmark or historic-resource register on
its GIS (the `camgis` organisation's ~140 services, searched 2026-12-18, hold
none), so the source is **the National Register of Historic Places** (the
National Park Service's `cultural_resources/nrhp_locations` MapServer, points
then polygons), read live within `CITY_BOUNDS["USCMO"]` and kept where the
listing's `City` is `Camarillo`.  Listed buildings, sites and structures,
keyed `cmo-nr-{NRIS_Refnum}` with `CertDate` as `year_designated`; districts
are areas and are not published.  One listing on 2026-12-18: the Camarillo
Ranch House.  NPS data is a US federal work.
"""
import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USCMO", "Camarillo", "cmo")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
