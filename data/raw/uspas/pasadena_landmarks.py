#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Pasadena's designated Historic Monuments and Landmarks, and National
Register listings.

Two registers, both read live from ArcGIS layers:

* **The City's designated historic properties**,
  `Pasadena_Historic_Properties/FeatureServer/0` on the City's ArcGIS Online
  organisation (item f3ba67df5d504f20a2279ad62aeee446, owner
  `CityOfPasadenaCAGIS`, "GIS layer of historic properties throughout the
  City of Pasadena"; 5,295 parcel polygons, last edited 2026-02-02).  Each
  parcel carries one column per designation.  Two are the City's own
  individual designations under its historic preservation ordinance and are
  published here: `designated_monument` (a Historic Monument) and
  `cultural_heritage_landmark` (a Landmark).  District membership, historic
  signs and the Greene & Greene list are not individual designations and are
  not read, and the National Register columns are left to the NPS register
  below.  A value of `N`/`Y` is a flag, not a name.
  A landmark spanning several parcels (Castle Green is 54 condominium
  parcels, Los Arcos Court 9) is published once, keyed and drawn by its
  lowest APN: `pasadena-lm-5713-028-001`.  Generic names (`HOUSE`,
  `COMMERCIAL BUILDING`, `COURT`) are one landmark per parcel and are
  published with the parcel's street address.  No designation year is
  published.  No licence is stated (the item's `licenseInfo` is empty;
  the City's other historic layers say only "Any resale of this information
  is prohibited. Copyright 2014, City of Pasadena."); displayed with
  attribution only.
* **The National Register of Historic Places** (`shared.nrhp`), within
  `CITY_BOUNDS["USPAS"]` and with `City = Pasadena` -- the box also holds
  South Pasadena, San Marino, Altadena and part of Los Angeles, whose
  listings name those places.  Districts are areas and are not published.
  NPS data is a US federal work.

A property on both registers keeps both rows, as Portland, ME does: the two
designations are separate facts.  `lm_type` says which register each row is
from.
"""

import re
import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_geometry_to_wkt, iter_features  # noqa: E402
from shared.nrhp import COLUMNS, national_register  # noqa: E402

LOCAL = FeatureLayer(
    "https://services2.arcgis.com/zNjnZafDYCAJAbN0/arcgis/rest/services/"
    "Pasadena_Historic_Properties/FeatureServer/0"
)
LOCAL_FIELDS = "objectid,apn,address,designated_monument,cultural_heritage_landmark"
LOCAL_WHERE = "designated_monument IS NOT NULL OR cultural_heritage_landmark IS NOT NULL"
PREFIX = "pasadena"
MONUMENT_TYPE = "Pasadena designated Historic Monument"
LANDMARK_TYPE = "Pasadena designated Landmark"

FLAGS = frozenset({"N", "Y"})
# Descriptions, not names: each is its own landmark on its own parcel.
GENERIC = frozenset({
    "HOUSE", "COMMERCIAL BUILDING", "COURT", "BUNGALOW COURT", "HOUSE/GARDEN",
    "RESIDENCE", "BUILDING", "APARTMENTS", "CHURCH",
})


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def titled(text: str) -> str:
    """Upper-case register text in title case; mixed case left alone."""
    if text != text.upper():
        return text
    return re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", lambda m: m.group(0).capitalize(), text.lower())


def local_register() -> dict[str, list]:
    features = [
        feature
        for page in iter_features(
            LOCAL, out_fields=LOCAL_FIELDS, where=LOCAL_WHERE, return_geometry=True,
            out_sr=4326, order_by="objectid",
        )
        for feature in page
    ]
    if not features:
        raise RuntimeError(f"{LOCAL.base} returned no designated properties")
    # (name key) -> (apn, row); a generic name is keyed by its parcel.
    chosen: dict[tuple, tuple[str, dict]] = {}
    flags_only = skipped = merged = 0
    for feature in features:
        attrs = feature.get("attributes") or {}
        apn = clean(attrs.get("apn"))
        address = clean(attrs.get("address"))
        wkt = esri_geometry_to_wkt(feature.get("geometry"))
        monument = clean(attrs.get("designated_monument"))
        landmark = clean(attrs.get("cultural_heritage_landmark"))
        monument = None if monument in FLAGS else monument
        landmark = None if landmark in FLAGS else landmark
        name = monument or landmark
        lm_type = MONUMENT_TYPE if monument else LANDMARK_TYPE
        if not apn or wkt is None:
            skipped += 1
            continue
        if name is None:
            # Designated, but the register gives a flag rather than a name.
            flags_only += 1
            name = "Historic landmark"
            generic = True
        else:
            generic = name.upper() in GENERIC
        display = titled(name)
        if generic and address:
            display = f"{display}, {titled(address)}"
        key = ("parcel", apn) if generic else ("name", name.upper())
        row = {"name": display, "wkt": wkt, "address": titled(address) if address else None,
               "lm_type": lm_type}
        if key in chosen:
            merged += 1
            if apn > chosen[key][0]:
                continue
        chosen[key] = (apn, row)
    rows: dict[str, list] = {k: [] for k in COLUMNS}
    seen: set[str] = set()
    for apn, row in sorted(chosen.values(), key=lambda item: item[0]):
        landmark_id = f"{PREFIX}-lm-{apn}"
        if landmark_id in seen:
            raise RuntimeError(f"Pasadena landmarks: parcel {apn} holds two differently named landmarks")
        seen.add(landmark_id)
        rows["landmark_id"].append(landmark_id)
        rows["name"].append(row["name"])
        rows["geometry_raw"].append(row["wkt"])
        rows["address"].append(row["address"])
        rows["lm_type"].append(row["lm_type"])
        rows["register_number"].append(None)
        rows["year_designated"].append(None)
    print(
        f"Pasadena local landmarks: {len(features)} designated parcels, "
        f"{len(seen)} published, {merged} further parcels of a multi-parcel landmark, "
        f"{flags_only} named only by a flag, {skipped} without a parcel number or shape",
        file=sys.stderr,
    )
    return rows


def build() -> pa.Table:
    local = local_register()
    national = national_register("USPAS", "Pasadena", PREFIX)
    data = {k: local[k] + national[k] for k in COLUMNS}
    n = len(data["landmark_id"])
    return pa.table(
        {
            "landmark_id": pa.array(data["landmark_id"], type=pa.string()),
            "name": pa.array(data["name"], type=pa.string()),
            "city": pa.array(["USPAS"] * n, type=pa.string()),
            "geometry_raw": pa.array(data["geometry_raw"], type=pa.string()),
            "address": pa.array(data["address"], type=pa.string()),
            "lm_type": pa.array(data["lm_type"], type=pa.string()),
            "register_number": pa.array(data["register_number"], type=pa.string()),
            "year_designated": pa.array(data["year_designated"], type=pa.int64()),
        }
    )


if __name__ == "__main__":
    raise SystemExit(run(build))
