#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Marysville, Ohio's National Register listings.

**The National Register of Historic Places** (the National Park Service's
`cultural_resources/nrhp_locations` MapServer, points then polygons), read
live within `CITY_BOUNDS["USMYV"]` and kept where the listing's `City` is
`Marysville`.  Several other states have a Marysville (California,
Washington, Kansas, Michigan); the bounds box is what keeps this to Ohio's.
Listed buildings, sites and structures, keyed `marysville-nr-{NRIS_Refnum}`
with `CertDate` as `year_designated`: five buildings on 2026-12-18 (the
Gilcrist House, the Dr. David W. Henderson House, the Reuben L. Partridge
House, the Harmon Building of the Ohio Reformatory for Women and the
Marysville Light and Water Company Plant).  The Marysville and Oakdale
Cemetery historic districts are areas and are not published.  NPS data is a
US federal work.

The City publishes no landmark register of its own: its GIS org
(ccRMrVzOSHBUG6X2) holds an 1877 georeferenced map, a "Then and Now"
StoryMap and a PDF of the Historic Uptown design review district, none of
them a list of designated properties.
"""

import sys
from pathlib import Path

from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USMYV", "Marysville", "marysville")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
