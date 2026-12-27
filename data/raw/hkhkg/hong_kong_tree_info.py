#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Hong Kong's highway trees: the Highways Department's tree register, on CSDI.

Source: `hyd_rcd_1632210213867_60179` on the Common Spatial Data
Infrastructure portal, an ArcGIS FeatureServer republished quarterly
(free to reproduce and distribute, commercially or not, with the government
acknowledged; https://portal.csdi.gov.hk/csdi-webpage/doc/TNC).  302,009
trees when this was written: what the department keeps along the public roads
of the whole territory.  The parks are the Leisure and Cultural Services
Department's (`hong_kong_lcsd_tree_info.py`); no LCSD tree stands within half
a metre of a highway tree, so nothing is recorded twice.

**Keyed on `TREE_ID`** (`RTR0112339`), the department's tree number: unique
and non-null over the layer.

**`SPEC_TYPE` is a coded domain** of 805 names, `Ficus microcarpa 榕樹(細葉榕)`:
the binomial, sometimes `(syn. ...)`, then the Chinese name.  The Latin part
is kept.  Three codes are no name and publish as `Unknown`: -2 "Unidentified"
(57,935 trees, 19%), -3 "Others" and -1 "Undefined".

`DBH` is in millimetres (none under 95, the register's threshold), `HEIGHT`
and `SPREAD` in metres.  There is no planting date.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.csdi import latin_name, tree_layer  # noqa: E402
from shared.ingest import (  # noqa: E402
    cm_to_inches,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.arcgis import coded_value_domain, esri_point, iter_features  # noqa: E402
from shared.tree_rows import positive, tree_table  # noqa: E402

LAYER = tree_layer("hyd_rcd_1632210213867_60179")
OUT_FIELDS = "OBJECTID,TREE_ID,SPEC_TYPE,DBH,HEIGHT,SPREAD"


def make_transform(names: dict[str, str]):
    def transform(features: list[dict]) -> pa.Table:
        rows = []
        for feature in features:
            attrs = feature["attributes"]
            lat, lon = esri_point(feature.get("geometry"))
            millimetres = positive(attrs.get("DBH"))
            rows.append(
                {
                    "tree_id": f"hyd-{attrs['TREE_ID']}" if attrs.get("TREE_ID") else None,
                    "species": latin_name(names.get(str(attrs.get("SPEC_TYPE")))),
                    "latitude": lat,
                    "longitude": lon,
                    "diameter_at_breast_height": cm_to_inches(millimetres / 10) if millimetres else None,
                    "height_m": positive(attrs.get("HEIGHT")),
                    "crown_width_m": positive(attrs.get("SPREAD")),
                }
            )
        return tree_table("HKHKG", rows)

    return transform


def tree_info() -> pa.Table:
    names = coded_value_domain(LAYER, "SPEC_TYPE")
    pages = iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True)
    table = stream_to_table(pages, make_transform(names), label="Hong Kong HyD")
    table = validate_coordinates(table, city="Hong Kong", city_code="HKHKG")
    return enforce_tree_schema(table, city="Hong Kong", data_source="HONGKONG_HYD")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
