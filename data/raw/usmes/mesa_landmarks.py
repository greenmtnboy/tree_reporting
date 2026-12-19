#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Mesa, AZ's historic landmarks and National Register listings.

Two registers, both read live from ArcGIS layers:

* **The City of Mesa's Historic Landmarks**, the `Historic Landmark` layer
  (`Planning/PlanningLayers/MapServer/10` on the City's own server
  gis.mesaaz.gov, the layer behind the Planning and Zoning interactive map
  and the City's "Mesa Historic Districts and Landmarks" web map).  12 parcel
  polygons on 2026-12-18, each designated by City ordinance (the `HL`
  historic-landmark overlay; `Ordinance`, `OrdinanceLink` to the ordinance on
  Municode, `LocalYear` the year of designation).  Keyed by the ordinance
  number (`mesa-hl-{Ordinance}`; non-null and unique, a repeat raises),
  which is `register_number`; `SiteAddress` is the address and `LocalYear`
  `year_designated`.  The City's historic districts (`MapServer/11`) are
  areas and are not published.  Licence: none stated; displayed with
  attribution only, not licensed for reuse (the service names no licence;
  its copyright text is `COM`).  The 23-row "Historic Properties" tour layer
  (ArcGIS item d70ca17f9e5b423f904625e3295ccf9c) mixes designated landmarks
  with National Register listings and undesignated sites and is not read.
* **The National Register of Historic Places** (`shared.nrhp`), within
  `CITY_BOUNDS["USMES"]` and with `City` = `Mesa` -- the box also holds
  Chandler, Gilbert, Tempe, Phoenix, Scottsdale and Queen Creek listings.
  Keyed `mesa-nr-{NRIS_Refnum}`; districts are areas and are not published.
  NPS data is a US federal work.

12 City rows and 22 National Register rows on 2026-12-18.  A property on
both registers (Alma Ward Meeting House, Irving School, Ponderosa II House)
keeps both rows, as Ventura and Oxnard do: the two designations are separate
facts.  `lm_type` says which register each row is from.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_geometry_to_wkt, iter_features  # noqa: E402
from shared.nrhp import COLUMNS, national_register  # noqa: E402

LOCAL = FeatureLayer(
    "https://gis.mesaaz.gov/mesaaz/rest/services/Planning/PlanningLayers/MapServer/10",
    timeout=60,
)
LOCAL_FIELDS = "OBJECTID,Name,Ordinance,SiteAddress,LocalYear,Local_YN"
PREFIX = "mesa"
LOCAL_TYPE = "City of Mesa historic landmark"
NRHP_CITY_NAME = "Mesa"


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
            order_by="OBJECTID",
        )
        for feature in page
    ]
    if not features:
        raise RuntimeError(f"{LOCAL.base} returned no landmarks")
    seen: set[str] = set()
    skipped = 0
    for feature in features:
        attrs = feature.get("attributes") or {}
        number = attrs.get("Ordinance")
        if not number:
            raise RuntimeError(
                f"Mesa landmark OBJECTID {attrs.get('OBJECTID')} has no Ordinance"
            )
        ref = str(int(number))
        if ref in seen:
            raise RuntimeError(f"Mesa landmark Ordinance {ref} is repeated")
        seen.add(ref)
        name = clean(attrs.get("Name"))
        wkt = esri_geometry_to_wkt(feature.get("geometry"))
        if not name or wkt is None:
            skipped += 1
            continue
        year = attrs.get("LocalYear")
        rows["landmark_id"].append(f"{PREFIX}-hl-{ref}")
        rows["name"].append(name)
        rows["geometry_raw"].append(wkt)
        rows["address"].append(clean(attrs.get("SiteAddress")))
        rows["lm_type"].append(LOCAL_TYPE)
        rows["register_number"].append(ref)
        rows["year_designated"].append(int(year) if year else None)
    print(
        f"Mesa local landmarks: {len(features)} rows, {len(seen) - skipped} published, "
        f"{skipped} without a name or shape",
        file=sys.stderr,
    )
    return rows


def build() -> pa.Table:
    local = local_register()
    nr = national_register("USMES", NRHP_CITY_NAME, PREFIX)
    data = {k: local[k] + nr[k] for k in COLUMNS}
    n = len(data["landmark_id"])
    return pa.table(
        {
            "landmark_id": pa.array(data["landmark_id"], type=pa.string()),
            "name": pa.array(data["name"], type=pa.string()),
            "city": pa.array(["USMES"] * n, type=pa.string()),
            "geometry_raw": pa.array(data["geometry_raw"], type=pa.string()),
            "address": pa.array(data["address"], type=pa.string()),
            "lm_type": pa.array(data["lm_type"], type=pa.string()),
            "register_number": pa.array(data["register_number"], type=pa.string()),
            "year_designated": pa.array(data["year_designated"], type=pa.int64()),
        }
    )


if __name__ == "__main__":
    raise SystemExit(run(build))
