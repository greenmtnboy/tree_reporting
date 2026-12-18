"""Freshness probe for St. George, LA's share of East Baton Rouge Parish's tree inventory: the
county layer's edit date (../usbtr/batonrouge_update_time.py), reported under USSGE."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from usbtr.batonrouge_update_time import fetch_modified_at  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402

if __name__ == "__main__":
    emit_freshness("USSGE", fetch_modified_at)
