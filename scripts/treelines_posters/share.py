"""Full-resolution, indexed PNG sharing export."""

import numpy as np
from PIL import Image


def export_indexed(file, dest):
    with Image.open(file) as im:
        assert im.mode == "RGBA" and im.getextrema()[3] == (255, 255)
        pixels = np.asarray(im)
        height, width = pixels.shape[:2]

        def color_codes(start):
            return pixels[start : start + 192].view("<u4").reshape(-1, width) & 0xFFFFFF

        frequencies = np.zeros(1 << 24, dtype=np.int64)
        for start in range(0, height, 192):
            codes, counts = np.unique(color_codes(start), return_counts=True)
            frequencies[codes] += counts
        used = np.flatnonzero(frequencies)
        rgb = ((used[:, None] >> np.array([0, 8, 16])) & 255).astype(np.int32)
        weights = frequencies[used] ** 0.4
        chosen = frequencies[used].argmax()
        error = np.full(len(used), np.inf)
        mapping = np.zeros(len(used), dtype=np.uint8)
        palette = []
        for i in range(min(256, len(used))):
            palette.append(rgb[chosen])
            squared = ((rgb - rgb[chosen]) ** 2).sum(axis=1)
            mapping[squared < error] = i
            error = np.minimum(error, squared)
            chosen = (weights * error).argmax()
        lookup = np.zeros(1 << 24, dtype=np.uint8)
        lookup[used] = mapping
        indexed = np.empty((height, width), dtype=np.uint8)
        for start in range(0, height, 192):
            indexed[start : start + 192] = lookup[color_codes(start)]
        png = Image.fromarray(indexed)
        png.putpalette(np.asarray(palette, dtype=np.uint8).tobytes())
        dest.parent.mkdir(parents=True, exist_ok=True)
        png.save(dest, optimize=True, dpi=(400, 400))
        rmse = np.sqrt(np.average(error, weights=frequencies[used]) / 3)
        with Image.open(dest) as exported:
            assert (
                exported.size == im.size == (7200, 6192)
                and dest.stat().st_size < 20_000_000
            )
            exported.verify()
        print(dest.name, dest.stat().st_size, f"RGB RMSE {rmse:.2f}/255", flush=True)
