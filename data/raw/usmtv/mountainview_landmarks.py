#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy"]
# ///
"""Mountain View, California's National Register listings.

**The National Register of Historic Places** (the National Park Service's
`cultural_resources/nrhp_locations` MapServer, points then polygons), read
live, within `CITY_BOUNDS["USMTV"]` and with `City = Mountain View` (the box
also holds parts of Palo Alto, Los Altos and Sunnyvale, whose listings name
those cities).  Listed buildings, sites and structures, keyed
`mountainview-nr-{NRIS_Refnum}` with `CertDate` as `year_designated`;
districts are areas and are not published.  NPS data is a US federal work.

The City's own Register of Historic Resources (the Historic Preservation
Ordinance's local register) is not published as data: maps.mountainview.gov
serves no historic-resource layer and the City's ArcGIS Online organisation
holds none, so it is not read.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit  # noqa: E402
from shared.nrhp import national_register_table  # noqa: E402

if __name__ == "__main__":
    emit(national_register_table("USMTV", "Mountain View", "mountainview"))
