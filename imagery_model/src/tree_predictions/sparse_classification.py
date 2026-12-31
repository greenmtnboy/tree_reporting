"""Opt-in FP32 size and taxonomy heads for the ranked ONNX block predictor.

The center head stays dense for peak finding. DBH, crown and taxonomy
share one set of packed 3x3 patches. This module loads lazily so ordinary
prediction commands do not need torch at import.
"""

from copy import deepcopy

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

# The ranked bulk graph uses a five-cell NMS kernel and keeps two cells on
# each side of every core. Bump the graph cache version if this layout changes.
RING = 2
PACK_SIDE = 32
CAPACITY = PACK_SIDE**2


class SparseHeads(nn.Module):
    """Export adapter for RawImageryTreeModel's ConvBlock + 1x1 heads."""

    def __init__(self, network):
        super().__init__()
        # Expose the cropped feature map through forward_region. Keep the
        # original model untouched for dense retries and other sessions.
        self.network = deepcopy(network).eval()
        self.genus = self.network.genus_head
        self.species = self.network.species_head
        self.dbh = self.network.dbh_head
        self.crown = self.network.crown_head
        # forward_region crops every head. Only one identity output is
        # needed for the shared patches. The other placeholders are discarded.
        self.network.dbh_head = nn.Identity()
        self.network.crown_head = None
        self.network.genus_head = nn.Identity()
        self.network.species_head = nn.Identity()

    @staticmethod
    def _apply_head(head, patches):
        # A stride of three visits the center of each disjoint 3x3 patch.
        conv, norm, activation = head[0]
        features = F.conv2d(patches, conv.weight, conv.bias, stride=3)
        return head[1](activation(norm(features)))

    def forward_region(self, image, start: int, size: int):
        out = self.network.forward_region(image, start, size)
        features = out.pop("genus_logits")
        out.pop("species_logits")
        core = size - 2 * RING
        # Only compare within this core. Across a seam the adjacent window
        # supplies the scores, so it is too early to suppress edge peaks.
        center = out["center_logits"][:, RING:-RING, RING:-RING]
        pooled = F.max_pool2d(center[:, None], 5, stride=1, padding=RING)[:, 0]
        # Admit near ties. The stitched decoder still owns thresholds and ties.
        peaks = torch.where(center >= pooled - 1e-5, center, torch.full_like(center, -1e6))
        scores, indices = peaks.flatten(1).topk(CAPACITY, dim=1, sorted=False)
        out["candidate_index"] = indices.float()
        out["candidate_floor"] = scores.amin(1).sigmoid()

        # Even a corner peak has a full 3x3 neighborhood in the returned ring.
        y, x = indices // core + RING, indices % core + RING
        offsets = torch.tensor(
            [dy * size + dx for dy in (-1, 0, 1) for dx in (-1, 0, 1)],
            device=image.device,
        )
        pixels = (y * size + x)[:, :, None] + offsets
        batch, channels = features.shape[:2]
        pixels = pixels.reshape(batch, 1, -1).expand(-1, channels, -1)
        gathered = features.flatten(2).gather(2, pixels)
        patches = gathered.reshape(batch, channels, PACK_SIDE, PACK_SIDE, 3, 3)
        patches = patches.transpose(3, 4).reshape(batch, channels, 3 * PACK_SIDE, 3 * PACK_SIDE)
        out["dbh_log1p"] = self._apply_head(self.dbh, patches).squeeze(1)
        if self.crown is not None:
            out["crown_log1p"] = self._apply_head(self.crown, patches).squeeze(1)
        out["genus_logits"] = self._apply_head(self.genus, patches)
        out["species_logits"] = self._apply_head(self.species, patches)
        return out


TAXON_MAPS = ("genus_id", "genus_confidence", "species_id", "species_confidence")
CANDIDATE_MAPS = (*TAXON_MAPS, "dbh_log1p", "crown_log1p")


class BlockClasses:
    """Hold window-local sizes and rankings until the stitched center map has been decoded."""

    def __init__(self, n: int, core: int):
        self.n = n
        self.core = core
        self.batches = []

    def add(self, indices, maps):
        """Keep candidate maps (including dense retries) out of stitching."""
        rows = np.full(self.n * self.n, -1, dtype=np.int32)
        rows[indices] = np.arange(len(indices))
        candidates = maps.get("candidate_index")
        classes = {key: maps[key].numpy() for key in CANDIDATE_MAPS if key in maps}
        self.batches.append((rows, candidates, classes))
        return {
            key: value
            for key, value in maps.items()
            if key not in classes and key not in ("candidate_index", "candidate_floor")
        }

    def gather(self, ys, xs):
        """Gather each size or ranking at the retained peaks in its source window."""
        # Ring peaks participate in suppression, but are discarded before publication.
        # Never wrap their negative coordinates onto a neighbouring window.
        row, y = np.divmod(ys - RING, self.core)
        col, x = np.divmod(xs - RING, self.core)
        inside = (row >= 0) & (row < self.n) & (col >= 0) & (col < self.n)
        windows = np.where(inside, row * self.n + col, 0)
        result = {
            key: np.full((*v.shape[1:-2], len(ys)), -1, dtype=v.dtype)
            for key, v in self.batches[0][2].items()
        }
        for rows, candidates, classes in self.batches:
            batch = rows[windows]
            peaks = np.flatnonzero(inside & (batch >= 0))
            if not len(peaks):
                continue
            b = batch[peaks]
            if candidates is None:
                # A dense retry returned full maps including the outer ring.
                iy, ix = y[peaks] + RING, x[peaks] + RING
            else:
                # One temporary slot per core cell, instead of a dense map per rank.
                indices = candidates.numpy().astype(np.int32)
                slots = np.full((len(indices), self.core**2), -1, dtype=np.int16)
                slots[np.arange(len(indices))[:, None], indices] = np.arange(
                    CAPACITY, dtype=np.int16
                )
                slot = slots[b, y[peaks] * self.core + x[peaks]]
                valid = slot >= 0
                peaks, b = peaks[valid], b[valid]
                iy, ix = np.divmod(slot[valid], PACK_SIDE)
            for key, values in classes.items():
                result[key][..., peaks] = values[b, ..., iy, ix].T
        return result
