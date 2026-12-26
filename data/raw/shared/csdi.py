"""Hong Kong's Common Spatial Data Infrastructure portal (CSDI): layers and dates.

NOT a uv inline script -- a regular importable module.

Every dataset is an ArcGIS FeatureServer named by its record id, and none
publishes `editingInfo`; what says when one was republished is the revision
date in its ISO 19115 metadata page.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from html import unescape

from shared.ingest import UpstreamUnavailable, get_with_retry
from shared.platforms.arcgis import FeatureLayer

PORTAL = "https://portal.csdi.gov.hk"
HKT = timezone(timedelta(hours=8))

_TAG = re.compile(r"<[^>]+>")
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})\s+Date type:\s+Date type code:\s+revision")
_SYNONYM = re.compile(r"\s*\(\s*syn\..*$", re.IGNORECASE)
_NOT_LATIN = re.compile(r"[^\x00-\x7f\u00c0-\u024f\u00d7].*$")


def tree_layer(record: str) -> FeatureLayer:
    return FeatureLayer(f"{PORTAL}/server/rest/services/common/{record}/FeatureServer/0", timeout=300)


def revised_at(record: str) -> datetime:
    """The record's revision date, the start of that day in Hong Kong."""
    url = f"{PORTAL}/csdi-webpage/metadata/{record}/html"
    text = " ".join(unescape(_TAG.sub(" ", get_with_retry(url, timeout=60).text)).split())
    if "Date stamp" not in text:
        raise UpstreamUnavailable(f"{url} is not a metadata page")
    dates = [datetime(*map(int, found), tzinfo=HKT) for found in _DATE.findall(text)]
    if not dates:
        raise RuntimeError(f"{url} states no revision date")
    return max(dates).astimezone(timezone.utc)


def latin_name(value: str | None) -> str | None:
    """`Yulania x soulangeana (syn. ...) 二喬木蘭` -> `Yulania x soulangeana`."""
    if not value:
        return None
    text = _SYNONYM.sub("", _NOT_LATIN.sub("", value)).strip()
    # `Eucalyptus citriodora / Corymbia citriodora`: the old name, then the new.
    text = text.rsplit(" / ", 1)[-1]
    return None if text.lower() in ("", "others", "unidentified", "undefined") else text
