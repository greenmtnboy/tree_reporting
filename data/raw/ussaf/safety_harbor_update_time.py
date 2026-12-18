"""Freshness probe for Safety Harbor's share of Pinellas County's tree inventory: the
county layer's edit date (../uspie/pinellas_update_time.py), reported under USSAF."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from uspie.pinellas_update_time import fetch_modified_at  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402

if __name__ == "__main__":
    emit_freshness("USSAF", fetch_modified_at)
