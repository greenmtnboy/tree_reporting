"""Opt-in FP32 taxonomy heads for the ranked ONNX block predictor.

The original network still computes every center, DBH and crown. Only the
two classification heads operate on packed 3x3 patches. This module is
loaded lazily so ordinary prediction commands do not need torch at import.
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
        self.network.genus_head = nn.Identity()
        self.network.species_head = nn.Identity()

    @staticmethod
    def _classify(head, patches):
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
        out["genus_logits"] = self._classify(self.genus, patches)
        out["species_logits"] = self._classify(self.species, patches)
        return out


def unpack(maps, floor: float):
    """Restore the normal ranked layout, or request a dense batch on saturation."""
    lowest = maps.pop("candidate_floor").numpy()
    if not np.all(lowest < floor):
        return None
    indices = maps.pop("candidate_index").numpy().astype(np.int32)
    side = maps["center_logits"].shape[-1]
    y, x = np.divmod(indices, side - 2 * RING)
    y += RING
    x += RING
    for key in ("genus_id", "genus_confidence", "species_id", "species_confidence"):
        values = maps[key].numpy()
        # -1 cannot be a taxon id. A missed peak in the final records forces
        # a dense retry, while peaks in the outer ring are discarded as usual.
        full = np.full((*values.shape[:-2], side, side), -1, dtype=values.dtype)
        for i in range(len(values)):
            full[i][..., y[i], x[i]] = values[i].reshape(*values.shape[1:-2], -1)
        maps[key] = torch.from_numpy(full)
    return maps
