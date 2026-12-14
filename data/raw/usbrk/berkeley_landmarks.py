#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Berkeley, California's designated historic resources and National Register listings.

Two registers, both read live from ArcGIS layers:

* **The City's Historic Resources**, `Public/Portal_Planning/MapServer/2` on
  the City's own server gis.cityofberkeley.info: the Landmarks Preservation
  Commission's designations as assessor parcels, 490 rows on 2026-11-30.
  `LM_SOM_DIS` is the designation kind: `LM` City Landmark, `SOM` Structure
  of Merit, `LM_SOM` both, `Feature` a landmark public feature (Rose Walk,
  the Northbrae and Claremont street improvements); 29 recent designations
  carry none.  `Dist` / `CBDist` rows are historic-district members (areas,
  not published), and `NO` / `Remove` rows are not designations.  A row
  with `DEMO = true` (demolished) is dropped; `partial` stays.  A landmark
  spread over several parcels has one row per parcel (the Manasse Block
  Tannery has 39), so rows are grouped by `NAME` into one landmark whose
  shape is every parcel's polygon.  `DES_NUM`, the designation number, is 0
  or empty on a third of rows and repeats across different landmarks, so it
  is not the key: the key is the name, `berkeley-lm-{slug}`, with the
  street address appended for the placeholder name `no common name`.
  `register_number` is the designation number where every parcel of the
  landmark agrees on a non-zero one; `year_designated` is the earliest
  `DES_DATE`.  No licence is stated (no copyright text on the service);
  displayed with attribution only.
* **The National Register of Historic Places** (`shared.nrhp`), within
  `CITY_BOUNDS["USBRK"]` and with `City = Berkeley` -- the box also holds
  Albany, Emeryville, Kensington and north Oakland.  Listed buildings, sites,
  structures and objects keyed `berkeley-nr-{NRIS_Refnum}`; districts are
  areas and are not published.  NPS data is a US federal work.

A property on both registers keeps both rows, as Davenport and Portland, ME
do: the two designations are separate facts.  `lm_type` says which register
(and, for the City's, which designation) each row is from.
"""

import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_geometry_to_wkt, iter_features  # noqa: E402
from shared.nrhp import COLUMNS, national_register  # noqa: E402

LOCAL = FeatureLayer(
    "https://gis.cityofberkeley.info/arcgis3/rest/services/Public/Portal_Planning/MapServer/2"
)
LOCAL_FIELDS = "OBJECTID,NAME,LM_SOM_DIS,DEMO,DES_NUM,DES_DATE,SitusStree,SitusStr_1"
PREFIX = "berkeley"

LOCAL_TYPES = {
    "LM": "Berkeley City Landmark",
    "LM_SOM": "Berkeley City Landmark",
    "Feature": "Berkeley City Landmark",
    "SOM": "Berkeley Structure of Merit",
    None: "Berkeley designated historic resource",
}
NOT_PUBLISHED = frozenset({"Dist", "CBDist", "NO", "Remove"})
PLACEHOLDER_NAMES = frozenset({"no common name"})

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def designation_year(value) -> int | None:
    if value in (None, ""):
        return None
    return (_EPOCH + timedelta(milliseconds=float(value))).year


def address_of(attrs: dict) -> str | None:
    parts = [clean(attrs.get("SitusStree")), (clean(attrs.get("SitusStr_1")) or "").title() or None]
    text = " ".join(p for p in parts if p)
    return text or None


def local_register() -> dict[str, list]:
    features = [
        feature
        for page in iter_features(
            LOCAL, out_fields=LOCAL_FIELDS, return_geometry=True, out_sr=4326,
            order_by="OBJECTID",
        )
        for feature in page
    ]
    if not features:
        raise RuntimeError(f"{LOCAL.base} returned no historic resources")
    groups: dict[str, list[dict]] = {}
    skipped: Counter = Counter()
    for feature in features:
        attrs = feature.get("attributes") or {}
        kind = clean(attrs.get("LM_SOM_DIS"))
        if kind in NOT_PUBLISHED:
            skipped[f"LM_SOM_DIS {kind}"] += 1
            continue
        if kind not in LOCAL_TYPES:
            raise RuntimeError(
                f"Berkeley landmarks: unseen LM_SOM_DIS {attrs.get('LM_SOM_DIS')!r}; "
                "decide whether it is a designation"
            )
        if (clean(attrs.get("DEMO")) or "").lower() == "true":
            skipped["demolished"] += 1
            continue
        name = clean(attrs.get("NAME"))
        if not name or not (feature.get("geometry") or {}).get("rings"):
            skipped["no name or shape"] += 1
            continue
        key = slug(name)
        if name.lower() in PLACEHOLDER_NAMES:
            key = f"{key}-{slug(address_of(attrs) or str(attrs.get('OBJECTID')))}"
        groups.setdefault(key, []).append(feature)

    rows: dict[str, list] = {k: [] for k in COLUMNS}
    for key, members in groups.items():
        attrs = [m["attributes"] for m in members]
        name = clean(attrs[0].get("NAME"))
        if name.lower() in PLACEHOLDER_NAMES:
            name = address_of(attrs[0]) or name
        rings = [ring for m in members for ring in m["geometry"]["rings"]]
        wkt = esri_geometry_to_wkt({"rings": rings})
        if wkt is None:
            skipped["no usable shape"] += 1
            continue
        kinds = {clean(a.get("LM_SOM_DIS")) for a in attrs}
        kind = next((k for k in ("LM", "LM_SOM", "Feature", "SOM") if k in kinds), None)
        numbers = {int(a["DES_NUM"]) for a in attrs if a.get("DES_NUM")}
        years = [y for y in (designation_year(a.get("DES_DATE")) for a in attrs) if y]
        rows["landmark_id"].append(f"{PREFIX}-lm-{key}")
        rows["name"].append(name)
        rows["geometry_raw"].append(wkt)
        rows["address"].append(next((address_of(a) for a in attrs if address_of(a)), None))
        rows["lm_type"].append(LOCAL_TYPES[kind])
        rows["register_number"].append(str(numbers.pop()) if len(numbers) == 1 else None)
        rows["year_designated"].append(min(years) if years else None)
    print(
        f"Berkeley historic resources: {len(features)} parcel rows, "
        f"{len(rows['landmark_id'])} landmarks published; skipped {dict(skipped)}",
        file=sys.stderr,
    )
    return rows


def build() -> pa.Table:
    local = local_register()
    national = national_register("USBRK", "Berkeley", PREFIX)
    data = {k: local[k] + national[k] for k in COLUMNS}
    if len(set(data["landmark_id"])) != len(data["landmark_id"]):
        raise RuntimeError("Berkeley landmarks: repeated landmark_id")
    n = len(data["landmark_id"])
    return pa.table(
        {
            "landmark_id": pa.array(data["landmark_id"], type=pa.string()),
            "name": pa.array(data["name"], type=pa.string()),
            "city": pa.array(["USBRK"] * n, type=pa.string()),
            "geometry_raw": pa.array(data["geometry_raw"], type=pa.string()),
            "address": pa.array(data["address"], type=pa.string()),
            "lm_type": pa.array(data["lm_type"], type=pa.string()),
            "register_number": pa.array(data["register_number"], type=pa.string()),
            "year_designated": pa.array(data["year_designated"], type=pa.int64()),
        }
    )


if __name__ == "__main__":
    raise SystemExit(run(build))
