#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Velsen's municipal trees: "Bomen gemeente Velsen".

Source: `Bomen.geojson` in the gemeente's own GitHub repository
(https://github.com/IenS-Velsen/Bomen), catalogued on data.overheid.nl as
`bomen-gemeente-velsen` under CC0 1.0.  One upload, on 2023-02-06: 20,672
rows.  The coordinates are RD New (EPSG:28992), as the file's `crs` says.

**`ID` is the key** (`velsen-77`), non-null and distinct; `BOOM_NUMMER`, the
number on the tree, repeats once.

**Species is `BOOM_NAAM`** (329 values), scientific with a quoted cultivar;
`carp.` and `euram.` abbreviate *Ulmus carpinifolia* (now *U. minor*) and
*Populus x euramericana* (*P. x canadensis*).  `Onbekend` (134) publishes as
Unknown.  **`BOOM_STAMDIAMETER` is a trunk-diameter class in metres** (`0,00 -
0,25 m` ... `> 1,00 m`), published as its midpoint.  `BOOM_HOOGTE` is a band
and is not published; there is no planting year, only a growth phase.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, parse_name, publish
from shared.ingest import get_json_with_retry, rd_to_wgs84

GEOJSON_URL = "https://raw.githubusercontent.com/IenS-Velsen/Bomen/main/Bomen.geojson"
RD_NEW = "EPSG::28992"
DIAMETER = ClassReader("BOOM_STAMDIAMETER", scale=100)
ABBREVIATED = (("Ulmus carp.", "Ulmus minor"), ("Populus euram.", "Populus x canadensis"))
NAME_FIXES = {
    "Pinus nigra Nigra": "Pinus nigra",
    "Fraxinus americana var. 'Microcarpa'": "Fraxinus americana",
    "Malus toringo var. 'Sargentii'": "Malus toringo",
    "Betula utilis subsp. 'Jacquemontii'": "Betula utilis",
}


def rows():
    payload = get_json_with_retry(GEOJSON_URL, timeout=180)
    crs = ((payload.get("crs") or {}).get("properties") or {}).get("name") or ""
    if not crs.endswith(RD_NEW):
        raise RuntimeError(f"Velsen's GeoJSON is in {crs!r}, not {RD_NEW}")
    for feature in payload["features"]:
        point = (feature.get("geometry") or {}).get("coordinates")
        latitude = longitude = None
        if point:
            latitude, longitude = rd_to_wgs84(point[0], point[1])
        yield feature["properties"], latitude, longitude


def read(row: dict, register: Register) -> Tree | None:
    name = row["BOOM_NAAM"] or ""
    for short, full in ABBREVIATED:
        name = name.replace(short, full)
    species, cultivar = parse_name(name, NAME_FIXES)
    return Tree(
        number=int(row["ID"]) if row["ID"] is not None else None,
        species=species,
        cultivar=cultivar,
        dbh_cm=DIAMETER(row["BOOM_STAMDIAMETER"]),
    )


if __name__ == "__main__":
    publish(
        read, city="Velsen", city_code="NLVEL", data_source="VELSEN_OPENDATA", prefix="velsen",
        rows=rows(), classes=(DIAMETER,),
    )
