# /// script
# requires-python = ">=3.11"
# dependencies = ["matplotlib==3.11.2", "numpy", "pillow", "scipy", "shapely", "duckdb"]
# ///
"""Render a city edition from its frozen, projected point and cartography snapshot."""

import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import to_rgba
from matplotlib.font_manager import FontProperties
from matplotlib.patches import Circle, ConnectionPatch
from matplotlib.path import Path as MapPath
from PIL import Image
from shapely import from_wkb
from shapely.geometry import Point, box
from shapely.plotting import patch_from_polygon
from treelines_core import PALETTES, draw_circle_fade, draw_map
from treelines_data import project_lonlat
from treelines_posters.share import export_indexed

EDITIONS = Path(__file__).with_name("treelines_posters")
ASSETS = EDITIONS / "assets"
PALETTE = dict(PALETTES["light"], bg="#fcfbf9")
MARGIN = 0.04
FRAME_WIDTH = 0.65


def tracked_caps(
    fig, text, cx, baseline, size, tracking, color, *, accent=None, max_width=None
):
    font = FontProperties(fname=ASSETS / "Jost-Variable.ttf", size=size)
    renderer = fig.canvas.get_renderer()
    em = renderer.points_to_pixels(size)
    advances = []
    for i, letter in enumerate(text):
        width = renderer.get_text_width_height_descent(letter, font, ismath=False)[0]
        gap = tracking * em if i + 1 < len(text) else 0
        if letter == "," or text[i + 1 : i + 2] == ",":
            gap *= 0.4
        advances.append((width + gap) / fig.bbox.width)
    if max_width and sum(advances) > max_width:
        scale = max_width / sum(advances)
        font.set_size(size * scale)
        advances = [width * scale for width in advances]
    pen = cx - sum(advances) / 2
    letter_colors = [color] * len(text)
    if accent:
        word, shade = accent
        start = text.index(word)
        letter_colors[start : start + len(word)] = [shade] * len(word)
    for letter, advance, shade in zip(text, advances, letter_colors):
        if letter != " ":
            fig.text(
                pen, baseline, letter, va="baseline", fontproperties=font, color=shade
            )
        pen += advance


def draw_region(ax, scene, bounds, area, fade=None):
    west, east, south, north = bounds
    empty = np.empty(0)
    draw_map(
        ax, empty, empty, empty, bounds, [], area, 0, scene["water"], None, PALETTE
    )
    if fade:
        window = box(west, south, east, north)
        draw_circle_fade(ax, bounds, fade, PALETTE["bg"])
        ax.images[-1].set_zorder(0.8)
    else:
        window = Point((west + east) / 2, (south + north) / 2).buffer(
            (east - west) / 2, quad_segs=192
        )
        water_clip = patch_from_polygon(window, transform=ax.transData)
        for patch in ax.patches:
            patch.set_clip_path(water_clip)
        for image in list(ax.images):
            image.remove()

    rx, ry = scene["ring_x"], scene["ring_y"]
    show = (rx >= west) & (rx < east) & (ry >= south) & (ry < north)
    boundary = scene["boundary"]
    exterior = window.difference(boundary)
    # Matplotlib treats an empty clip path as no clip. Skip the layer for inland lenses.
    if show.any() and not exterior.is_empty:
        marks = ax.scatter(
            rx[show],
            ry[show],
            s=area,
            color=scene["gray"][show],
            linewidths=0,
            zorder=1.8,
        )
        marks.set_clip_path(patch_from_polygon(exterior, transform=ax.transData))

    clip = patch_from_polygon(
        boundary if fade else boundary.intersection(window), transform=ax.transData
    )
    x, y = scene["x"], scene["y"]
    visible = (x >= west) & (x < east) & (y >= south) & (y < north)
    for group in (
        True,
        False,
    ):  # Print inventory marks above detections, as on the original.
        use = visible & (scene["aerial"] == group)
        dots = ax.scatter(
            x[use],
            y[use],
            s=area,
            color=scene["colors"][use],
            alpha=0.93 if fade else 0.97,
            linewidths=0,
            zorder=2,
        )
        dots.set_clip_path(clip)


