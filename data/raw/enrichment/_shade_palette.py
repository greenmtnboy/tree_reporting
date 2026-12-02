"""The map's leaf-shade palettes, packed per species at publish time.

The browser paints each tree from one list of shades per species: its
growing, autumn and bare shades in that order (`leaf_shades`), with each
phase's length (`leaf_shade_counts`). Every recorded shade is snapped to one
of two palettes fitted over the whole table: a fine one (at most
`FINE_SHADE_BUDGET` colours) for everything drawing many colours from one
layer, and `OVERVIEW_SHADE_COUNT` k-means colours for the overview tiles,
where each colour costs a layer (`leaf_shades_overview`). Fitting them in the
browser cost its first load about 0.3 s, so the table carries them.

The fits are ports of `fittedShadeMap` and `fineShadeMap` in
src/src/lib/foliageSeason.ts, which the worker still runs on a table
published without these columns. tests/fixtures/shade_palette.json holds
both to the same answers.

Because the palettes span the whole table, a changed shade anywhere moves
them: every writer packs the table it writes (`with_packed_shades`), and the
upload refuses a file whose packing is stale (`assert_packed_shades`).
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable

import pyarrow as pa

OVERVIEW_SHADE_COUNT = 8
FINE_SHADE_BUDGET = 200
BARE_BRANCH_COLOR = "#8a7f73"
PACKED_COLUMNS = ("leaf_shades", "leaf_shades_overview", "leaf_shade_counts")
PACKED_FIELDS = [
    ("leaf_shades", pa.list_(pa.string())),
    ("leaf_shades_overview", pa.list_(pa.string())),
    ("leaf_shade_counts", pa.list_(pa.int32())),
]

Rgb = tuple[float, float, float]
_HEX = re.compile(r"#?([0-9a-fA-F]{6})")


def _rgb(value: str) -> Rgb | None:
    m = _HEX.fullmatch(value.strip())
    if not m:
        return None
    n = int(m.group(1), 16)
    return ((n >> 16) & 255, (n >> 8) & 255, n & 255)


def _round(v: float) -> int:
    """JavaScript's Math.round: halves go up."""
    return math.floor(v + 0.5)


def _hex(c: Iterable[float]) -> str:
    return "#" + "".join(f"{_round(v):02x}" for v in c)


def _distance(c: Rgb, p: Rgb) -> float:
    r_mean = (c[0] + p[0]) / 2
    dr, dg, db = c[0] - p[0], c[1] - p[1], c[2] - p[2]
    return (2 + r_mean / 256) * dr * dr + 4 * dg * dg + (2 + (255 - r_mean) / 256) * db * db


def _green_led(c: Rgb) -> bool:
    return c[1] >= c[0] and c[1] >= c[2]


def _colors(hexes: Iterable[str]) -> dict[str, Rgb]:
    out: dict[str, Rgb] = {}
    for h in hexes:
        c = _rgb(h)
        if c is not None:
            out[h] = c
    return out


def fitted_shade_map(hexes: Iterable[str], count: int, iterations: int = 12) -> dict[str, str]:
    shades = _colors(hexes)
    points = list(shades.values())
    if not points or count < 1:
        return {}
    mean = tuple(sum(c[i] for c in points) / len(points) for i in range(3))
    first = points[0]
    for c in points:
        if _distance(c, mean) < _distance(first, mean):
            first = c
    centres: list[Rgb] = [first]
    nearest_so_far = [_distance(c, first) for c in points]
    while len(centres) < min(count, len(points)):
        far = 0
        for i in range(1, len(points)):
            if nearest_so_far[i] > nearest_so_far[far]:
                far = i
        if nearest_so_far[far] == 0:
            break
        centres.append(points[far])
        nearest_so_far = [min(d, _distance(points[i], points[far])) for i, d in enumerate(nearest_so_far)]

    def nearest(c: Rgb, among: list[int]) -> int:
        best, best_distance = among[0], math.inf
        for j in among:
            d = _distance(c, centres[j])
            if d < best_distance:
                best, best_distance = j, d
        return best

    every = list(range(len(centres)))
    for _ in range(iterations):
        sums = [[0.0, 0.0, 0.0, 0] for _ in centres]
        for c in points:
            s = sums[nearest(c, every)]
            s[0] += c[0]
            s[1] += c[1]
            s[2] += c[2]
            s[3] += 1
        centres = [(s[0] / s[3], s[1] / s[3], s[2] / s[3]) if s[3] else centres[j] for j, s in enumerate(sums)]
    paints = [_hex(c) for c in centres]
    greens = [j for j in every if _green_led(centres[j])]
    return {h: paints[nearest(c, greens if _green_led(c) and greens else every)] for h, c in shades.items()}


