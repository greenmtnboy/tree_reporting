"""The world tiles trees are settled in (docs/WORLD_TILES.md).

A tile is a Web Mercator z11 tile, four of the map's z12 blocks, named
`z11_{x}_{y}`. Rows are assigned by their published position, half-open on
every edge as the map's blocks are: x = floor((lon + 180) / 360 * 2^z), and y
from the Mercator latitude, growing southward.
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

ZOOM = 11
# How far past its edges a tile reads source trees: some 550 m, far past the
# largest dedup cell, so a prediction near an edge meets every tree it would
# have met in one build.
MARGIN = 0.005

Box = Sequence[float]  # (south, north, west, east), as CITY_TERRITORY


def tile_x(longitude: float, zoom: int = ZOOM) -> int:
    return min((1 << zoom) - 1, max(0, math.floor((longitude + 180.0) / 360.0 * (1 << zoom))))


def tile_y(latitude: float, zoom: int = ZOOM) -> int:
    phi = math.radians(max(-85.05112878, min(85.05112878, latitude)))
    y = (1.0 - math.log(math.tan(phi) + 1.0 / math.cos(phi)) / math.pi) / 2.0 * (1 << zoom)
    return min((1 << zoom) - 1, max(0, math.floor(y)))


def tile_of(latitude: float, longitude: float, zoom: int = ZOOM) -> tuple[int, int]:
    return tile_x(longitude, zoom), tile_y(latitude, zoom)


def row_latitude(y: int, zoom: int = ZOOM) -> float:
    """The latitude of tile row *y*'s northern edge, to 7 decimals."""
    return round(math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / (1 << zoom))))), 7)


def column_longitude(x: int, zoom: int = ZOOM) -> float:
    """The longitude of tile column *x*'s western edge, to 7 decimals."""
    return round(x / (1 << zoom) * 360.0 - 180.0, 7)


def tile_bounds(x: int, y: int, zoom: int = ZOOM) -> tuple[float, float, float, float]:
    """(south, north, west, east) of a tile: a row is inside when
    south <= latitude < north and west <= longitude < east."""
    return row_latitude(y + 1, zoom), row_latitude(y, zoom), column_longitude(x, zoom), column_longitude(x + 1, zoom)


def tile_name(x: int, y: int) -> str:
    return f"z{ZOOM}_{x}_{y}"


def parse_tile(name: str) -> tuple[int, int]:
    zoom, x, y = name.split("_")
    if zoom != f"z{ZOOM}":
        raise ValueError(f"not a z{ZOOM} tile: {name!r}")
    return int(x), int(y)


def tiles_of_boxes(boxes: Iterable[Box], margin: float = 0.0) -> set[tuple[int, int]]:
    """Every tile a set of (south, north, west, east) boxes touches, each box
    grown by *margin* degrees."""
    tiles: set[tuple[int, int]] = set()
    for south, north, west, east in (tuple(b[:4]) for b in boxes):
        x0, x1 = tile_x(west - margin), tile_x(east + margin)
        y0, y1 = tile_y(north + margin), tile_y(south - margin)
        tiles.update((x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1))
    return tiles


def inside(latitude: float, longitude: float, x: int, y: int) -> bool:
    south, north, west, east = tile_bounds(x, y)
    return south <= latitude < north and west <= longitude < east
