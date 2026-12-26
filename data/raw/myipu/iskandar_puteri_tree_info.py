#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Iskandar Puteri's trees: the city council's (MBIP) Inventori Pokok.

31,002 trees surveyed in 2022-23 along the council's main roads and town
centres, on ArcGIS Online, with a few edits since. The layer states no licence, so the trees are displayed with attribution only.

**Keyed on `globalid`**; the council's own `tree_tag` repeats once and is
missing once.  Dropped: the trees whose treatment (`status_pen`) is `Tebang`
or `Telah Ditebang`, felled, 89 of them.  The layer also names its editors,
which this never reads.

`nama_saint` is the binomial with both words capitalised.  `diameter` is the
trunk diameter in centimetres, `total_heig` the height in metres, and
`crown_widt` two crown widths, `4.5*3.8`, whose mean is published.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (  # noqa: E402
    cm_to_inches,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.tree_rows import positive, tree_table  # noqa: E402

LAYER = FeatureLayer(
    "https://services6.arcgis.com/8GJqUgU0VtLv244p/arcgis/rest/services/Inventori_Pokok/FeatureServer/0",
    timeout=300,
)
OUT_FIELDS = "FID,globalid,nama_saint,diameter,total_heig,crown_widt,status_pen"


def felled(attrs: dict) -> bool:
    return "tebang" in (attrs.get("status_pen") or "").lower()


def binomial(value: str | None) -> str | None:
    """`Syzygium Myrtifolium` -> `Syzygium myrtifolium`."""
    text = " ".join((value or "").split())
    return text.capitalize() or None


def crown_width(value: str | None) -> float | None:
    widths = [w for part in (value or "").split("*") if (w := positive(part, below=40))]
    return sum(widths) / len(widths) if widths else None


def transform(features: list[dict]) -> pa.Table:
    rows = []
    for feature in features:
        attrs = feature["attributes"]
        if felled(attrs):
            continue
        lat, lon = esri_point(feature.get("geometry"))
        centimetres = positive(attrs.get("diameter"), below=500)
        rows.append(
            {
                "tree_id": f"mbip-{attrs['globalid'].strip('{}').lower()}",
                "species": binomial(attrs.get("nama_saint")),
                "latitude": lat,
                "longitude": lon,
                "diameter_at_breast_height": cm_to_inches(centimetres) if centimetres else None,
                "height_m": positive(attrs.get("total_heig"), below=60),
                "crown_width_m": crown_width(attrs.get("crown_widt")),
            }
        )
    return tree_table("MYIPU", rows)


def tree_info() -> pa.Table:
    pages = iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True, order_by="FID")
    table = stream_to_table(pages, transform, label="Iskandar Puteri")
    table = validate_coordinates(table, city="Iskandar Puteri", city_code="MYIPU")
    return enforce_tree_schema(table, city="Iskandar Puteri", data_source="ISKANDAR_PUTERI_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
