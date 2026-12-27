#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///

"""
Vancouver's heritage sites, from opendata.vancouver.ca, as Arrow IPC on stdout.

Source: https://opendata.vancouver.ca/explore/dataset/heritage-sites/information/
Dataset: Heritage Sites, the Vancouver Heritage Register (about 2,480 records),
Open Government Licence - Vancouver.

The city rebuilt the dataset on 2026-12-18.  The new one has no record id and
no evaluation group (A, B or C), and lists buildings only: the archaeological
sites, streetscapes, trees and monuments are gone from it.

Field mapping:
  address + building_name_specifics -> landmark_id  ("cavan-2864-w-3rd-ave")
  building_name_specifics           -> name, else the address
  address                           -> address
  category                          -> category
  heritage_classification           -> protection_type, the register's codes: M municipal
                                       designation, HA historic area, HRA revitalization agreement, ...
  geo_point_2d                      -> geometry_raw (WKT POINT)

**The id is the address and the name together**, the only pair that tells the
records apart: 65 repeat an address (the houses of one lot).  So an id moves
when the city renames a building or corrects its address.  Two spellings that
fold to one id (`HEATLEY N. FT.` and `HEATLEY N. FT`, December 2026, the second
drawn across town) are one site, and the fuller spelling is kept.
"""

import re
import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import get_json_with_retry, make_point_wkt, validate_coordinates

DATASET_URL = "https://opendata.vancouver.ca/api/explore/v2.1/catalog/datasets/heritage-sites/exports/json"
FIELDS = ("address", "building_name_specifics", "category", "heritage_classification", "geo_point_2d")


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def slug(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def display_address(text: str | None) -> str | None:
    """`2864 W 3RD AVE` -> `2864 W 3rd Ave`."""
    return " ".join(word.capitalize() for word in text.split()) if text else None


def landmark_rows(records: list[dict]) -> list[dict]:
    if records and (missing := set(FIELDS) - set(records[0])):
        raise RuntimeError(f"heritage-sites lost its fields {sorted(missing)}")
    by_id: dict[str, dict] = {}
    # Longest address first, so the fuller of two spellings is the one kept.
    for record in sorted(records, key=lambda r: (-len(r["address"] or ""), r["address"] or "")):
        address, building = clean(record["address"]), clean(record["building_name_specifics"])
        key = "-".join(part for part in (slug(address), slug(building)) if part)
        point = record["geo_point_2d"] or {}
        if not key or not point:
            continue
        by_id.setdefault(
            f"cavan-{key}",
            {
                "landmark_id": f"cavan-{key}",
                "name": building or display_address(address),
                "latitude": point["lat"],
                "longitude": point["lon"],
                "address": display_address(address),
                "category": clean(record["category"]),
                "protection_type": clean(record["heritage_classification"]),
            },
        )
    print(f"Vancouver landmarks: {len(by_id)} of {len(records)} records kept", file=sys.stderr)
    return [by_id[key] for key in sorted(by_id)]


def transform(rows: list[dict]) -> pa.Table:
    def col(name: str, type_: pa.DataType) -> pa.Array:
        return pa.array([r[name] for r in rows], type=type_)

    return pa.table(
        {
            "landmark_id": col("landmark_id", pa.string()),
            "city": pa.array(["CAVAN"] * len(rows), type=pa.string()),
            "name": col("name", pa.string()),
            "geometry_raw": pa.array(
                [make_point_wkt(r["longitude"], r["latitude"]) for r in rows], type=pa.string()
            ),
            "latitude": col("latitude", pa.float64()),
            "longitude": col("longitude", pa.float64()),
            "address": col("address", pa.string()),
            "category": col("category", pa.string()),
            "protection_type": col("protection_type", pa.string()),
        }
    )


def landmarks() -> pa.Table:
    records = get_json_with_retry(DATASET_URL, timeout=180)
    return validate_coordinates(transform(landmark_rows(records)), city="Vancouver landmarks")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))
