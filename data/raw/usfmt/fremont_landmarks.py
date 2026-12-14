#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Fremont, California's Fremont Register resources and National Register listings.

Two registers, both read live from ArcGIS layers:

* **The Fremont Register of historic resources**,
  `Planning/Zoning_and_General_Plan/MapServer/24` ("Fremont Register -
  Historic Resources") on the City's own server egis.fremont.gov: the
  resources listed in the General Plan's Appendix D (the Fremont Register
  Resource list, successor of the Primary Historic Resource maps), one
  polygon each, with name, type (`FRR_BSO_Type`: Bldg, Site, Landscape,
  Natural Feature) and listed address.  152 rows on 2026-11-30.  The 20
  `Natural Feature` rows (creeks, sloughs, oyster beds, Mission Pass, some
  hundreds of hectares) are landforms rather than landmarks and are not
  published.  `FRR_ID` is empty on every row; the key is `GIS_JnID`, the
  layer's join id to the register list (distinct and non-null on all 152;
  a repeat raises): `fremont-frr-{GIS_JnID}`.  The register records no
  designation date and no register number.  No licence is stated (the
  service's `copyrightText` is "City of Fremont GIS Division" and the layer
  has no ArcGIS Online item); displayed with attribution only.
* **The National Register of Historic Places** (`shared.nrhp`), within
  `CITY_BOUNDS["USFMT"]` and with `City = Fremont`: listed buildings,
  sites, structures and objects keyed `fremont-nr-{NRIS_Refnum}`; districts
  are areas and are not published.  NPS data is a US federal work.

A property on both registers keeps both rows, as Portland, ME and Columbus
do: the two designations are separate facts.  `lm_type` says which register
each row is from.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_geometry_to_wkt, iter_features  # noqa: E402
from shared.nrhp import COLUMNS, national_register  # noqa: E402

LOCAL = FeatureLayer(
    "https://egis.fremont.gov/arcgis/rest/services/Planning/"
    "Zoning_and_General_Plan/MapServer/24"
)
LOCAL_FIELDS = "OBJECTID,GIS_JnID,FRR_Name,FRR_BSO_Type,FRR_location_listed"
PREFIX = "fremont"
LOCAL_TYPE = "Fremont Register historic resource"
NOT_A_LANDMARK = frozenset({"natural feature"})


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def address_of(value) -> str | None:
    """The listed address, without the register's trailing separators."""
    text = clean(value)
    if text is None:
        return None
    text = text.strip(" ;,")
    return text or None


def local_register() -> dict[str, list]:
    rows: dict[str, list] = {k: [] for k in COLUMNS}
    features = [
        feature
        for page in iter_features(
            LOCAL, out_fields=LOCAL_FIELDS, return_geometry=True, out_sr=4326,
            order_by="OBJECTID",
        )
        for feature in page
    ]
    if not features:
        raise RuntimeError(f"{LOCAL.base} returned no resources")
    seen: set[str] = set()
    landforms = skipped = 0
    for feature in features:
        attrs = feature.get("attributes") or {}
        join_id = attrs.get("GIS_JnID")
        name = clean(attrs.get("FRR_Name"))
        kind = (clean(attrs.get("FRR_BSO_Type")) or "").lower()
        wkt = esri_geometry_to_wkt(feature.get("geometry"))
        if kind in NOT_A_LANDMARK:
            landforms += 1
            continue
        if join_id is None or not name or wkt is None:
            skipped += 1
            continue
        key = str(int(join_id))
        if key in seen:
            raise RuntimeError(
                f"Fremont landmarks: GIS_JnID {key} is repeated; the key no "
                "longer names one resource"
            )
        seen.add(key)
        rows["landmark_id"].append(f"{PREFIX}-frr-{key}")
        rows["name"].append(name)
        rows["geometry_raw"].append(wkt)
        rows["address"].append(address_of(attrs.get("FRR_location_listed")))
        rows["lm_type"].append(LOCAL_TYPE)
        rows["register_number"].append(None)
        rows["year_designated"].append(None)
    print(
        f"Fremont Register: {len(features)} rows, {len(seen)} published, "
        f"{landforms} natural features left out, {skipped} without an id, "
        "name or shape",
        file=sys.stderr,
    )
    return rows


def build() -> pa.Table:
    local = local_register()
    national = national_register("USFMT", "Fremont", PREFIX)
    data = {k: local[k] + national[k] for k in COLUMNS}
    n = len(data["landmark_id"])
    return pa.table(
        {
            "landmark_id": pa.array(data["landmark_id"], type=pa.string()),
            "name": pa.array(data["name"], type=pa.string()),
            "city": pa.array(["USFMT"] * n, type=pa.string()),
            "geometry_raw": pa.array(data["geometry_raw"], type=pa.string()),
            "address": pa.array(data["address"], type=pa.string()),
            "lm_type": pa.array(data["lm_type"], type=pa.string()),
            "register_number": pa.array(data["register_number"], type=pa.string()),
            "year_designated": pa.array(data["year_designated"], type=pa.int64()),
        }
    )


if __name__ == "__main__":
    raise SystemExit(run(build))
