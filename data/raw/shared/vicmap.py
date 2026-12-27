"""The Victorian Heritage Register and Victoria's council areas (Vicmap).

NOT a uv inline script -- a regular importable module.  Both layers are read
from the staged copy (`shared.registers`, the `register-vicmap` job); each
city's `*_landmarks.py` cuts the register with its council's polygon.
"""

from __future__ import annotations

from shared.registers import staged_features

REGISTER = "open-data-platform:heritage_register"
COUNCILS = "open-data-platform:ad_lga_area_polygon"


def council_features(official_name: str) -> list[dict]:
    """The features of one council area, by its `official_name`."""
    return [
        f for f in staged_features("vicmap", COUNCILS, containing=official_name)
        if (f.get("properties") or {}).get("official_name") == official_name
    ]


def heritage_places(xmin: float, ymin: float, xmax: float, ymax: float) -> list[dict]:
    """The register's features in the box, in `ufi` order."""
    return staged_features("vicmap", REGISTER, (ymin, ymax, xmin, xmax))
