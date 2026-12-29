#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Milpitas, California's tree inventory, from the City's ArcGIS organisation.

Two layers of one inventory, both owned by `MilpitasGIS`, "Copyright © City
of Milpitas", with no licence stated: displayed with attribution only, not
licensed for reuse.

- **`Trees West Coast Arborist`** (18,198 rows, 2022-10): the current list,
  and what decides which trees exist, their species and their id.  Its trunks
  and heights are size classes only.
- **`Trees`** (17,904 rows, surveyed 2018, uploaded 2021): the same trees
  with a measured trunk (inches), height and crown (feet) and a stem count.

**The 2018 measurements are lent by position.**  The arborist's copy of the
points is shifted by a constant 0.97 m, so a tree takes the survey row within
`MATCH_METRES` of it, and only where the genus agrees: a replacement planting
does not inherit the old tree's trunk.  Without one the trunk is the
arborist's class midpoint (Denver's rule: `31+` is its bound plus half a
class) and height, crown and stems are null.

**The id is `AssetID`**, the arborist's own, distinct and non-null.
`Vacant site` and `Stump` rows are dropped.

**The survey's trunk is the sum of the stems**: its within-species curve is
1.29 / 1.75 / 2.29 / 3.08 at 2 / 3 / 4 / 5+ stems, so it is converted to the
combined diameter (docs/MULTI_STEM.md).  The 2022 layer's own `CountTrunk` is
the site number under a wrong name (it runs to the hundreds) and is not read.
"""

import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.diameters import combined_from_sum, stem_count  # noqa: E402
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.ingest import (  # noqa: E402
    UNKNOWN_SPECIES,
    enforce_tree_schema,
    is_not_a_tree,
    stream_to_table,
    validate_coordinates,
)

SERVICES = "https://services8.arcgis.com/OPmRdssd8jj0bT5H/arcgis/rest/services"
LAYER = FeatureLayer(f"{SERVICES}/Trees West Coast Arborist/FeatureServer/0", timeout=180)
SURVEY = FeatureLayer(f"{SERVICES}/Trees/FeatureServer/0", timeout=180)
OUT_FIELDS = "OBJECTID,AssetID,BotanicalName,DBH"
SURVEY_FIELDS = "OBJECTID,Species,TrunkDiam,HEIGHT,Crown,CountTrunk"

MATCH_METRES = 1.5
MIN_MATCHED_SHARE = 0.5
CELL_DEGREES = 0.0001  # over MATCH_METRES in both axes, so the 3x3 cells hold every match
FEET_TO_M = 0.3048
UNKNOWN_VALUES = frozenset({
    "unknown", "other tree", "unidentified spp.", "dead tree", "not city planted/maintained",
})
# West Coast Arborists' size classes, inches -> midpoint.
DBH_CLASSES = {
    "0-6": 3.0, "07-12": 9.5, "13-18": 15.5, "19-24": 21.5, "25-30": 27.5, "31+": 34.0,
    "---": None,
}
SPECIES_REWRITES = {
    "ulmus carpinifolia x parvifolia 'frontier'": "Ulmus 'Frontier'",
    "cupressocyparis x leylandii": "Cupressus x leylandii",
}

COUNTS: Counter = Counter()


def clean(value) -> str | None:
    if value is None:
        return None
    return " ".join(str(value).split()) or None


def genus(name) -> str | None:
    text = clean(name)
    return text.split()[0].lower() if text else None


def cell(lat: float, lon: float) -> tuple[int, int]:
    return math.floor(lat / CELL_DEGREES), math.floor(lon / CELL_DEGREES)


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    north = (a[0] - b[0]) * 111_320
    east = (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0]))
    return math.hypot(north, east)


class Survey:
    """The 2018 survey's measurements, by position."""

    def __init__(self, pages) -> None:
        self.cells: dict[tuple[int, int], list] = defaultdict(list)
        for page in pages:
            for feature in page:
                lat, lon = esri_point(feature.get("geometry"))
                if lat is not None and lon is not None:
                    self.cells[cell(lat, lon)].append(((lat, lon), feature.get("attributes") or {}))

    def at(self, lat: float, lon: float, species) -> dict:
        """The nearest survey row within MATCH_METRES, if its genus is *species*'s."""
        row, column = cell(lat, lon)
        near = [
            (metres((lat, lon), point), attrs)
            for i in (-1, 0, 1) for j in (-1, 0, 1)
            for point, attrs in self.cells.get((row + i, column + j), ())
        ]
        distance, attrs = min(near, key=lambda pair: pair[0], default=(math.inf, {}))
        if distance > MATCH_METRES or genus(attrs.get("Species")) != genus(species):
            COUNTS["no survey row"] += 1
            return {}
        COUNTS["measured in 2018"] += 1
        return attrs


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    if attrs.get("AssetID") is None:
        raise RuntimeError("Milpitas ingest: a row has no AssetID; the id column has changed")
    if is_not_a_tree(clean(attrs.get("BotanicalName"))):
        COUNTS["not a tree"] += 1
        return False
    return None not in esri_point(feature.get("geometry"))


