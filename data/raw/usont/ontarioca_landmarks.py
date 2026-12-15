#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Ontario, California's National Register listings.

**The National Register of Historic Places** (the National Park Service's
`cultural_resources/nrhp_locations` MapServer, points then polygons), read
live, within `CITY_BOUNDS["USONT"]` and with `City = Ontario` -- the box also
holds listings in Upland, Montclair, Chino and Rancho Cucamonga.  Listed
buildings, sites and structures, keyed `ontarioca-nr-{NRIS_Refnum}` with
`CertDate` as `year_designated`; districts are areas and are not published.
NPS data is a US federal work.

The City's own register (about 60 local landmarks and five historic districts,
designated by the Historic Preservation Commission) is published only through
the CHRID web database (chrid.ontarioca.gov), with no GIS layer, no bulk
download and no stated licence, so it is not read.
"""

import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USONT", "Ontario", "ontarioca")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
