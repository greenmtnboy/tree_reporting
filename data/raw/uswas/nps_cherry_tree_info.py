#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""The National Park Service's cherry trees on the National Mall and Memorial
Parks (NAMA), from the park's ArcGIS Online layer "NAMA Cherry Trees 2021"
(item 5a35a9920b054e33a4d8ae08cb41592a; the IRMA DataStore record is
"Cherry Trees, National Mall and Memorial Parks").

3,750 trees (2026-11-29) around the Tidal Basin, East and West Potomac Park,
the Washington Monument grounds and the memorials, surveyed 2017-2021 with a
GNSS receiver.  The District's street-tree layer stops at the park boundary,
so before this the only trees here were OSM nodes and imagery predictions.
A U.S. federal work, public domain; the layer's licence text is the NPS's
liability disclaimer, not a restriction.

Fields read:

  * species: `SCI_NM` where it names a species.  Three in four rows say only
    `Prunus` ("Flowering cherry spp."), and 439 leave it empty while the
    common name says which cherry; `COMMON_SPECIES` maps the two common names
    that do (Yoshino, Kwanzan).  Everything else is the genus, which is what
    the survey knew.  Cultivars stay quoted for enforce_tree_schema.
  * dbh: `DBH`, inches.  A multi-stem tree's is the survey's single figure.
  * crown_width_m: the mean of `CrownWid_1` and `CrownWid_2`, two crossing
    widths in feet (on 2,815 rows; mean 21 ft, which is a cherry).
  * recorded_height_m: `TreeHeight`, a field estimate in feet (on 3,536
    rows; median 20), in metres.  It is kept apart from the LIDAR lookup's
    `height_m` (docs/TREE_HEIGHT.md), which every source gets alike.  0 is
    unmeasured, and the two past `MAX_CHERRY_HEIGHT_FT` (160, 260; the next
    tallest is 62) are keying slips: no flowering cherry is that tall.
  * no plant_date: `INV_DATE` is the survey visit.

Dead trees and stumps (`CONDITION`), and the one row marked `REMOVED`, are
dropped.  The grain is `GlobalID`: populated and distinct on every row.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features
from shared.ingest import (
    enforce_tree_schema,
    normalize_species,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://services1.arcgis.com/fBc8EJBxQRMcHlei/arcgis/rest/services/"
    "T2021_CherryTree_Selection/FeatureServer/0"
)

OUT_FIELDS = "OBJECTID,GlobalID,SCI_NM,CMMN_NM,DBH,CrownWid_1,CrownWid_2,TreeHeight,CONDITION,REMOVED"

FEET_TO_METRES = 0.3048
# Taller than any flowering cherry; the layer's tallest real one is 62 ft.
MAX_CHERRY_HEIGHT_FT = 100

# The common names that say which cherry when `SCI_NM` does not.
COMMON_SPECIES = {
    "yoshino cherry": "Prunus × yedoensis",
    "cherry japanese flowering yoshino": "Prunus × yedoensis",
    "kwanzan cherry": "Prunus serrulata 'Kanzan'",
}

# `SCI_NM` spellings this layer uses for the same taxa.
SCIENTIFIC_FIXES = {
    "prunus yedoensis": "Prunus × yedoensis",
    "prunus x yedoensis": "Prunus × yedoensis",
    "prunus x incamp - okame": "Prunus × incam 'Okame'",
    "prunus x incam 'okame'": "Prunus × incam 'Okame'",
}

GONE = frozenset({"dead", "stump"})


def tree_id_for(global_id: str | None) -> str | None:
    """`nama-` plus the GlobalID, unbraced and lower-case; None when missing so
    `enforce_tree_schema` refuses the build rather than inventing an id."""
    if not global_id:
        return None
    value = str(global_id).strip().strip("{}").lower()
    return f"nama-{value}" if value else None


def _clean(value) -> str:
    return " ".join(str(value or "").split())


def species_for(scientific, common) -> str:
    """The most specific name the row supports; the genus when it names none.

    The layer is cherries only, so a row with neither name is still a Prunus.
    """
    sci = _clean(scientific).replace("\N{MULTIPLICATION SIGN}", "x")
    if sci.lower() in SCIENTIFIC_FIXES:
        return SCIENTIFIC_FIXES[sci.lower()]
    if sci and sci.lower() != "prunus":
        return sci
    return COMMON_SPECIES.get(_clean(common).lower(), "Prunus")


def crown_width_m(first, second) -> float | None:
    """The mean of the two crossing widths that are measured, in metres."""
    widths = [float(w) for w in (first, second) if w not in (None, "") and float(w) > 0]
    return round(sum(widths) / len(widths) * FEET_TO_METRES, 2) if widths else None


def height_m(feet) -> float | None:
    """The field-estimated height in metres; None when unmeasured or a slip."""
    if feet in (None, ""):
        return None
    value = float(feet)
    return round(value * FEET_TO_METRES, 2) if 0 < value <= MAX_CHERRY_HEIGHT_FT else None


def is_standing(feature: dict) -> bool:
    rec = feature.get("attributes") or {}
    if _clean(rec.get("REMOVED")):
        return False
    return _clean(rec.get("CONDITION")).lower() not in GONE


def transform(features: list[dict]) -> pa.Table:
    tree_ids: list[str | None] = []
    species: list[str | None] = []
    latitudes: list[float | None] = []
    longitudes: list[float | None] = []
    dbhs: list[float | None] = []
    crowns: list[float | None] = []
    heights: list[float | None] = []

    for feature in features:
        rec = feature.get("attributes") or {}
        tree_ids.append(tree_id_for(rec.get("GlobalID")))
        species.append(normalize_species(species_for(rec.get("SCI_NM"), rec.get("CMMN_NM"))))
        lat, lon = esri_point(feature.get("geometry"))
        latitudes.append(lat)
        longitudes.append(lon)
        raw_dbh = rec.get("DBH")
        dbhs.append(float(raw_dbh) if raw_dbh not in (None, "") and float(raw_dbh) > 0 else None)
        crowns.append(crown_width_m(rec.get("CrownWid_1"), rec.get("CrownWid_2")))
        heights.append(height_m(rec.get("TreeHeight")))

    n = len(tree_ids)
    return pa.table(
        {
            "tree_id": pa.array(tree_ids, type=pa.string()),
            "city": pa.array(["USWAS"] * n, type=pa.string()),
            "species": pa.array(species, type=pa.string()),
            "plant_date": pa.array([None] * n, type=pa.date32()),
            "latitude": pa.array(latitudes, type=pa.float64()),
            "longitude": pa.array(longitudes, type=pa.float64()),
            "diameter_at_breast_height": pa.array(dbhs, type=pa.float64()),
            "crown_width_m": pa.array(crowns, type=pa.float64()),
            "recorded_height_m": pa.array(heights, type=pa.float64()),
        }
    )


def tree_info() -> pa.Table:
    table = stream_to_table(
        iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True),
        transform,
        keep=is_standing,
        label="NPS National Mall cherry trees",
    )
    table = validate_coordinates(table, city="Washington DC", city_code="USWAS")
    table = enforce_tree_schema(table, city="NPS National Mall cherry trees", data_source="NPS_NAMA_CHERRY")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
