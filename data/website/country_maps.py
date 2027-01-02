"""Draw a country's trees as transparent dots, for the website's country pages.

The site lays these images under SVG borders, so both must use one projection.
`country_frames.json` fixes it per country, and the feed publishes the numbers
beside the images for the site to draw the borders with. The site's
`scripts/write_country_frames.mjs` writes that file; the formulas below are
d3-geo's (`test_publish_atlas.py` holds them to D3's own answers).
"""

from __future__ import annotations

from io import BytesIO

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

# The page's viewBox, and pixels per unit of the overview. Eight keep streets
# sharp at 4x zoom on a 2x display.
VIEW = (520, 440)
SCALE = 8
SIZE = (VIEW[0] * SCALE, VIEW[1] * SCALE)
# The zoomed-in sections are DETAIL times finer, cut GRID by GRID.
DETAIL = 4
GRID = 8
TILE = tuple(side * DETAIL // GRID for side in SIZE)
WIDTH, HEIGHT = (side * DETAIL for side in SIZE)
# Darken coincident marks gradually.
OPACITY = np.minimum(255, 118 + np.log1p(np.arange(64)) * 37).astype("uint8")
OPACITY[0] = 0
OCHRE, GREEN = "#8B651E", "#216548"


# ---------------------------------------------------------------------------
# Projections: longitude and latitude in degrees to viewBox units
# ---------------------------------------------------------------------------


def _rotate(lon, lat, rotate):
    """d3's rotateRadians for a [longitude, latitude] rotation."""
    lam = np.radians(lon) + np.radians(rotate[0])
    phi, tilt = np.radians(lat), np.radians(rotate[1])
    x, y, z = np.cos(lam) * np.cos(phi), np.sin(lam) * np.cos(phi), np.sin(phi)
    return (np.arctan2(y, x * np.cos(tilt) - z * np.sin(tilt)),
            np.arcsin(np.clip(z * np.cos(tilt) + x * np.sin(tilt), -1, 1)))


def _azimuthal(lon, lat, rotate, scale, translate):
    lam, phi = _rotate(lon, lat, rotate)
    k = np.sqrt(2 / (1 + np.cos(lam) * np.cos(phi)))
    return (translate[0] + scale * k * np.cos(phi) * np.sin(lam),
            translate[1] - scale * k * np.sin(phi))


def _conic(lon, lat, rotate, center, parallels, scale, translate):
    first, second = np.sin(np.radians(parallels))
    n = (first + second) / 2
    c = 1 + first * (2 * n - first)

    def raw(lam, phi):
        r = np.sqrt(c - 2 * n * np.sin(phi)) / n
        return r * np.sin(n * lam), np.sqrt(c) / n - r * np.cos(n * lam)

    lam = np.radians(lon) + np.radians(rotate)
    lam = np.arctan2(np.sin(lam), np.cos(lam))
    x, y = raw(lam, np.radians(lat))
    cx, cy = raw(*np.radians(center))
    return translate[0] + scale * (x - cx), translate[1] - scale * (y - cy)


def _albers_usa(lon, lat, scale, translate):
    """The lower 48 with Alaska and Hawaii inset. NaN outside all three."""
    tx, ty = translate
    parts = (
        (96, (-0.6, 38.7), (29.5, 45.5), scale, (0, 0), (-.455, -.238, .455, .238)),
        (154, (-2, 58.5), (55, 65), scale * .35, (-.307, .201), (-.425, .120, -.214, .234)),
        (157, (-3, 19.9), (8, 18), scale, (-.205, .212), (-.214, .166, -.115, .234)),
    )
    px, py = np.full(len(lon), np.nan), np.full(len(lon), np.nan)
    for rotate, center, parallels, size, (dx, dy), (x0, y0, x1, y1) in parts:
        x, y = _conic(lon, lat, rotate, center, parallels, size, (tx + dx * scale, ty + dy * scale))
        inside = (np.isnan(px) & (x >= tx + x0 * scale) & (x <= tx + x1 * scale)
                  & (y >= ty + y0 * scale) & (y <= ty + y1 * scale))
        px[inside], py[inside] = x[inside], y[inside]
    return px, py


def project(projection: dict, lon, lat):
    lon, lat = np.asarray(lon, dtype=float), np.asarray(lat, dtype=float)
    kind = projection["type"]
    if kind == "affine":
        a, b, d, e, tx, ty = projection["matrix"]
        return a * lon + b * lat + tx, d * lon + e * lat + ty
    if kind == "azimuthal-equal-area":
        return _azimuthal(lon, lat, projection["rotate"], projection["scale"], projection["translate"])
    if kind == "albers-usa":
        return _albers_usa(lon, lat, projection["scale"], projection["translate"])
    raise ValueError(f"unknown map projection {kind!r}")


# ---------------------------------------------------------------------------
# Dots
# ---------------------------------------------------------------------------


def pixels(projection: dict, lon, lat, predicted) -> tuple[np.ndarray, np.ndarray]:
    """The detail pixels these trees fall in, and how many fall in each.
    Aerial predictions index a second layer after the first."""
    x, y = project(projection, lon, lat)
    with np.errstate(invalid="ignore"):
        column, row = np.floor(x * SCALE * DETAIL), np.floor(y * SCALE * DETAIL)
        inside = (column >= 0) & (column < WIDTH) & (row >= 0) & (row < HEIGHT)
    layer = np.asarray(predicted, dtype=bool)[inside].astype(np.int64)
    index = (layer * HEIGHT + row[inside].astype(np.int64)) * WIDTH + column[inside].astype(np.int64)
    found, counts = np.unique(index, return_counts=True)
    return found.astype(np.uint32), np.minimum(counts, 255).astype(np.uint8)


def canvas() -> np.ndarray:
    """One byte per detail pixel for each of the two inks."""
    return np.zeros((2, HEIGHT, WIDTH), dtype=np.uint8)


def add(detail: np.ndarray, found: np.ndarray, counts: np.ndarray) -> None:
    flat = detail.reshape(-1)
    flat[found] = np.minimum(flat[found].astype(np.uint16) + counts, 255)


def render(detail: np.ndarray) -> tuple[bytes, dict[str, str], dict[int, bytes]]:
    """The overview image, its two inks, and the zoomed-in sections that hold a tree."""
    w, h = SIZE
    counts = detail.reshape(2, h, DETAIL, w, DETAIL).sum(axis=(2, 4), dtype=np.uint16)
    occupied = np.count_nonzero(counts)
    if not occupied:
        raise ValueError("no projected tree locations")
    mixed = counts[0].any() and counts[1].any()
    palette = {"city": OCHRE if mixed else GREEN, "aerial": GREEN}
    return paint(counts, palette, area=occupied / SCALE**2), palette, sections(detail, palette)


def sections(detail: np.ndarray, palette: dict[str, str]) -> dict[int, bytes]:
    # Include one pixel of neighbouring points for the 3x3 dot filter, then
    # crop back to the section's edge. An empty section needs no file.
    tiles = {}
    w, h = TILE
    for row in range(GRID):
        for col in range(GRID):
            x, y = col * w, row * h
            left, top = max(0, x - 1), max(0, y - 1)
            region = detail[:, top:y + h + 1, left:x + w + 1]
            if region.any():
                crop = (x - left, y - top, x - left + w, y - top + h)
                tiles[row * GRID + col] = paint(region, palette, crop=crop)
    return tiles


def paint(counts: np.ndarray, palette: dict[str, str], *, area: float | None = None, crop=None) -> bytes:
    drawing = Image.new("RGBA", (counts.shape[2], counts.shape[1]))
    for layer, color in ((counts[1], palette["aerial"]), (counts[0], palette["city"])):
        if not layer.any():
            continue
        core = Image.fromarray(OPACITY[np.minimum(layer, 63)])
        if area is not None and area < 2800:
            # Enlarge sparse markers only on the overview.
            radius = round(SCALE * (1.5 if area < 28 else .85 if area < 420 else .35))
            ink = ImageDraw.Draw(core)
            for y, x in zip(*np.nonzero(layer)):
                ink.ellipse((x - radius, y - radius, x + radius, y + radius), fill=210)
        else:
            core = Image.blend(core, core.filter(ImageFilter.MaxFilter(3)), .62)
        inked = Image.new("RGBA", core.size, color)
        inked.putalpha(core)
        drawing.alpha_composite(inked)
    if crop:
        drawing = drawing.crop(crop)
    encoded = BytesIO()
    drawing.save(encoded, "WEBP", lossless=True)
    return encoded.getvalue()
