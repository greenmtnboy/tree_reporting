#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Beverly Hills, CA's Golden Shield cultural sites and National Register listings.

Two registers, both read live from ArcGIS layers:

* **The City of Beverly Hills Golden Shield cultural sites**, the `Golden
  Shield` layer (`PublicArtTab2021/MapServer/5` on the City's own server
  gis.beverlyhills.org, the layer behind the City's "Golden Shield Historic
  Tour" app, gis.beverlyhills.org/VBH/HistoricTour/).  The City awards a
  numbered golden shield plaque to a site of the City's cultural history (the
  Valdez adobe homestead, Lawry's, the Brown Derby, the Beverly Hills
  Speedway): 29 points on 2026-12-18, shields No. 1 to No. 28, No. 28 (the
  Speedway) at two sites.  Keyed by the layer's `GISID` (non-null and unique
  over the layer, a repeat raises; the shield number repeats, so it is not the
  key), `beverlyhills-gs-{GISID}`.  `register_number` is the shield number,
  read from `SHORT_DESC` (`Golden Shield: No. 7`); `year_designated` is the
  year of its `Awarded:` date, null where the text says only `Nominated:`
  (No. 19 onwards on 2026-12-18).  The layer has no address column.  Licence:
  none stated; displayed with attribution only, not licensed for reuse (the
  service names none; `copyrightText` "City of Beverly Hill IT/GIS").
* **The National Register of Historic Places** (`shared.nrhp`), within
  `CITY_BOUNDS["USBVH"]` and with `City` = `Beverly Hills` -- the box also
  holds Los Angeles and West Hollywood listings.  Seven buildings on
  2026-12-18 (the Virginia Robinson Estate, the Beverly Wilshire, the Fox
  Wilshire Theatre ...); the Doheny Estate/Greystone is a district, an area,
  and is not published.  Keyed `beverlyhills-nr-{NRIS_Refnum}`.  NPS data is
  a US federal work.

**What is not read.**  The City's Local Register of Historic Properties (the
landmarks the Cultural Heritage Commission designates) is published only as
documents on beverlyhills.org, not as a GIS layer.  The City's `Historic
Survey` layer (`CBHExtOpen/Unitecop_layers_wm_HistoricResources101/
MapServer/0`, 1,047 points) is a survey, not a register: each row carries a
California Historical Resource Status Code from a survey evaluation (`5D3`
appears to contribute to an eligible district, 305; `6L`/`6Z` found
ineligible, 365; `DEMOLISHED`, 23; `NO LONGER A VALID DISTRICT`, 28), and no
row carries `5S1`, the code for a locally designated property, so it names
no designation to publish.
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
    "https://gis.beverlyhills.org/arcgis/rest/services/PublicArtTab2021/MapServer/5",
    timeout=60,
)
LOCAL_FIELDS = "OBJECTID,GISID,NAME,TAB_NAME,SHORT_DESC"
PREFIX = "beverlyhills"
LOCAL_TYPE = "City of Beverly Hills Golden Shield cultural site"
SHIELD_NUMBER = re.compile(r"Golden Shield:\s*No\.\s*(\d+)", re.IGNORECASE)
AWARDED = re.compile(r"Awarded:\s*[A-Za-z]+\s+\d{1,2},\s*(\d{4})", re.IGNORECASE)
# The National Register's `City` for listings in Beverly Hills.
NRHP_CITY_NAME = "Beverly Hills"


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def golden_shields() -> dict[str, list]:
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
        raise RuntimeError(f"{LOCAL.base} returned no Golden Shield sites")
    seen: set[str] = set()
    skipped = 0
    for feature in features:
        attrs = feature.get("attributes") or {}
        gisid = attrs.get("GISID")
        if gisid is None or str(gisid).strip() == "":
            raise RuntimeError(
                f"Golden Shield OBJECTID {attrs.get('OBJECTID')} has no GISID"
            )
        ref = str(int(gisid))
        if ref in seen:
            raise RuntimeError(f"Golden Shield GISID {ref} is repeated")
        seen.add(ref)
        name = clean(attrs.get("NAME"))
        wkt = esri_geometry_to_wkt(feature.get("geometry"))
        if not name or wkt is None:
            skipped += 1
            continue
        desc = attrs.get("SHORT_DESC") or ""
        number = SHIELD_NUMBER.search(desc)
        awarded = AWARDED.search(desc)
        rows["landmark_id"].append(f"{PREFIX}-gs-{ref}")
        rows["name"].append(name)
        rows["geometry_raw"].append(wkt)
        rows["address"].append(None)
        rows["lm_type"].append(LOCAL_TYPE)
        rows["register_number"].append(number.group(1) if number else None)
        rows["year_designated"].append(int(awarded.group(1)) if awarded else None)
    print(
        f"Beverly Hills Golden Shield: {len(features)} rows, "
        f"{len(features) - skipped} published, {skipped} without a name or shape",
        file=sys.stderr,
    )
    return rows


def build() -> pa.Table:
    local = golden_shields()
    nr = national_register("USBVH", NRHP_CITY_NAME, PREFIX)
    data = {k: local[k] + nr[k] for k in COLUMNS}
    n = len(data["landmark_id"])
    return pa.table(
        {
            "landmark_id": pa.array(data["landmark_id"], type=pa.string()),
            "name": pa.array(data["name"], type=pa.string()),
            "city": pa.array(["USBVH"] * n, type=pa.string()),
            "geometry_raw": pa.array(data["geometry_raw"], type=pa.string()),
            "address": pa.array(data["address"], type=pa.string()),
            "lm_type": pa.array(data["lm_type"], type=pa.string()),
            "register_number": pa.array(data["register_number"], type=pa.string()),
            "year_designated": pa.array(data["year_designated"], type=pa.int64()),
        }
    )


if __name__ == "__main__":
    raise SystemExit(run(build))
