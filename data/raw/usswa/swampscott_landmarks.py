#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Swampscott, Massachusetts's National Register listings.

**The National Register of Historic Places** (the National Park Service's
`cultural_resources/nrhp_locations` MapServer, points then polygons), read
live, within `CITY_BOUNDS["USSWA"]` and with `City = Swampscott` -- the box also
holds listings in the towns around it.  Listed buildings, sites and
structures, keyed `swa-nr-{NRIS_Refnum}` with `CertDate` as
`year_designated`; districts are areas and are not published.  NPS data is a
US federal work.

Swampscott had no landmarks of its own while its trees were a partition of
Boston's metro model: Boston's landmark file is the Boston Landmarks
Commission's, which stops at the city line.
"""

import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USSWA", "Swampscott", "swa")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
