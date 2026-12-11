"""Compatibility alias for tree_predictions.point_predict."""
import sys

from tree_predictions import point_predict as implementation

if __name__ == "__main__":
    raise SystemExit(implementation.main())
else:
    sys.modules[__name__] = implementation
