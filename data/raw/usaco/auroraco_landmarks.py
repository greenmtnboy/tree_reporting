#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Aurora, Colorado's designated historic landmarks and National Register listings.

Two registers, both read live from ArcGIS layers:

* **The City's Historic Landmarks**, `HistoricLandmarks/FeatureServer/0` on
  the City of Aurora's ArcGIS Online organisation (item
  5ba343affabf4091ab864e268777903e, owner `mnoble_AuroraCo`, shown in the
  City's "Historic Data Currently Supported by COA" map): one point per
  landmark designated by City Council, with its landmark number (`LM__`),
  name, address and Council designation year (`Des_CC`).  34 rows on
  2026-11-30, of which two are `PENDING` (landmark number 0, not yet
  designated) and are not published.  The key is the City's landmark
  number: `auroraco-lm-{LM__}`; a number repeated among active landmarks
  raises.  A `Des_CC` of 0 is unrecorded.  No licence is stated (the item's
  `licenseInfo` is empty); displayed with attribution only.
* **The National Register of Historic Places** (`shared.nrhp`), within
  `CITY_BOUNDS["USACO"]` and with `City = Aurora`.  Listed buildings, sites,
  structures and objects keyed `auroraco-nr-{NRIS_Refnum}`; districts are
  areas and are not published.  NPS data is a US federal work.

A property on both registers (Melvin School, the Gully Homestead, ...) keeps
both rows, as Portland, ME and Columbus do: the two designations are separate
facts.  `lm_type` says which register each row is from.  The City's
`HistoricResources` and `HistoricSurvey` layers are survey inventories, not
designations, and are not read.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_geometry_to_wkt, iter_features  # noqa: E402
from shared.nrhp import COLUMNS, national_register  # noqa: E402

LOCAL = FeatureLayer(
    "https://services3.arcgis.com/0Va1ID99NSrNyyPX/arcgis/rest/services/"
    "HistoricLandmarks/FeatureServer/0"
)
LOCAL_FIELDS = "FID,LM__,LM_Name,LM_Addr,Des_CC,Status"
PREFIX = "auroraco"
LOCAL_TYPE = "Aurora, Colorado historic landmark"


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def local_register() -> dict[str, list]:
    rows: dict[str, list] = {k: [] for k in COLUMNS}
    features = [
        feature
        for page in iter_features(
            LOCAL, out_fields=LOCAL_FIELDS, return_geometry=True, out_sr=4326,
            order_by="FID",
        )
        for feature in page
    ]
    if not features:
        raise RuntimeError(f"{LOCAL.base} returned no landmarks")
    seen: set[int] = set()
    pending = skipped = 0
    for feature in features:
        attrs = feature.get("attributes") or {}
        status = (clean(attrs.get("Status")) or "").upper()
        number = attrs.get("LM__")
        name = clean(attrs.get("LM_Name"))
        wkt = esri_geometry_to_wkt(feature.get("geometry"))
        if status != "ACTIVE" or not number:
            pending += 1
            continue
        if not name or wkt is None:
            skipped += 1
            continue
        number = int(number)
        if number in seen:
            raise RuntimeError(
                f"Aurora, CO landmarks: landmark number {number} is repeated; "
                "the key no longer names one landmark"
            )
        seen.add(number)
        year = attrs.get("Des_CC")
        rows["landmark_id"].append(f"{PREFIX}-lm-{number}")
        rows["name"].append(name)
        rows["geometry_raw"].append(wkt)
        rows["address"].append(clean(attrs.get("LM_Addr")))
        rows["lm_type"].append(LOCAL_TYPE)
        rows["register_number"].append(str(number))
        rows["year_designated"].append(int(year) if year and year > 1800 else None)
    print(
        f"Aurora, CO local landmarks: {len(features)} rows, {len(seen)} published, "
        f"{pending} pending or unnumbered, {skipped} without a name or shape",
        file=sys.stderr,
    )
    return rows


def build() -> pa.Table:
    local = local_register()
    national = national_register("USACO", "Aurora", PREFIX)
    data = {k: local[k] + national[k] for k in COLUMNS}
    n = len(data["landmark_id"])
    return pa.table(
        {
            "landmark_id": pa.array(data["landmark_id"], type=pa.string()),
            "name": pa.array(data["name"], type=pa.string()),
            "city": pa.array(["USACO"] * n, type=pa.string()),
            "geometry_raw": pa.array(data["geometry_raw"], type=pa.string()),
            "address": pa.array(data["address"], type=pa.string()),
            "lm_type": pa.array(data["lm_type"], type=pa.string()),
            "register_number": pa.array(data["register_number"], type=pa.string()),
            "year_designated": pa.array(data["year_designated"], type=pa.int64()),
        }
    )


if __name__ == "__main__":
    raise SystemExit(run(build))
