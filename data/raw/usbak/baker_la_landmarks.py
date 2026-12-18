#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Baker, Louisiana's National Register listings.

**The National Register of Historic Places** (the National Park Service's
`cultural_resources/nrhp_locations` MapServer, points then polygons), read
live within `CITY_BOUNDS["USBAK"]` and kept where the listing stands inside
Baker's boundary polygon.  Listed buildings, sites and structures, keyed
`bak-nr-{NRIS_Refnum}` with `CertDate` as `year_designated`; districts are
areas and are not published.  A town the register lists nothing in publishes
an empty table.  NPS data is a US federal work.
"""
import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USBAK", None, "bak", required=False)


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
