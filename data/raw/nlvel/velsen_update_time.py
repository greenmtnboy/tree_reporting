#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Velsen's tree file.

The file sits in the gemeente's GitHub repository, whose raw host sends no
Last-Modified; the date is the newest commit to touch it, from the
repository's Atom feed for that path (no API quota).  One commit so far,
2023-02-06.  An outage degrades through `get_with_retry`; a feed with no
commit in it raises, because the file has moved.
"""

import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness, get_with_retry

FEED_URL = "https://github.com/IenS-Velsen/Bomen/commits/main/Bomen.geojson.atom"
UPDATED = re.compile(r"<entry>.*?<updated>([^<]+)</updated>", re.DOTALL)


def fetch_modified_at() -> datetime:
    stamps = UPDATED.findall(get_with_retry(FEED_URL, timeout=60).text)
    if not stamps:
        raise RuntimeError(f"{FEED_URL} lists no commit: has Bomen.geojson moved?")
    return max(datetime.fromisoformat(s.strip()) for s in stamps)


if __name__ == "__main__":
    emit_freshness("NLVEL", fetch_modified_at)
