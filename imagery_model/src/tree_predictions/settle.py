"""The rules that turn a run's raw detections into staged rows, over whole columns.

A country's region is ten million detections: as a Python object each, they
did not fit in 30 GB. Everything here takes and returns arrays, and needs only
numpy and pyarrow, so a worker can run it as well as this machine.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import numpy as np

METRES_PER_DEGREE = 111_320.0


def inside(boundary: Any, latitudes, longitudes) -> np.ndarray:
    """``Boundary.contains`` (data/raw/shared/boundary.py) for every point: even-odd over its
    rings, half-open, so a point on a shared edge is in exactly one of two polygons."""
    lat, lon = np.asarray(latitudes, dtype=float), np.asarray(longitudes, dtype=float)
    result = np.zeros(len(lat), dtype=bool)
    lat_min, lat_max, lon_min, lon_max = boundary.box
    near = np.flatnonzero((lat >= lat_min) & (lat <= lat_max) & (lon >= lon_min) & (lon <= lon_max))
    if not len(near):
        return result
    near = near[np.argsort(lat[near], kind="stable")]
    y, x = lat[near], lon[near]
    odd = np.zeros(len(near), dtype=bool)
    edges = np.array([(*a, *b) for ring in boundary.rings for a, b in zip(ring, ring[1:]) if a[1] != b[1]])
    # An edge crosses the scanlines of the points from its lower end up to, not at, its upper end.
    starts = np.searchsorted(y, np.minimum(edges[:, 1], edges[:, 3]), side="left")
    stops = np.searchsorted(y, np.maximum(edges[:, 1], edges[:, 3]), side="left")
    for k in np.flatnonzero(stops > starts):
        lon0, lat0, lon1, lat1 = edges[k]
        rows = slice(starts[k], stops[k])
        odd[rows] ^= x[rows] < lon0 + (y[rows] - lat0) * (lon1 - lon0) / (lat1 - lat0)
    result[near] = odd
    return result


def on_ground(boundaries: Iterable[Any], elsewhere: Callable[[float, float], bool], latitudes, longitudes) -> np.ndarray:
    """Whether each point is in one of *boundaries*, or else *elsewhere* says it is ours."""
    lat, lon = np.asarray(latitudes, dtype=float), np.asarray(longitudes, dtype=float)
    ours = np.zeros(len(lat), dtype=bool)
    for boundary in boundaries:
        ours |= inside(boundary, lat, lon)
    for k in np.flatnonzero(~ours):
        ours[k] = elsewhere(float(lat[k]), float(lon[k]))
    return ours


def _close_pairs(x: np.ndarray, y: np.ndarray, owner: np.ndarray, radius: float) -> tuple[np.ndarray, np.ndarray]:
    """Every pair of rows of different owners within *radius*, once."""
    cx, cy = np.floor(x / radius).astype(np.int64), np.floor(y / radius).astype(np.int64)
    cx, cy = cx - cx.min() + 1, cy - cy.min() + 1
    width = int(cy.max()) + 2
    cell = cx * width + cy
    order = np.argsort(cell, kind="stable")
    cells = cell[order]
    firsts, seconds = [], []
    # Half the neighbourhood: the other half is the same pairs from the other side.
    for step in (0, 1, width - 1, width, width + 1):
        start = np.searchsorted(cells, cells + step, side="left")
        count = np.searchsorted(cells, cells + step, side="right") - start
        a = np.repeat(np.arange(len(cells)), count)
        b = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count) + np.repeat(start, count)
        if step == 0:
            a, b = a[b > a], b[b > a]
        a, b = order[a], order[b]
        close = (owner[a] != owner[b]) & (np.hypot(x[a] - x[b], y[a] - y[b]) <= radius)
        firsts.append(a[close])
        seconds.append(b[close])
    return np.concatenate(firsts), np.concatenate(seconds)


def seam_survivors(latitudes, longitudes, scores, owner, radius_m: float) -> np.ndarray:
    """False for the lower-scoring of two detections with different owners within *radius_m*.

    *owner* is the tile that predicted a row. Detections of one tile were
    already peak-suppressed by the model and are left alone. Highest score
    first (of equals, the first row), a row stays unless one already kept is
    that close, so a row lost to a neighbour does not cost another its place.
    """
    lat, lon = np.asarray(latitudes, dtype=float), np.asarray(longitudes, dtype=float)
    scores, owner = np.asarray(scores, dtype=float), np.asarray(owner)
    keep = np.ones(len(lat), dtype=bool)
    if len(lat) < 2:
        return keep
    m_lon = METRES_PER_DEGREE * np.cos(np.radians(lat.mean()))
    a, b = _close_pairs(lon * m_lon, lat * METRES_PER_DEGREE, owner, radius_m)
    rivals: dict[int, list[int]] = {}
    for p, q in zip(a.tolist(), b.tolist()):
        rivals.setdefault(p, []).append(q)
        rivals.setdefault(q, []).append(p)
    kept: set[int] = set()
    for row in sorted(rivals, key=lambda k: (-scores[k], k)):
        if any(other in kept for other in rivals[row]):
            keep[row] = False
        else:
            kept.add(row)
    return keep


def leaf_habits(names: list[Any], weights: list[Any], habit_of: Callable[[str | None], str | None],
                min_share: float, *, conifer: str, deciduous: str, evergreen: str):
    """The habit holding at least *min_share* of each row's candidate probability, else null.

    *names* and *weights* are a column for each candidate rank. The share is
    over every named candidate, so one without a habit counts against them all;
    a row whose names have no probabilities weighs them equally. Conifers are
    evergreens too: candidates that are evergreen together but not conifer
    enough on their own are *evergreen*.
    """
    import pyarrow as pa
    import pyarrow.compute as pc

    rows = len(names[0]) if names else 0
    kinds = (conifer, deciduous, evergreen)
    share = [np.nan_to_num(np.asarray(w, dtype=float), nan=0.0) for w in weights]
    given = [~np.isnan(np.asarray(w, dtype=float)) for w in weights]
    unweighted = ~np.any(given, axis=0) if rows else np.zeros(0, dtype=bool)
    total = np.zeros(rows)
    mass = {kind: np.zeros(rows) for kind in kinds}
    for column, weight, has in zip(names, share, given):
        encoded = pc.dictionary_encode(column)
        encoded = encoded.combine_chunks() if isinstance(encoded, pa.ChunkedArray) else encoded
        labels = encoded.dictionary.to_pylist()
        codes = encoded.indices.fill_null(len(labels)).to_numpy(zero_copy_only=False)
        named = np.array([bool(label) for label in labels] + [False])[codes]
        weight = np.where(named, np.where(unweighted, 1.0, np.where(has, weight, 0.0)), 0.0)
        total += weight
        habits = [habit_of(label) for label in labels] + [None]
        for kind in kinds:
            mass[kind] += np.where(np.array([h == kind for h in habits])[codes], weight, 0.0)
    floor = min_share * total - 1e-9
    called = total > 0
    choice = np.select(
        [~called, mass[conifer] >= floor, mass[deciduous] >= floor, mass[conifer] + mass[evergreen] >= floor],
        [3, 0, 1, 2], default=3,
    ).astype(np.int32)
    return pa.DictionaryArray.from_arrays(
        pa.array(choice, mask=choice == 3), pa.array(kinds, pa.string())).cast(pa.string())
