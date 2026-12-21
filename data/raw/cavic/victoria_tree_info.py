#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Victoria's tree inventory, from the city's ArcGIS Hub.

Source: "Tree Species (Parks trees database)"
(`OpenData/OpenData_Parks/MapServer/15`) on `opendata.victoria.ca`, 34,981
rows.  Paging, the freshness watermark and Esri's epoch-milliseconds live in
`shared.platforms.arcgis`.

**The dataset title undersells it.**  It sits under the Parks service and
says "Parks trees database", but `TreeCategory` shows it is the whole
municipal inventory: 14,006 park trees, 9,888 boulevard, 7,125 setback, 1,619
hardscape, plus medians, frontages and 58 private trees the city tracks.  All
of them are published -- the category is what the city maintains the tree
under, not a statement about whether it exists.

**`SiteID` is a real per-tree key**: 34,981 distinct values across 34,981
rows, none null.  The layer also carries a `Site` column, which looks like an
id and is not -- 5,913 distinct values over the same rows, with `1` on 11,603
of them.  That is the DC `FACILITYID` trap in miniature, and checking the
whole column rather than a first page is what separates the two.

**`Species` and `BotanicalName` are the same column twice** -- zero rows
differ, measured with a server-side `Species <> BotanicalName` count.
`BotanicalName` is read because it is the one that says what it holds.

**`Trunks` is the stem count** (1 on 32k trees, 2-20 on about 2.5k),
published as `stem_count`; `0` and `-1` are no count.  **A multi-stem tree's
`DiameterAtBreastHeight` is its stems' sum**: within a species, multi-stem
trees run 1.17x a single tree's diameter at two stems, 1.43x at three, 1.41x
at four and 1.80x at five or more -- the sum's curve, where the combined
diameter's is flat near 0.9x (docs/MULTI_STEM.md, 2026-12-21).  It is
published as the combined diameter, the sum over the square root of the
count, before the centimetre range below is applied.
"""

import sys
from datetime import date
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, iter_features
from shared.diameters import combined_from_sum, stem_count
from shared.ingest import (
    cm_to_inches,
    enforce_tree_schema,
    normalize_species,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://maps.victoria.ca/server/rest/services/OpenData/"
    "OpenData_Parks/MapServer/15",
    timeout=180,
)

# No lat/lon columns, so the geometry carries the position; `out_sr=4326`
# reprojects it server-side out of the layer's BC Albers storage.
OUT_FIELDS = "SiteID,BotanicalName,DiameterAtBreastHeight,TreeCategory,Trunks"

# Centimetres, as every Canadian portal publishes.  21 rows record 0, which is
# an unmeasured tree rather than one of no width; the top of the column is
# 267 cm, which on southern Vancouver Island is an ordinary Douglas-fir.
MIN_DBH_CM = 1.0
MAX_DBH_CM = 400.0


def parse_dbh(value) -> float | None:
    """Centimetres to inches, with the unmeasured ends dropped to null."""
    try:
        cm = float(value)
    except (TypeError, ValueError):
        return None
    if cm < MIN_DBH_CM or cm > MAX_DBH_CM:
        return None
    return cm_to_inches(cm)


def iter_row_chunks():
    """One ArcGIS page at a time."""
    return iter_features(
        LAYER, out_fields=OUT_FIELDS, return_geometry=True, out_sr=4326
    )


def transform(features: list[dict]) -> pa.Table:
    tree_id: list[str | None] = []
    species: list[str | None] = []
    plant_date: list[date | None] = []
    latitude: list[float | None] = []
    longitude: list[float | None] = []
    dbh: list[float | None] = []
    stems: list[int | None] = []

    for feature in features:
        rec = feature.get("attributes") or {}
        geom = feature.get("geometry") or {}
        raw_id = str(rec.get("SiteID") or "").strip()
        if not raw_id:
            continue

        tree_id.append(f"vic-{raw_id}")
        species.append(normalize_species(rec.get("BotanicalName")))
        # The inventory records no planting date.  Still a typed date32 column:
        # an untyped pa.null() lands in the parquet as INT32 and breaks year().
        plant_date.append(None)
        latitude.append(geom.get("y"))
        longitude.append(geom.get("x"))
        trunks = stem_count(rec.get("Trunks"))
        stems.append(trunks)
        raw_cm = rec.get("DiameterAtBreastHeight")
        if isinstance(raw_cm, (int, float)) and not isinstance(raw_cm, bool):
            raw_cm = combined_from_sum(float(raw_cm), trunks)
        dbh.append(parse_dbh(raw_cm))

    return pa.table(
        {
            "tree_id": pa.array(tree_id, type=pa.string()),
            "city": pa.array(["CAVIC"] * len(tree_id), type=pa.string()),
            "species": pa.array(species, type=pa.string()),
            "plant_date": pa.array(plant_date, type=pa.date32()),
            "latitude": pa.array(latitude, type=pa.float64()),
            "longitude": pa.array(longitude, type=pa.float64()),
            "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
            "stem_count": pa.array(stems, type=pa.int32()),
        }
    )


def tree_info() -> pa.Table:
    table = stream_to_table(iter_row_chunks(), transform, label="Victoria OpenData")
    table = validate_coordinates(table, city="Victoria", city_code="CAVIC")
    table = enforce_tree_schema(
        table, city="Victoria", data_source="VICTORIA_OPENDATA"
    )
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
