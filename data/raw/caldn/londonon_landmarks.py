#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""London, Ontario's Register of Cultural Heritage Resources, the named part.

Source: "Heritage Parcels", layer 7 of the City of London's
`OpenData/OpenData_Community` MapServer (opendata.london.ca), published
under the City of London Open Data Terms of Use: one parcel polygon per
property on the City's heritage register, `Status` Designated Heritage
Property (4,073 on 2026-12-09, designated under Part IV or Part V of the
Ontario Heritage Act, `DesignationPart`) or Listed Heritage Property (2,180,
on the register but not designated).

**Only parcels the register names publish** (`BuildingName`, 797 of 6,253:
380 designated, 417 listed): "Eldon House", "St. Luke's Church", "Copeland
Property".  The other 5,456 are known only by an address; a map pin per
heritage house would bury the named places, so they are left out, as
Eindhoven leaves out its address-only monuments.  A name that only says what
kind of building it is (`House`, `Duplex`, `Office`) is dropped likewise.
The City's other heritage layer, "Historic Sites" (111 points), is a
directory of museums and plaques rather than a register and is not read.

Mapped: `landmark_id` = `londonon-hp-{OBJECTID}` (the layer has no GlobalID
or register number); `name` = `BuildingName`, with the address appended
where several parcels share a name; `address`; `year_built` = the first
four-digit year in `YearBuilt`; `property_type` = the status, with the
Ontario Heritage Act part for a designation ("Designated, Part IV").
"""

import re
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_geometry_to_wkt, iter_features

LAYER = FeatureLayer(
    "https://maps.london.ca/server/rest/services/OpenData/"
    "OpenData_Community/MapServer/7",
    timeout=180,
)
OUT_FIELDS = "OBJECTID,Status,Address,YearBuilt,BuildingName,DesignationPart"
WHERE = "BuildingName IS NOT NULL AND BuildingName <> ' ' AND BuildingName <> ''"

GENERIC_NAMES = frozenset(
    {"house", "duplex", "triplex", "office", "medical building", "residence",
     "apartment", "apartments", "store", "garage", "commercial", "building",
     "barn", "cottage", "home", "dwelling", "church"}
)
YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")


def clean(value) -> str | None:
    text = " ".join(str(value or "").split())
    return text or None


def property_type_of(rec: dict) -> str | None:
    status = clean(rec.get("Status")) or ""
    if status.startswith("Listed"):
        return "Listed (non-designated)"
    if status.startswith("Designated"):
        part = (clean(rec.get("DesignationPart")) or "").replace(" ", "")
        return f"Designated, Part {part}" if part in {"IV", "V", "IV,V"} else "Designated"
    return None


def year_of(value) -> int | None:
    match = YEAR.search(clean(value) or "")
    return int(match.group(1)) if match else None


def transform(features: list[dict]) -> pa.Table:
    rows = []
    for feature in features:
        rec = feature.get("attributes") or {}
        name = clean(rec.get("BuildingName"))
        wkt = esri_geometry_to_wkt(feature.get("geometry"))
        oid = rec.get("OBJECTID")
        if name is None or name.lower() in GENERIC_NAMES or wkt is None or oid is None:
            continue
        rows.append(
            {
                "landmark_id": f"londonon-hp-{int(oid)}",
                "name": name,
                "geometry_raw": wkt,
                "address": clean(rec.get("Address")),
                "year_built": year_of(rec.get("YearBuilt")),
                "property_type": property_type_of(rec),
            }
        )
    repeats = Counter(r["name"] for r in rows)
    for r in rows:
        if repeats[r["name"]] > 1 and r["address"]:
            r["name"] = f"{r['name']}, {r['address']}"

    def col(name: str, kind: pa.DataType) -> pa.Array:
        return pa.array([r[name] for r in rows], type=kind)

    return pa.table(
        {
            "landmark_id": col("landmark_id", pa.string()),
            "city": pa.array(["CALDN"] * len(rows), type=pa.string()),
            "name": col("name", pa.string()),
            "geometry_raw": col("geometry_raw", pa.string()),
            "address": col("address", pa.string()),
            "year_built": col("year_built", pa.int64()),
            "property_type": col("property_type", pa.string()),
        }
    )


def landmarks() -> pa.Table:
    features: list[dict] = []
    for page in iter_features(
        LAYER, out_fields=OUT_FIELDS, where=WHERE, return_geometry=True, out_sr=4326
    ):
        features.extend(page)
    table = transform(features)
    print(
        f"London, ON landmarks: {table.num_rows:,} of {len(features):,} named register parcels",
        file=sys.stderr,
    )
    if table.num_rows == 0:
        raise RuntimeError("London, ON heritage register produced no landmarks")
    return table


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
