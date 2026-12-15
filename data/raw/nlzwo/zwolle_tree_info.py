#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Zwolle's municipal trees: the "Bomen" layer of its green register.

Source: `BOR_groen_wegen` layer 2 on the gemeente's own ArcGIS server
("Bomen vanuit Obsurv, welke wekelijks geactualiseerd wordt in het weekend",
refreshed from the asset system every weekend), published on ArcGIS Online as
item 2a37e79730854337931963cddb75bc81 with the licence "Publiek Domein Mark".
79,937 rows on 2026-12-13.

**`BEHEEROBJECTOMSCHRIJVING` is the key** (`zwolle-0010-10.bm0270`: the green
area and the tree's number in it), non-null and distinct on every row, as at
Delft and Oss.  `BM_ID` is distinct too, but is a near-dense run in the export
database and nothing says it survives a reload; a handful of remarks (`was
0020-20.bm0170`) show the register does renumber a tree now and then.

**Species is `BOOMSORTIMENT`** (639 values; some carry no-break spaces).
`Boom NTB` ("to be determined", 689) publishes as Unknown.

**`DIAMETER` is the trunk diameter in centimetres**, mostly to the ten: its
median climbs 10, 20, 30, 40, 50, 60, 80 with the height band.  0 (1,452 rows)
is none, and the dozen above 3 m are years and typing errors.
**`KROONOMVANG` is a crown-spread class** (`a. 0 - 3 m` ... `f. > 30 m`),
published as its midpoint.  `AANLEGJAAR` is the planting year; `HOOGTE` is a
band and is not published.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, measured_cm, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://gisservices.zwolle.nl/ArcGIS/rest/services/"
    "BOR_groen_wegen/MapServer/2",
    timeout=180,
)
CROWN = ClassReader("KROONOMVANG")
NAME_FIXES = {
    "Crataegomespilus dar. 'J. d'Asnieres'": "Crataegomespilus dardarii 'Jules d'Asnieres'",
}


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["BOOMSORTIMENT"], NAME_FIXES)
    return Tree(
        number=(row["BEHEEROBJECTOMSCHRIJVING"] or "").strip() or None,
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["AANLEGJAAR"]),
        dbh_cm=measured_cm(row["DIAMETER"]),
        crown_m=CROWN(row["KROONOMVANG"]),
    )


if __name__ == "__main__":
    publish(
        read, city="Zwolle", city_code="NLZWO", data_source="ZWOLLE_OPENDATA", prefix="zwolle",
        layer=LAYER, classes=(CROWN,),
        fields="OBJECTID,BEHEEROBJECTOMSCHRIJVING,BOOMSORTIMENT,AANLEGJAAR,DIAMETER,KROONOMVANG",
    )
