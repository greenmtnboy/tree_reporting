#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""West Hollywood, California's National Register listings.

**The National Register of Historic Places** (the National Park Service's
`cultural_resources/nrhp_locations` MapServer, points then polygons), read
live, within `CITY_BOUNDS["USWHO"]` and with `City = West Hollywood` -- the box also
holds listings in the towns around it.  Listed buildings, sites and
structures, keyed `who-nr-{NRIS_Refnum}` with `CertDate` as
`year_designated`; districts are areas and are not published.  NPS data is a
US federal work.

West Hollywood had no landmarks of its own while its trees were a partition of
Los Angeles's model, whose landmark file was an empty placeholder.
"""

import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USWHO", "West Hollywood", "who")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