def fine_shade_map(hexes: Iterable[str], budget: int = FINE_SHADE_BUDGET) -> dict[str, str]:
    colors = _colors(hexes)
    step = 1
    while step <= 256:
        bins: dict[tuple[int, int, int], list[str]] = {}
        for h, c in colors.items():
            bins.setdefault((int(c[0]) // step, int(c[1]) // step, int(c[2]) // step), []).append(h)
        if len(bins) <= budget:
            out: dict[str, str] = {}
            for members in bins.values():
                paint = _hex(sum(colors[h][i] for h in members) / len(members) for i in range(3))
                out.update((h, paint) for h in members)
            return out
        step += 1 if step < 8 else 2
    return {}


def phase_shades(row: dict) -> tuple[list[str], list[str], list[str]]:
    """A species' growing, autumn and bare lists, as speciesShadeSql in src/src/lib/foliageSeason.ts picks them."""
    growing = row.get("foliage_colors") or []
    fall = row.get("fall_foliage_colors") or []
    evergreen = row.get("is_evergreen")
    autumn = growing if evergreen is True or not fall else fall
    bare = [row.get("trunk_color") or BARE_BRANCH_COLOR] if evergreen is False else growing
    return [s for s in growing if s], [s for s in autumn if s], [s for s in bare if s]


def packed_shades(rows: list[dict]) -> list[tuple[list[str] | None, list[str] | None, list[int] | None]]:
    """Each row's (fine shades, overview shades, phase lengths); Nones for a row with no shade."""
    phases = [phase_shades(r) for r in rows]
    exact = sorted({s for p in phases for phase in p for s in phase})
    overview, fine = fitted_shade_map(exact, OVERVIEW_SHADE_COUNT), fine_shade_map(exact)
    out: list[tuple[list[str] | None, list[str] | None, list[int] | None]] = []
    for p in phases:
        kept = [[s for s in phase if s in fine] for phase in p]
        flat = [s for phase in kept for s in phase]
        if not flat:
            out.append((None, None, None))
            continue
        out.append(([fine[s] for s in flat], [overview[s] for s in flat], [len(phase) for phase in kept]))
    return out


def with_packed_shades(table: pa.Table) -> pa.Table:
    """The table with its packed columns recomputed from its shades."""
    columns = list(zip(*packed_shades(table.to_pylist()))) or [(), (), ()]
    for (name, dtype), values in zip(PACKED_FIELDS, columns):
        array = pa.array(list(values), type=dtype)
        if name in table.schema.names:
            table = table.set_column(table.schema.get_field_index(name), name, array)
        else:
            table = table.append_column(pa.field(name, dtype), array)
    return table


def assert_packed_shades(table: pa.Table) -> None:
    """Refuse a table whose packed columns do not match its shades."""
    fresh = with_packed_shades(table)
    for name in PACKED_COLUMNS:
        if name not in table.schema.names or not table.column(name).equals(fresh.column(name)):
            raise RuntimeError(f"{name} is stale: pack the table with with_packed_shades before writing it")
