"""ETRS89 / UTM zone 32N (EPSG:25832) to geographic coordinates.

Germany's municipal registers west of 12°E publish in UTM 32N: Cologne's and
Frankfurt's WFS answer in it whatever `srsName` asks for, Wesel's CSV has no
other coordinates, and Norderstedt's GeoServer rounds its EPSG:4326 output
to four decimals (~7 m), so its metres are read instead.  ETRS89 and WGS84
agree to well under a metre in Germany.

Krüger's series to n^4 (Karney 2011), sub-millimetre inside the zone; no
pyproj dependency, so a city ingest stays a few-package script.

`utm32_to_wgs84_checked` takes the window a register's points must fall in,
and raises on a point outside it: that is a register whose coordinate system
changed (degrees read as metres put a German city in the Gulf of Guinea), not
a stray tree, which `validate_coordinates` handles.
"""

from __future__ import annotations

import math

_A = 6378137.0
_F = 1 / 298.257222101
_K0 = 0.9996
_E0 = 500000.0
_LON0 = math.radians(9.0)  # zone 32
_N = _F / (2 - _F)
_A_RECT = _A / (1 + _N) * (1 + _N**2 / 4 + _N**4 / 64)
_BETA = (
    _N / 2 - 2 * _N**2 / 3 + 37 * _N**3 / 96 - _N**4 / 360,
    _N**2 / 48 + _N**3 / 15 - 437 * _N**4 / 1440,
    17 * _N**3 / 480 - 37 * _N**4 / 840,
    4397 * _N**4 / 161280,
)
_DELTA = (
    2 * _N - 2 * _N**2 / 3 - 2 * _N**3 + 116 * _N**4 / 45,
    7 * _N**2 / 3 - 8 * _N**3 / 5 - 227 * _N**4 / 45,
    56 * _N**3 / 15 - 136 * _N**4 / 35,
    4279 * _N**4 / 630,
)


def utm32_to_wgs84(easting: float, northing: float) -> tuple[float, float]:
    """(latitude, longitude) in degrees for an ETRS89 UTM 32N point."""
    xi = northing / (_K0 * _A_RECT)
    eta = (easting - _E0) / (_K0 * _A_RECT)
    xi_p, eta_p = xi, eta
    for j, b in enumerate(_BETA, start=1):
        xi_p -= b * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
        eta_p -= b * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
    chi = math.asin(math.sin(xi_p) / math.cosh(eta_p))
    lat = chi + sum(d * math.sin(2 * j * chi) for j, d in enumerate(_DELTA, start=1))
    lon = _LON0 + math.atan2(math.sinh(eta_p), math.cos(xi_p))
    return math.degrees(lat), math.degrees(lon)


def utm32_to_wgs84_checked(
    easting: float,
    northing: float,
    *,
    easting_range: tuple[float, float],
    northing_range: tuple[float, float],
    label: str,
) -> tuple[float, float]:
    """`utm32_to_wgs84`, refusing a point outside the register's window.

    The window should be tens of kilometres wider than the city: its job is
    to tell metres from degrees or a swapped pair, not to bound the city.
    """
    if not (
        easting_range[0] <= easting <= easting_range[1]
        and northing_range[0] <= northing <= northing_range[1]
    ):
        raise RuntimeError(
            f"{label}: point ({easting}, {northing}) is not an EPSG:25832 "
            "easting/northing near the city; the register's coordinate system changed"
        )
    return utm32_to_wgs84(easting, northing)
