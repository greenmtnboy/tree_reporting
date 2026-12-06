"""Refresh shared published prediction columns in all local inventory exports."""
import argparse
import json
import os
from pathlib import Path

from urban_tree_ml.published_predictions import refresh_inventory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(os.environ.get('TREE_ML_DATA_ROOT','artifacts')))
    parser.add_argument('--source', help='Explicit predictions parquet override. Defaults to the current per-city publications.')
    args = parser.parse_args()
    for path in sorted((args.root/'inventory').glob('*/inventory.parquet')):
        print(json.dumps({'inventory':str(path), **refresh_inventory(path, args.source)}), flush=True)


if __name__ == '__main__':
    main()
