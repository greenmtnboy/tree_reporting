#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Rotterdam's tree register.

The city's MapServer WFS sends no Last-Modified or ETag, and it ignores a
descending `sortBy`, so the watermark is read from the rows: the newest
`LAATSTE_MUTATIE` ("last change", a date the register stamps on every row it
edits), asked only of the rows changed in the last `WINDOW_DAYS` days
(`propertyName` keeps each member to that one column, a FES filter keeps the
read to recent rows: 8,131 rows changed in the first nine days of
2026-12).  A window with no change in it falls back to reading the column
over the whole layer (about 35 MB), so a register that goes quiet still
reports its real last change rather than nothing.

An outage degrades through `get_with_retry`; a page that is an exception
report, or a layer without the column, raises, because that is the
service's schema moving.
"""

import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness, get_with_retry

WFS_URL = (
    "https://ows.gis.rotterdam.nl/cgi-bin/mapserv.exe"
    "?map=d:%5Cgwr%5Cwebdata%5Cmapserver%5Cmap%5Cbbdwh_pub.map"
)
TYPENAME = "ms:obs_bmn_alg"
COLUMN = "LAATSTE_MUTATIE"
WINDOW_DAYS = 120
STAMP = re.compile(rf"<ms:{COLUMN}>(\d{{4}}-\d{{2}}-\d{{2}})[^<]*</ms:{COLUMN}>")


def newest_change(since: date | None) -> datetime | None:
    params = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typenames": TYPENAME,
        "propertyName": COLUMN,
    }
    if since is not None:
        params["filter"] = (
            "<Filter><PropertyIsGreaterThanOrEqualTo>"
            f"<ValueReference>{COLUMN}</ValueReference><Literal>{since.isoformat()}</Literal>"
            "</PropertyIsGreaterThanOrEqualTo></Filter>"
        )
    text = get_with_retry(WFS_URL, params=params, timeout=300).text
    if "ExceptionReport" in text[:2000]:
        raise RuntimeError(f"Rotterdam WFS refused the {COLUMN} read: {text[:500]}")
    if "<wfs:FeatureCollection" not in text[:2000]:
        raise RuntimeError("Rotterdam WFS answered without a FeatureCollection")
    stamps = STAMP.findall(text)
    if not stamps:
        if since is None and "<wfs:member>" in text:
            raise RuntimeError(f"Rotterdam WFS members carry no {COLUMN}")
        return None
    newest = max(date.fromisoformat(s) for s in stamps)
    return datetime(newest.year, newest.month, newest.day, tzinfo=timezone.utc)


def fetch_modified_at() -> datetime:
    since = datetime.now(timezone.utc).date() - timedelta(days=WINDOW_DAYS)
    found = newest_change(since) or newest_change(None)
    if found is None:
        raise RuntimeError(f"Rotterdam WFS: no {COLUMN} on any row")
    return found


if __name__ == "__main__":
    emit_freshness("NLRTM", fetch_modified_at)
