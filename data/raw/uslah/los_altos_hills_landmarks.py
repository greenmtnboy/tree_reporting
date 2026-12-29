#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Los Altos Hills, California's National Register listings.

The National Register of Historic Places (`shared/nrhp.py`, the staged copy of
the National Park Service's layer) within Los Altos Hills's boundary polygon.  A town the
register lists nothing in publishes its OpenStreetMap historic sites instead,
staged by `tools/osm_landmarks_extract.py` (`shared.osm_landmarks`).  NPS data
is a US federal work; OpenStreetMap is ODbL.
"""
import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USLAH", None, "lah", osm_fallback=True)


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
