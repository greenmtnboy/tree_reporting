"""Stage OpenStreetMap historic sites for towns the National Register lists nothing in.

    uv run ... python tools/osm_landmarks_extract.py USBEB USTRE ...
    uv run ... python tools/osm_landmarks_extract.py --dry-run USBEB

For each code: named `historic=*` nodes and ways inside the town's boundary
polygon (`shared.osm_landmarks`), written to a local parquet and uploaded as
`staging/{code}_landmarks_staging.parquet`.  The upload is what makes the
town's landmark parquet stale; its `nrhp_osm` probe stamps the object's time.
Rerun it when OSM has gained sites worth publishing.  Overpass is asked once
per town, a few seconds apart.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared.ingest import upload_staging  # noqa: E402
from shared.osm_landmarks import fetch_landmarks, staging_name  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("codes", nargs="+", help="city codes, e.g. USBEB")
    parser.add_argument("--dry-run", action="store_true", help="count only; upload nothing")
    args = parser.parse_args()
    out_dir = Path(tempfile.gettempdir())
    for i, code in enumerate(c.upper() for c in args.codes):
        if i:
            time.sleep(5)
        table = fetch_landmarks(code, code[2:].lower())
        print(f"{code}: {table.num_rows} OpenStreetMap historic sites", file=sys.stderr)
        if args.dry_run:
            continue
        path = out_dir / staging_name(code)
        pq.write_table(table, path)
        upload_staging(path, staging_name(code))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
