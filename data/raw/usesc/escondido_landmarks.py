#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Escondido's Local Register of Historical Places and National Register listings.

Two registers, both read live from ArcGIS layers:

* **The Escondido Local Register**, as flagged in the City's Historic Survey
  (`HistoricSurveys/FeatureServer/0` on the City's ArcGIS Online
  organisation, item 6d6527be17d9477e9cb13cf4390a4ea9, owner
  `CityofEscondido`: "Completed in 1990 and updated in 2001, the Escondido
  Historic Survey identifies properties 50 years or older").  Each survey
  record is a point geocoded to its address, with the parcel `APN` and a
  free-text `HISTORIC` status built from the survey's codes (`S`, `IS`,
  `CO`, `NC`, ...) where `LR` marks a property on the Local Register
  (`S/LR`, `IS/LR(WOOD HOUSE)`, `CO, LR`).  Only those records are
  published; one whose status says it was demolished (`DEMO/LR`,
  `S/LR - DEMO`) is not.  237 `LR` records on 2026-11-30, 2-row repeats of
  one parcel among them; the key is the parcel, `escondido-lr-{APN}`, and a
  parcel's first record (by OBJECTID) gives the row, its name the first
  proper name any of its records carries.  The name is the parenthesised
  building name in the status where there is one (`WOOD HOUSE` -> `Wood
  House`; part-of-building notes such as `REAR`, `BARN` or `CURB MARKING`
  are not names), else the street address.  The survey publishes no
  designation date or register number.  No licence is stated: the item's
  `licenseInfo` is a liability disclaimer ("Information is provided as a
  public service for your convenience ...").
* **The National Register of Historic Places** (`shared.nrhp`), within
  `CITY_BOUNDS["USESC"]` and with `City = Escondido`; keyed
  `escondido-nr-{NRIS_Refnum}`.  NPS data is a US federal work.

A property on both registers keeps both rows, as Portland, ME and Columbus
do: the two designations are separate facts.  `lm_type` names the register.
"""

import re
import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_geometry_to_wkt, iter_features  # noqa: E402
from shared.nrhp import COLUMNS, national_register  # noqa: E402

SURVEY = FeatureLayer(
    "https://services2.arcgis.com/eJcVbjTyyZIzZ5Ye/arcgis/rest/services/"
    "HistoricSurveys/FeatureServer/0"
)
SURVEY_FIELDS = "OBJECTID,APN,address,HISTORIC"
PREFIX = "escondido"
LOCAL_TYPE = "Escondido Local Register of Historical Places"

LOCAL_REGISTER = re.compile(r"\bLR\b")
DEMOLISHED = re.compile(r"^DEMO\b|-\s*DEMO\b")
# Parenthesised notes that describe part of a property, not its name.
NOT_A_NAME = re.compile(
    r"^(REAR|FRONT|FRT|BARN|BACK HOUSE|ALLEY HOUSE|HOUSE ?& ?GATES|HORSERINGS|"
    r"MULTIPLE STRUCT|DEMO)$|CURB|HRSRING"
)
# The status field is 20 characters wide in places, which cut these short.
NAME_FIXES = {
    "BLACKWELL HOUSE": "Blackwell House",
    "ANDERSON HOWEL": "Anderson Howell",
    "ESCWOMANS CLUB": "Escondido Woman's Club",
    "ESC HOSPITAL": "Escondido Hospital",
    "ABMOONJEWLERY": "A.B. Moon Jewelry",
    "COMM. HOTEL": "Commercial Hotel",
    "7TH DAY ADVNT": "Seventh-day Adventist Church",
    "CONG CH HALL": "Congregational Church Hall",
    "1ST BAPT&CURB": "First Baptist Church",
    "CULP HSE&CURB": "Culp House",
    "BANDY&CURBMRK": "Bandy",
    "WOHLFORD HSE": "Wohlford House",
    "ICE HOUSE": "Ice House",
}


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def proper_name(status: str) -> str | None:
    """The building name in a Local Register status, or None.

    Examples:
        "IS/LR (WOOD HOUSE)"              -> "Wood House"
        "S/LR(BLACKWELL HOUSE"            -> "Blackwell House"
        "CURB MARKING, S/LR(1ST BAPT&CURB)" -> "First Baptist Church"
        "IS/LR (REAR)"                    -> None
        "S/LR"                            -> None
    """
    for raw in re.findall(r"\(([^()]*)\)?", status):
        note = clean(raw.upper())
        if not note:
            continue
        if note in NAME_FIXES:
            return NAME_FIXES[note]
        if NOT_A_NAME.search(note):
            continue
        return note.title()
    return None


def address_title(address: str) -> str:
    """`455 E 5TH AVE` -> `455 E 5th Ave`."""
    return " ".join(w.lower() if w[0].isdigit() else w.title() for w in address.split())


def local_register() -> dict[str, list]:
    rows: dict[str, list] = {k: [] for k in COLUMNS}
    records = [
        feature
        for page in iter_features(
            SURVEY, out_fields=SURVEY_FIELDS, return_geometry=True, out_sr=4326,
            order_by="OBJECTID",
        )
        for feature in page
    ]
    if not records:
        raise RuntimeError(f"{SURVEY.base} returned no survey records")
    by_parcel: dict[str, list[dict]] = {}
    demolished = skipped = 0
    for feature in records:
        attrs = feature.get("attributes") or {}
        status = clean(attrs.get("HISTORIC")) or ""
        if not LOCAL_REGISTER.search(status):
            continue
        if DEMOLISHED.search(status):
            demolished += 1
            continue
        apn = clean(attrs.get("APN"))
        if not apn or esri_geometry_to_wkt(feature.get("geometry")) is None:
            skipped += 1
            continue
        by_parcel.setdefault(apn, []).append(feature)
    if not by_parcel:
        raise RuntimeError("Escondido historic survey: no Local Register (`LR`) records")
    for apn, features in by_parcel.items():
        first = features[0]["attributes"]
        address = address_title(clean(first.get("address")) or "")
        name = next(
            (n for f in features if (n := proper_name(clean(f["attributes"].get("HISTORIC")) or ""))),
            None,
        )
        rows["landmark_id"].append(f"{PREFIX}-lr-{apn}")
        rows["name"].append(name or address)
        rows["geometry_raw"].append(esri_geometry_to_wkt(features[0].get("geometry")))
        rows["address"].append(address or None)
        rows["lm_type"].append(LOCAL_TYPE)
        rows["register_number"].append(None)
        rows["year_designated"].append(None)
    print(
        f"Escondido local register: {sum(len(v) for v in by_parcel.values())} `LR` survey "
        f"records on {len(by_parcel)} parcels published, {demolished} demolished, "
        f"{skipped} without a parcel or point",
        file=sys.stderr,
    )
    return rows


def build() -> pa.Table:
    local = local_register()
    national = national_register("USESC", "Escondido", PREFIX)
    data = {k: local[k] + national[k] for k in COLUMNS}
    n = len(data["landmark_id"])
    return pa.table(
        {
            "landmark_id": pa.array(data["landmark_id"], type=pa.string()),
            "name": pa.array(data["name"], type=pa.string()),
            "city": pa.array(["USESC"] * n, type=pa.string()),
            "geometry_raw": pa.array(data["geometry_raw"], type=pa.string()),
            "address": pa.array(data["address"], type=pa.string()),
            "lm_type": pa.array(data["lm_type"], type=pa.string()),
            "register_number": pa.array(data["register_number"], type=pa.string()),
            "year_designated": pa.array(data["year_designated"], type=pa.int64()),
        }
    )


if __name__ == "__main__":
    raise SystemExit(run(build))
