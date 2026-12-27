"""New York's and San Francisco's landmark ingests read the row endpoint.

Both read Socrata's `/api/views/{id}/rows.csv` until the platform removed it in
December 2026 (410 Gone).  The row endpoint names columns by field, leaves nulls
out of a record and serves numbers as text and geometry as GeoJSON, so what the
models bind is checked here.  The HTTP layer is faked.
"""

from __future__ import annotations

import sys
from pathlib import Path

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))
sys.path.insert(0, str(RAW_DIR / "usnyc"))
sys.path.insert(0, str(RAW_DIR / "ussfo"))

import nyc_landmarks
import sf_landmarks
from shared.platforms import socrata

SQUARE = {
    "type": "MultiPolygon",
    "coordinates": [[[[-74.0, 40.0], [-74.0, 41.0], [-73.0, 41.0], [-74.0, 40.0]]]],
}
SQUARE_WKT = "MULTIPOLYGON(((-74.0 40.0, -74.0 41.0, -73.0 41.0, -74.0 40.0)))"


def fake_portal(monkeypatch, records: list[dict]) -> set[str]:
    urls: set[str] = set()

    def get(url, params=None, **_):
        urls.add(url)
        if params["$select"] == "count(*) as n":
            return [{"n": str(len(records))}]
        return records

    monkeypatch.setattr(socrata, "get_json_with_retry", get)
    return urls


def nyc(number, name="A House", **extra) -> dict:
    return {"lpc_lpnumb": number, "lpc_name": name, "the_geom": SQUARE, **extra}


def test_new_york_reads_the_row_endpoint(monkeypatch):
    urls = fake_portal(monkeypatch, [nyc("LP-00330", borough="SI")])
    assert nyc_landmarks.landmarks().to_pylist() == [
        {
            "landmark_id": "nyc-LP-00330",
            "name": "A House",
            "city": "USNYC",
            "borough": "SI",
            "the_geom": SQUARE_WKT,
        }
    ]
    assert urls == {"https://data.cityofnewyork.us/resource/buis-pvji.json"}


def test_a_new_york_designation_with_several_sites_keeps_them_all():
    table = nyc_landmarks.transform([nyc("LP-01961", "Lamppost 1"), nyc("LP-01961", "Lamppost 2")])
    assert table["name"].to_pylist() == ["Lamppost 1", "Lamppost 2"]
    assert table["borough"].null_count == 2


def test_a_new_york_row_without_a_number_or_name_is_dropped():
    assert nyc_landmarks.transform([nyc(None), nyc("LP-1", None), nyc("LP-2")]).num_rows == 1


def test_san_francisco_reads_the_row_endpoint(monkeypatch):
    urls = fake_portal(
        monkeypatch,
        [
            {
                "objectid": "1",
                "name": "Mint Mall and Hall",
                "landmarkno": "321",
                "address": "951-957 Mission",
                "proptype": "Mixed Use",
                "yearbuilt": "1916",
                "yeardes": "2025",
                "desage": "109",
                "the_geom": SQUARE,
            },
            # A proposal: named, but not yet numbered or dated.
            {"objectid": "2", "name": "Excelsior Branch Library", "the_geom": SQUARE},
            {"objectid": "88", "the_geom": SQUARE},
            {"objectid": "92", "name": "  ", "the_geom": SQUARE},
        ],
    )
    unnumbered = dict.fromkeys(["landmarkno", "address", "proptype", "yearbuilt", "yeardes", "desage"])
    assert sf_landmarks.landmarks().to_pylist() == [
        {
            "OBJECTID": "sf-1",
            "name": "Mint Mall and Hall",
            "city": "USSFO",
            "landmarkno": 321,
            "address": "951-957 Mission",
            "proptype": "Mixed Use",
            "yearbuilt": 1916,
            "yeardes": 2025,
            "desage": 109,
            "the_geom": SQUARE_WKT,
        },
        {"OBJECTID": "sf-2", "name": "Excelsior Branch Library", "city": "USSFO", **unnumbered, "the_geom": SQUARE_WKT},
    ]
    assert urls == {"https://data.sf.gov/resource/rzic-39gi.json"}
