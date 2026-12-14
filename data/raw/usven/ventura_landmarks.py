#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Ventura, CA's historic landmarks and National Register listings.

Two registers, both read live from ArcGIS layers:

* **The City of Ventura Historic Landmarks and Points of Interest**, the
  `Historic Resources` layer (`WMAS/searchpublicWMAS/MapServer/14` on the
  City's own server map.cityofventura.net, the layer behind the City's
  "City of Ventura Historic Landmarks and POI" search page).  124 polygons on
  2026-11-30: 107 landmarks (`LMarkCode` `LMA`), 12 points of interest
  (`PIA`) and 5 historic districts (`HDA`).  Districts are areas and are not
  published.  Keyed by the City's designation number, `CityNumber`
  (`ventura-lm-{CityNumber}`; non-null and unique over the landmarks and
  points of interest, a repeat raises), which is `register_number`.  `Notes`
  holds the street address.  The layer records no designation date, so
  `year_designated` is null.  The service reprojects the City's local
  "CityShift" grid on the fly; `outSR=4326` lands the Olivas Adobe on its
  parcel.  Licence: none stated; displayed with attribution only, not
  licensed for reuse (the service description names no licence).
* **The National Register of Historic Places** (`shared.nrhp`), within
  `CITY_BOUNDS["USVEN"]` and with `City` = `Ventura` or `San Buenaventura`
  (the register files listings under both) -- the box also holds Oxnard and
  Saticoy listings.  Keyed `ventura-nr-{NRIS_Refnum}`; districts are areas and
  are not published.  NPS data is a US federal work.

A property on both registers keeps both rows, as Oxnard and Columbus do: the
two designations are separate facts.  `lm_type` says which register each row
is from.  Ventura County's Cultural Heritage Board register is not read: it
designates in the unincorporated county (Saticoy, Foster Park) and holds
only a handful of rows inside the city, all also City landmarks or National
Register listings.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_geometry_to_wkt, iter_features  # noqa: E402
from shared.nrhp import COLUMNS, national_register  # noqa: E402

LOCAL = FeatureLayer(
    "https://map.cityofventura.net/arcgis/rest/services/WMAS/searchpublicWMAS/MapServer/14",
    timeout=60,
)
LOCAL_FIELDS = "OBJECTID,LMarkCode,Name,Notes,CityNumber"
PREFIX = "ventura"
# `LMarkCode` -> lm_type.  `HDA` (historic district) is an area and is
# skipped; any other unseen code raises.
LMARK_TYPES = {
    "LMA": "City of Ventura historic landmark",
    "PIA": "City of Ventura point of interest",
}
AREA_CODES = frozenset({"HDA"})
# The National Register's `City` for listings in Ventura.
NRHP_CITY_NAMES = ("Ventura", "San Buenaventura")


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def title(name: str) -> str:
    """The City's names are upper case: `OLIVAS ADOBE` -> `Olivas Adobe`."""
    return name.title() if name.isupper() else name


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
        raise RuntimeError(f"{LOCAL.base} returned no landmarks")
    seen: set[str] = set()
    areas = skipped = 0
    for feature in features:
        attrs = feature.get("attributes") or {}
        code = clean(attrs.get("LMarkCode"))
        if code in AREA_CODES:
            areas += 1
            continue
        if code not in LMARK_TYPES:
            raise RuntimeError(f"Ventura landmarks: unseen LMarkCode {code!r}")
        number = attrs.get("CityNumber")
        if not number:
            raise RuntimeError(
                f"Ventura landmark OBJECTID {attrs.get('OBJECTID')} has no CityNumber"
            )
        ref = str(int(number))
        if ref in seen:
            raise RuntimeError(f"Ventura landmark CityNumber {ref} is repeated")
        seen.add(ref)
        name = clean(attrs.get("Name"))
        wkt = esri_geometry_to_wkt(feature.get("geometry"))
        if not name or wkt is None:
            skipped += 1
            continue
        address = clean(attrs.get("Notes"))
        rows["landmark_id"].append(f"{PREFIX}-lm-{ref}")
        rows["name"].append(title(name))
        rows["geometry_raw"].append(wkt)
        rows["address"].append(title(address) if address else None)
        rows["lm_type"].append(LMARK_TYPES[code])
        rows["register_number"].append(ref)
        rows["year_designated"].append(None)
    print(
        f"Ventura local landmarks: {len(features)} rows, {len(seen) - skipped} published, "
        f"{areas} districts skipped, {skipped} without a name or shape",
        file=sys.stderr,
    )
    return rows


def national() -> dict[str, list]:
    data: dict[str, list] = {k: [] for k in COLUMNS}
    seen: set[str] = set()
    for city_name in NRHP_CITY_NAMES:
        part = national_register("USVEN", city_name, PREFIX, required=False)
        for i, landmark_id in enumerate(part["landmark_id"]):
            if landmark_id in seen:
                continue
            seen.add(landmark_id)
            for k in COLUMNS:
                data[k].append(part[k][i])
    if not data["landmark_id"]:
        raise RuntimeError("no National Register listings found in Ventura")
    return data


def build() -> pa.Table:
    local = local_register()
    nr = national()
    data = {k: local[k] + nr[k] for k in COLUMNS}
    n = len(data["landmark_id"])
    return pa.table(
        {
            "landmark_id": pa.array(data["landmark_id"], type=pa.string()),
            "name": pa.array(data["name"], type=pa.string()),
            "city": pa.array(["USVEN"] * n, type=pa.string()),
            "geometry_raw": pa.array(data["geometry_raw"], type=pa.string()),
            "address": pa.array(data["address"], type=pa.string()),
            "lm_type": pa.array(data["lm_type"], type=pa.string()),
            "register_number": pa.array(data["register_number"], type=pa.string()),
            "year_designated": pa.array(data["year_designated"], type=pa.int64()),
        }
    )


if __name__ == "__main__":
    raise SystemExit(run(build))
