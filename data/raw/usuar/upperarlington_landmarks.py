#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Upper Arlington, Ohio's National Register listings.

**The National Register of Historic Places** (the National Park Service's
`cultural_resources/nrhp_locations` MapServer, points then polygons), read
live within `CITY_BOUNDS["USUAR"]` and kept where the listing's `City` is
Upper Arlington.  Listed buildings, sites and structures, keyed
`uar-nr-{NRIS_Refnum}` with `CertDate` as `year_designated`; districts are
areas and are not published (the Upper Arlington Historic District, the
1910s Arlington plat, is the other listing).  In Dec 2026 that leaves one
building, the Frederick G. Kilgour House; the Columbus-addressed listings in
the box (on Dublin Road and McKinley Avenue) stand in Columbus.  NPS data is
a US federal work.

The City has no landmark register of its own on its GIS: its ArcGIS account
(`UpperArlingtonOhio`) publishes the historic district's outline
(`UA_Historical_Boundary`) and a staff map of homes at least 100 years old
(`Century_Home_2_view`, 122 addresses with no names), an age survey rather
than a designation, neither of which is a landmark.
"""
import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USUAR", "Upper Arlington", "uar")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
