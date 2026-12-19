#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Chevy Chase Section Three, Maryland's National Register listings.

**The National Register of Historic Places** (the National Park Service's
`cultural_resources/nrhp_locations` MapServer, points then polygons), read
live within `CITY_BOUNDS["USCCT"]` and kept where the listing stands inside
Chevy Chase Section Three's boundary polygon.  Listed buildings, sites and structures, keyed
`cct-nr-{NRIS_Refnum}` with `CertDate` as `year_designated`; districts are
areas and are not published.  A town the register lists nothing in publishes
a table of its OpenStreetMap historic sites instead, staged by
`tools/osm_landmarks_extract.py` (`shared.osm_landmarks`), empty when OSM maps
none either.  NPS data is a US federal work; OpenStreetMap is ODbL.
"""
import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USCCT", None, "cct", osm_fallback=True)


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