def parse_species(raw) -> str:
    text = clean(raw)
    if text is None or text.lower() in UNKNOWN_VALUES:
        return UNKNOWN_SPECIES
    return SPECIES_REWRITES.get(text.lower(), text)


def positive(value, scale: float = 1.0) -> float | None:
    return float(value) * scale if value is not None and float(value) > 0 else None


def diameter(attrs: dict, survey: dict) -> float | None:
    measured = positive(survey.get("TrunkDiam"))
    if measured is not None:
        return round(combined_from_sum(measured, stem_count(survey.get("CountTrunk"))), 1)
    band = clean(attrs.get("DBH"))
    if band is not None and band not in DBH_CLASSES:
        raise RuntimeError(f"Milpitas ingest: DBH class {band!r} is new")
    return DBH_CLASSES.get(band)


def transform(features: list[dict], survey: Survey) -> pa.Table:
    attributes = [f.get("attributes") or {} for f in features]
    points = [esri_point(f.get("geometry")) for f in features]
    lent = [survey.at(lat, lon, a.get("BotanicalName")) for a, (lat, lon) in zip(attributes, points)]
    n = len(features)

    def floats(field: str) -> pa.Array:
        return pa.array([positive(s.get(field), FEET_TO_M) for s in lent], type=pa.float64())

    return pa.table({
        "tree_id": pa.array([f"milpitas-{a['AssetID']}" for a in attributes], type=pa.string()),
        "city": pa.array(["USMPT"] * n, type=pa.string()),
        "species": pa.array([parse_species(a.get("BotanicalName")) for a in attributes], type=pa.string()),
        "plant_date": pa.nulls(n, type=pa.date32()),
        "latitude": pa.array([lat for lat, _ in points], type=pa.float64()),
        "longitude": pa.array([lon for _, lon in points], type=pa.float64()),
        "diameter_at_breast_height": pa.array(
            [diameter(a, s) for a, s in zip(attributes, lent)], type=pa.float64()
        ),
        "stem_count": pa.array([stem_count(s.get("CountTrunk")) for s in lent], type=pa.int32()),
        "height_m": floats("HEIGHT"),
        "crown_width_m": floats("Crown"),
    })


def tree_info() -> pa.Table:
    survey = Survey(iter_features(SURVEY, out_fields=SURVEY_FIELDS, return_geometry=True))
    pages = iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True)
    table = stream_to_table(pages, lambda f: transform(f, survey), keep=keep, label="Milpitas OpenData")
    print(f"Milpitas ingest: {dict(COUNTS)}", file=sys.stderr)
    if COUNTS["measured in 2018"] < MIN_MATCHED_SHARE * table.num_rows:
        raise RuntimeError("Milpitas ingest: the 2018 survey no longer lines up with the current list")
    table = validate_coordinates(table, city="Milpitas", city_code="USMPT")
    return enforce_tree_schema(table, city="Milpitas", data_source="MILPITAS_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
