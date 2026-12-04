"""Regression for gray context leaking out of a circular Boston detail."""

import sys
import unittest
from pathlib import Path

import numpy as np
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from render_treelines_poster import PALETTE, draw_region, plt


class CircularDetail(unittest.TestCase):
    def test_context_in_square_corner_stays_outside_the_lens(self):
        fig, ax = plt.subplots()
        self.addCleanup(plt.close, fig)
        fig.set_facecolor(PALETTE["bg"])
        x = np.array([0.0])
        scene = {
            "boundary": box(-1.1, -1.1, 1.1, 1.1).difference(box(0.82, 0.82, 1.1, 1.1)),
            "water": [],
            "ring_x": np.array([0.9]),
            "ring_y": np.array([0.9]),
            "gray": np.array([[0.5, 0.5, 0.5, 1]]),
            "x": x,
            "y": x,
            "aerial": np.array([True]),
            "colors": np.array([[0, 0.5, 0]]),
        }
        draw_region(ax, scene, (-1, 1, -1, 1), 12)
        self.assertEqual(sum(len(artist.get_offsets()) for artist in ax.collections), 1)
