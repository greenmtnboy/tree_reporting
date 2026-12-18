#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Westerville, Ohio's National Register listings.

**The National Register of Historic Places** (the National Park Service's
`cultural_resources/nrhp_locations` MapServer, points then polygons), read
live within `CITY_BOUNDS["USWTV"]` and kept where the listing's `City` is
`Westerville` -- the box also holds two Columbus listings.  14 listed
buildings on 2026-12-18; the Westerville Uptown district is an area and is
not published.  Keyed `westerville-nr-{NRIS_Refnum}` with `CertDate` as
`year_designated`.  NPS data is a US federal work.

The City publishes no register of its own: its ArcGIS organisation
(OrM4sGBhxpl5PoQe) holds the Uptown district's boundary (a zoning and
review area, not a designation list) and no landmark or historic-property
layer.
"""
import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USWTV", "Westerville", "westerville")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
