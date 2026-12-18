#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Oak Park, IL's historic landmarks and National Register listings.

Two registers, both read live from ArcGIS layers:

* **The Village of Oak Park's local historic landmarks**, designated by the
  Village Board on the Historic Preservation Commission's recommendation,
  read from the Village's "Historic Building Dataset" (ArcGIS item
  5a02234ddbed497a809810430a61853a, owner `apump_OakParkIL`, the hosted
  view `OPHR_FGDB_V3_PUBLIC/FeatureServer/0`, "a point feature class
  representing the locations of designated historical homes within the
  Village of Oak Park"; the layer behind the Village's "Historic Resources
  of Oak Park - Landmark" map).  It is the Village's historic resources
  survey: 4,958 buildings on 2026-12-18, nearly all of them contributing or
  non-contributing buildings in the three historic districts.  A building is
  a local landmark where `local_landmark` is `Yes` (65 on 2026-12-18); the
  rest are not published (district membership is an area's, not a
  building's).  The layer has no designation number and no GlobalID, so the
  key is the street address (`ADDRESSFULL`, unique over the landmarks; a
  repeat raises): `oakpark-lm-{address slug}`, and `register_number` is
  null.  The name is `building_historical_name`, else
  `building_current_name`, else the address (two landmarks have neither
  name).  `year_designated` is read from `local_listed_date`, a free-text
  note (`Oak Park Historic Landmark, 2011`, `Historic Landmark, designated
  December 8, 2014`, `1972 FLW Historic District, 2016 Historic Landmark`,
  `21-Jun-04`): the year beside the word Landmark or Designated, else
  null (a note naming only a district's year says nothing of the
  landmark's); a year outside 1968 (the Village's preservation ordinance
  is later) .. this year raises.  Licence: none stated; displayed with
  attribution only, not licensed for reuse (the item's `licenseInfo` and
  `accessInformation` are empty).
* **The National Register of Historic Places** (`shared.nrhp`), within
  `CITY_BOUNDS["USOKP"]` and with `City` = `Oak Park`: 10 buildings on
  2026-12-18 (Unity Temple, the Frank Lloyd Wright Home and Studio, the
  Heurtley, Thomas and both Gale houses, the Masonic Temple Building, the
  Conservatory, Village Hall, the Marshall Field store).  The box also holds
  Chicago's Austin, River Forest and Berwyn listings, which the `City`
  filter leaves out.  Keyed `oakpark-nr-{NRIS_Refnum}`; districts are areas
  and are not published.  NPS data is a US federal work.

A property on both registers keeps both rows, as Ventura and Columbus do:
the two designations are separate facts.  `lm_type` says which register
each row is from.
"""

import re
import sys
from datetime import date
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_geometry_to_wkt, iter_features  # noqa: E402
from shared.nrhp import COLUMNS, national_register  # noqa: E402

LOCAL = FeatureLayer(
    "https://services5.arcgis.com/aymthbPDQOcCnuwg/arcgis/rest/services/"
    "OPHR_FGDB_V3_PUBLIC/FeatureServer/0",
    timeout=120,
)
LOCAL_FIELDS = (
    "OBJECTID,ADDRESSFULL,building_historical_name,building_current_name,"
    "local_landmark,local_listed_date"
)
LOCAL_WHERE = "local_landmark = 'Yes'"
PREFIX = "oakpark"
LOCAL_TYPE = "Village of Oak Park historic landmark"
NRHP_CITY = "Oak Park"
EARLIEST_DESIGNATION = 1968

_YEAR = r"((?:19|20)\d{2})"
DESIGNATION_YEAR = (
    re.compile(rf"Landmark\b[^;/]{{0,40}}?\b{_YEAR}\b", re.IGNORECASE),
    re.compile(rf"\b{_YEAR}\s+(?:Oak Park\s+)?(?:Historic\s+)?Landmark", re.IGNORECASE),
    re.compile(rf"Designated\b[^;/]{{0,30}}?\b{_YEAR}\b", re.IGNORECASE),
)
SHORT_DATE = re.compile(r"^\d{1,2}-[A-Za-z]{3}-(\d{2})$")  # `21-Jun-04`


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def title(text: str) -> str:
    """The Village's addresses are upper case: `951 CHICAGO AVE` -> `951 Chicago Ave`."""
    return text.title() if text.isupper() else text


def slug(address: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", address.lower()).strip("-")


def designation_year(note: str | None) -> int | None:
    """The year a landmark was designated, from `local_listed_date`.

    Examples:
        "Oak Park Historic Landmark, 1996 / FLW-Prairie School Historic District" -> 1996
        "Historic Landmark, designated December 8, 2014"                        -> 2014
        "1972 FLW Historic District, 2016 Historic Landmark"                    -> 2016
        "Designated November 7, 2005"                                           -> 2005
        "21-Jun-04"                                                             -> 2004
        "Frank Lloyd Wright-Prairie School of Architecture Historic District"   -> None
    """
    if not note:
        return None
    year = None
    short = SHORT_DATE.match(note)
    if short:
        year = 2000 + int(short.group(1))
    else:
        for pattern in DESIGNATION_YEAR:
            match = pattern.search(note)
            if match:
                year = int(match.group(1))
                break
    if year is not None and not EARLIEST_DESIGNATION <= year <= date.today().year:
        raise RuntimeError(f"Oak Park landmark designation year {year} from {note!r}")
    return year


def local_register() -> dict[str, list]:
    rows: dict[str, list] = {k: [] for k in COLUMNS}
    features = [
        feature
        for page in iter_features(
            LOCAL, out_fields=LOCAL_FIELDS, where=LOCAL_WHERE, return_geometry=True,
            out_sr=4326, order_by="OBJECTID",
        )
        for feature in page
    ]
    if not features:
        raise RuntimeError(f"{LOCAL.base} returned no landmarks")
    seen: set[str] = set()
    skipped = unnamed = dated = 0
    for feature in features:
        attrs = feature.get("attributes") or {}
        address = clean(attrs.get("ADDRESSFULL"))
        wkt = esri_geometry_to_wkt(feature.get("geometry"))
        if not address or wkt is None:
            skipped += 1
            continue
        address = title(address)
        key = slug(address)
        if key in seen:
            raise RuntimeError(f"Oak Park landmark address {address!r} is repeated")
        seen.add(key)
        name = clean(attrs.get("building_historical_name")) or clean(
            attrs.get("building_current_name")
        )
        if name is None:
            unnamed += 1
            name = address
        year = designation_year(clean(attrs.get("local_listed_date")))
        dated += year is not None
        rows["landmark_id"].append(f"{PREFIX}-lm-{key}")
        rows["name"].append(name)
        rows["geometry_raw"].append(wkt)
        rows["address"].append(address)
        rows["lm_type"].append(LOCAL_TYPE)
        rows["register_number"].append(None)
        rows["year_designated"].append(year)
    print(
        f"Oak Park local landmarks: {len(features)} rows, {len(seen)} published "
        f"({unnamed} named by address, {dated} with a designation year), "
        f"{skipped} without an address or point",
        file=sys.stderr,
    )
    return rows


def build() -> pa.Table:
    local = local_register()
    nr = national_register("USOKP", NRHP_CITY, PREFIX)
    data = {k: local[k] + nr[k] for k in COLUMNS}
    n = len(data["landmark_id"])
    return pa.table(
        {
            "landmark_id": pa.array(data["landmark_id"], type=pa.string()),
            "name": pa.array(data["name"], type=pa.string()),
            "city": pa.array(["USOKP"] * n, type=pa.string()),
            "geometry_raw": pa.array(data["geometry_raw"], type=pa.string()),
            "address": pa.array(data["address"], type=pa.string()),
            "lm_type": pa.array(data["lm_type"], type=pa.string()),
            "register_number": pa.array(data["register_number"], type=pa.string()),
            "year_designated": pa.array(data["year_designated"], type=pa.int64()),
        }
    )


if __name__ == "__main__":
    raise SystemExit(run(build))
