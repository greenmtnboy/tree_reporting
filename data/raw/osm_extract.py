#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb", "google-cloud-storage", "pyarrow", "pytrilogy", "requests"]
# ///
"""Extract cities' OpenStreetMap trees into their staged parquets in GCS.

    cd data/raw && uv run osm_extract.py USBEL [CODE ...]
    cd data/raw && uv run osm_extract.py NL          # a country staged whole

A country in `OSM_COUNTRY_EXTRACTS` is one object for all its cities: a city
added there needs its country staged again, not an extract of its own.

The scheduled `osm-{code}` [[cloud.job]] (osm_staging/osm_rows.py) is the
normal path; this is the manual counterpart, for bootstrapping a city before
its job is deployed. Both share `fetch_osm_trees` / `build_table`, and both
take the city's name and extra columns from the registry (`OSM_CITY_NAMES`,
`OSM_EXTRA_NULL_COLUMNS`), so they cannot drift on content -- only on who
writes the GCS object. Everything lives in `shared.osm.extract_city`.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from shared.osm import OSM_COUNTRY_EXTRACTS, extract_city, extract_country  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("codes", nargs="+", metavar="CODE", help="five-letter city code, or a country staged whole, e.g. NL")
    for code in parser.parse_args(argv).codes:
        code = code.upper()
        (extract_country if code in OSM_COUNTRY_EXTRACTS else extract_city)(code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
