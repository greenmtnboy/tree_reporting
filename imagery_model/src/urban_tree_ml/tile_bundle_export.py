"""Compatibility alias for tree_predictions.tile_bundle_export."""
import sys

from tree_predictions import tile_bundle_export as implementation

if __name__ == "__main__":
    raise SystemExit(implementation.main())
else:
    sys.modules[__name__] = implementation
