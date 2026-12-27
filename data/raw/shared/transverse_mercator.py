"""A national transverse Mercator grid to geographic coordinates.

NOT a uv inline script -- a regular importable module.

`shared.utm` holds Germany's zone 32N; this is the same Krüger series (to n^4,
Karney 2011) for the grids that differ in ellipsoid, origin and offsets, so a
city whose register has no usable WGS84 column needs no pyproj.

* `HK1980_GRID` (EPSG:2326): Hong Kong.  The grid is on the International 1924
  ellipsoid, and its geodetic datum sits 5.5" north and 8.8" west of WGS84,
  the shift the Lands Department publishes for conversions to about a metre.
* `MAGNA_BOGOTA` (EPSG:3116): Colombia's Bogotá zone, on GRS80; MAGNA-SIRGAS
  and WGS84 agree to well under a metre.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Grid:
    semi_major: float
    inverse_flattening: float
    origin_latitude: float
    origin_longitude: float
    false_easting: float
    false_northing: float
    scale: float = 1.0
    # Added to the result, in degrees: the datum's offset from WGS84.
    latitude_shift: float = 0.0
    longitude_shift: float = 0.0

    @property
    def _n(self) -> float:
        f = 1 / self.inverse_flattening
        return f / (2 - f)

    @property
    def _radius(self) -> float:
        n = self._n
        return self.scale * self.semi_major / (1 + n) * (1 + n**2 / 4 + n**4 / 64)

    def _origin_xi(self) -> float:
        """The rectifying latitude of the origin."""
        n = self._n
        alpha = (
            n / 2 - 2 * n**2 / 3 + 5 * n**3 / 16 + 41 * n**4 / 180,
            13 * n**2 / 48 - 3 * n**3 / 5 + 557 * n**4 / 1440,
            61 * n**3 / 240 - 103 * n**4 / 140,
            49561 * n**4 / 161280,
        )
        phi = math.radians(self.origin_latitude)
        f = 1 / self.inverse_flattening
        e = math.sqrt(f * (2 - f))
        chi = math.atan(math.sinh(math.asinh(math.tan(phi)) - e * math.atanh(e * math.sin(phi))))
        return chi + sum(a * math.sin(2 * j * chi) for j, a in enumerate(alpha, start=1))

    def to_wgs84(self, easting: float, northing: float) -> tuple[float, float]:
        """(latitude, longitude) in degrees."""
        n = self._n
        beta = (
            n / 2 - 2 * n**2 / 3 + 37 * n**3 / 96 - n**4 / 360,
            n**2 / 48 + n**3 / 15 - 437 * n**4 / 1440,
            17 * n**3 / 480 - 37 * n**4 / 840,
            4397 * n**4 / 161280,
        )
        delta = (
            2 * n - 2 * n**2 / 3 - 2 * n**3 + 116 * n**4 / 45,
            7 * n**2 / 3 - 8 * n**3 / 5 - 227 * n**4 / 45,
            56 * n**3 / 15 - 136 * n**4 / 35,
            4279 * n**4 / 630,
        )
        xi = (northing - self.false_northing) / self._radius + self._origin_xi()
        eta = (easting - self.false_easting) / self._radius
        xi_p, eta_p = xi, eta
        for j, b in enumerate(beta, start=1):
            xi_p -= b * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
            eta_p -= b * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
        chi = math.asin(math.sin(xi_p) / math.cosh(eta_p))
        latitude = chi + sum(d * math.sin(2 * j * chi) for j, d in enumerate(delta, start=1))
        longitude = math.atan2(math.sinh(eta_p), math.cos(xi_p))
        return (
            math.degrees(latitude) + self.latitude_shift,
            math.degrees(longitude) + self.origin_longitude + self.longitude_shift,
        )


HK1980_GRID = Grid(
    semi_major=6378388.0,
    inverse_flattening=297.0,
    origin_latitude=22 + 18 / 60 + 43.68 / 3600,
    origin_longitude=114 + 10 / 60 + 42.80 / 3600,
    false_easting=836694.05,
    false_northing=819069.80,
    latitude_shift=-5.5 / 3600,
    # 8.8" published; 8.84" is what the CSDI server itself applies (302,009
    # trees given in both systems, median difference under 0.2 m).
    longitude_shift=8.84 / 3600,
)

MAGNA_BOGOTA = Grid(
    semi_major=6378137.0,
    inverse_flattening=298.257222101,
    origin_latitude=4.596200416666666,
    origin_longitude=-74.07750791666666,
    false_easting=1_000_000.0,
    false_northing=1_000_000.0,
)