def render(city, out):
    edition = EDITIONS / city
    spec = json.loads((edition / "edition.json").read_bytes())
    snapshot = json.loads((edition / "snapshot.json").read_bytes())
    with np.load(edition / "scene.npz", allow_pickle=False) as data:
        scene = dict(data)
    scene["boundary"] = from_wkb(scene.pop("boundary_wkb").tobytes())
    vertices = np.split(scene.pop("water_xy"), scene["water_splits"])
    codes = np.split(scene.pop("water_codes"), scene["water_splits"])
    scene["water"] = [MapPath(v, c) for v, c in zip(vertices, codes)]
    scene["colors"] = scene["rgb"].astype(np.float32) / 255
    if len(scene["x"]) != snapshot["tree_count"] or len(spec["insets"]) != 3:
        raise ValueError(
            "The scene and edition disagree on the tree count or number of insets"
        )
    fade = np.clip(
        (scene["ring_distance_m"] - 250) / (spec["band_width_m"] - 250), 0, 1
    )
    gray = np.tile(to_rgba("#959794"), (len(fade), 1))
    gray[:, 3] = 0.77 * (1 - fade**2 * (3 - 2 * fade))
    scene["gray"] = gray

    paper, ink, green = PALETTE["bg"], PALETTE["text"], PALETTE["aerial"]
    fig = plt.figure(figsize=(18, 15.48), dpi=400, facecolor=paper)
    main = fig.add_axes((-0.056362, 0.104, 0.842724, 0.88434))
    draw_region(main, scene, spec["bounds_km"], 0.145, spec["water_fade"])
    pos = main.get_position()
    west, east = main.get_xlim()
    width = pos.x1 - 0.01 - MARGIN
    main.set_position((MARGIN, pos.y0, width, pos.height))
    main.set_xlim(east - (east - west) * width / pos.width, east)
    if scene["x"].min() < main.get_xlim()[0] or scene["x"].max() > east:
        raise ValueError("The main map would crop counted trees")
    if scene["y"].min() < main.get_ylim()[0] or scene["y"].max() > main.get_ylim()[1]:
        raise ValueError("Counted trees fall outside the vertical frame")

    side = 0.205
    ix = 1 - MARGIN - side - FRAME_WIDTH / (2 * 72 * fig.get_figwidth())
    for inset, iy in zip(spec["insets"], (0.731, 0.452, 0.173)):
        cx, cy = project_lonlat(*inset["lonlat"], spec["projection"])
        radius = inset["diameter_km"] / 2
        limits = (cx - radius, cx + radius, cy - radius, cy + radius)
        zoom = fig.add_axes(
            (ix, iy, side, side * fig.get_figwidth() / fig.get_figheight())
        )
        draw_region(zoom, scene, limits, inset["dot_area"])
        center = np.array([cx, cy])
        for ax in (main, zoom):
            ax.add_patch(
                Circle(
                    center,
                    radius,
                    fill=False,
                    edgecolor=green,
                    linewidth=FRAME_WIDTH,
                    zorder=9,
                    clip_on=False,
                )
            )
        direction = zoom.transData.transform(center) - main.transData.transform(center)
        edge = radius * direction / np.linalg.norm(direction)
        fig.add_artist(
            ConnectionPatch(
                center + edge,
                center - edge,
                main.transData,
                zoom.transData,
                color=green,
                lw=0.45,
                alpha=0.64,
                zorder=2,
            )
        )
        tracked_caps(
            fig, inset["label"].upper(), ix + side / 2, iy - 0.018, 12.5, 0.16, ink
        )
    title = f"{len(scene['x']):,} TREES OF {spec['name'].upper()}"
    tracked_caps(
        fig,
        title,
        0.5,
        0.072,
        31,
        0.42,
        ink,
        accent=("TREES", snapshot["median_color"]),
        max_width=1 - 2 * MARGIN,
    )
    fig.text(
        0.5,
        0.026,
        "   ·   ".join(spec["credits"]),
        va="bottom",
        ha="center",
        fontsize=9.5,
        family=["Segoe UI", "DejaVu Sans"],
        color="#7e857e",
    )
    out.mkdir(exist_ok=True, parents=True)
    file = out / f"{spec['slug']}-three-circles.png"
    fig.savefig(file, dpi=400, facecolor=paper)
    plt.close(fig)
    with Image.open(file) as poster:
        poster.thumbnail((1500, 1500), Image.Resampling.LANCZOS)
        poster.convert("RGB").save(out / "preview.jpg", quality=95, subsampling=0)
    export_indexed(file, out / "reddit" / file.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "edition",
        choices=sorted(p.parent.name for p in EDITIONS.glob("*/edition.json")),
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    render(args.edition, args.output)
