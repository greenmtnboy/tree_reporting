#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Cupertino, California's tree inventory, from the City's own ArcGIS server.

Source: `Public/Trees/MapServer/29` on gis.cupertino.org, 24,626 rows on
2026-12-28 and edited in place (newest edit 2026-12-23).

LICENCE: none stated on the service.  Displayed with attribution only, not
licensed for reuse.

**The id is `GlobalID`**, distinct and non-null; `AssetID` repeats once.

**Which rows are trees: `Status` `Active` or `New Tree`.**  `Vacant`,
`Proposed`, `Stump` and `Removed` are not.  `Ground` (663 rows) has no
published definition and is read as a tree ground out, since it sits beside
`Stump` in the domain.  `AP - Field Verify` (450) is the City's own marker
for a row nobody has confirmed, 425 of them without a diameter.  Both are
dropped.

`DiameterBreastHieght` (sic) is inches, `Height` and `CanopyDiameter` feet;
0 is not measured, and the schema nulls the handful of slips (a 44,120 in
trunk, a 2,515 ft tree).  `PlantDate` is a real planting date, on about
2,300 of the trees, 2004 on.
"""

import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import (  # noqa: E402
    FeatureLayer,
    esri_ms_to_date,
    esri_point,
    iter_features,
)
from shared.ingest import (  # noqa: E402
    UNKNOWN_SPECIES,
    enforce_tree_schema,
    is_not_a_tree,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://gis.cupertino.org/cupgis/rest/services/Public/Trees/MapServer/29", timeout=180
)
OUT_FIELDS = "OBJECTID,GlobalID,Status,Species,DiameterBreastHieght,Height,CanopyDiameter,PlantDate"
TREE_STATUS = frozenset({"Active", "New Tree"})
KNOWN_STATUS = TREE_STATUS | {"Proposed", "Vacant", "Ground", "Stump", "Removed", "AP - Field Verify"}
UNKNOWN_VALUES = frozenset({"unknown", "unidentifiable tree"})
FEET_TO_M = 0.3048

# This inventory's own spellings (keys lower-cased, spaces collapsed).
SPECIES_REWRITES = {
    "lagerstroemia 'nanchez'": "Lagerstroemia 'Natchez'",
    "prunus akebono": "Prunus x yedoensis 'Akebono'",
    "quercus cambii": "Quercus canbyi",
    "magnolia solingiana": "Magnolia x soulangeana",
}

DROPPED: Counter = Counter()


def clean(value) -> str | None:
    if value is None:
        return None
    return " ".join(str(value).split()) or None


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    status = clean(attrs.get("Status"))
    if status not in KNOWN_STATUS:
        raise RuntimeError(f"Cupertino ingest: Status {status!r} is new; decide whether it is a tree")
    if status not in TREE_STATUS:
        DROPPED[status] += 1
        return False
    if is_not_a_tree(clean(attrs.get("Species"))):
        DROPPED["species is not a tree"] += 1
        return False
    if not clean(attrs.get("GlobalID")):
        raise RuntimeError("Cupertino ingest: a row has no GlobalID; the id column has changed")
    if None in esri_point(feature.get("geometry")):
        DROPPED["no geometry"] += 1
        return False
    return True


def parse_species(raw) -> str:
    """`PINUS SPECIES` -> `Pinus`; `QUERCUS CANBYI ` -> `Quercus canbyi`; None -> `Unknown`."""
    text = clean(raw)
    if text is None or text.lower() in UNKNOWN_VALUES:
        return UNKNOWN_SPECIES
    if text.lower() in SPECIES_REWRITES:
        return SPECIES_REWRITES[text.lower()]
    text = text.replace("‘", "'").replace("’", "'")
    if text.lower().endswith(" species"):
        text = text[: -len(" species")]
    name, quote, cultivar = text.partition("'")
    return name.capitalize() + (quote + cultivar.title().replace("'S", "'s") if quote else "")


def positive(value, scale: float = 1.0) -> float | None:
    return float(value) * scale if value is not None and float(value) > 0 else None


def transform(features: list[dict]) -> pa.Table:
    attributes = [f.get("attributes") or {} for f in features]
    points = [esri_point(f.get("geometry")) for f in features]
    n = len(features)

    def floats(field: str, scale: float = 1.0) -> pa.Array:
        return pa.array([positive(a.get(field), scale) for a in attributes], type=pa.float64())

    return pa.table({
        "tree_id": pa.array(
            [f"cupertino-{a['GlobalID'].strip('{}').lower()}" for a in attributes], type=pa.string()
        ),
        "city": pa.array(["USCUP"] * n, type=pa.string()),
        "species": pa.array([parse_species(a.get("Species")) for a in attributes], type=pa.string()),
        "plant_date": pa.array([esri_ms_to_date(a.get("PlantDate")) for a in attributes], type=pa.date32()),
        "latitude": pa.array([lat for lat, _ in points], type=pa.float64()),
        "longitude": pa.array([lon for _, lon in points], type=pa.float64()),
        "diameter_at_breast_height": floats("DiameterBreastHieght"),
        "height_m": floats("Height", FEET_TO_M),
        "crown_width_m": floats("CanopyDiameter", FEET_TO_M),
    })


def tree_info() -> pa.Table:
    pages = iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True, order_by="OBJECTID")
    table = stream_to_table(pages, transform, keep=keep, label="Cupertino OpenData")
    print(f"Cupertino ingest: dropped {dict(DROPPED)}", file=sys.stderr)
    table = validate_coordinates(table, city="Cupertino", city_code="USCUP")
    return enforce_tree_schema(table, city="Cupertino", data_source="CUPERTINO_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
