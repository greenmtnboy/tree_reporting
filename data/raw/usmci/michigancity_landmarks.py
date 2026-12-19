#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Michigan City, Indiana's National Register listings.

**The National Register of Historic Places** (the National Park Service's
`cultural_resources/nrhp_locations` MapServer, points then polygons), read
live within `CITY_BOUNDS["USMCI"]` and kept where the listing's `City` is
`Michigan City` -- the box also holds Long Beach's and Duneland Beach's
listings.  Listed buildings, sites and structures, keyed
`mci-nr-{NRIS_Refnum}` with `CertDate` as `year_designated`: 9 on
2026-12-18 (the Barker Mansion, the lighthouse, the post office, the
Breakwater Light, the East Pierhead Light Tower, ...).  Districts are areas
and are not published (Washington Park, Elston Grove, Franklin Street
Commercial, Haskell and Barker).  NPS data is a US federal work.

The City publishes no register of individually designated landmarks.  Its
"Michigan City Historic Districts" maps (owner `abazil_MichiganCityIN`) are
parcel layers of its three local districts (`ElstonGroveParcels26`,
`FranklinStParcels26`, `WabashStParcels26`) carrying a survey rating
(`Contributing`), a historic use and a style but no name: contributing
parcels of a district are the district, an area, and are not read.
"""
import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USMCI", "Michigan City", "mci")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
