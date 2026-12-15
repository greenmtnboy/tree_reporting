"""The tree register Barendrecht, Albrandswaard and Ridderkerk share.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.

Source: `BOR_gedeeld_Bomen_weergave`, a hosted layer of the BAR-organisatie
(the three towns' joint civil service; ArcGIS Online item
bdf3f0ed03424107a42020517ec11f5d): 57,512 rows on 2026-12-13, last loaded
2024-05-29.  The item states no licence.  The same register is catalogued on
data.overheid.nl once per town under CC0 1.0 (`5539-bomen-barendrecht`,
`5903-bomen-albrandswaard`, `10939-bomen-ridderkerk`), but the server those
records point at (maps.bar-organisatie.nl) does not answer from outside.

Each town reads its own rows by `GEMCO`, the municipality code.

**`OBJECT_GUID` is the key** (`ridderkerk-48F41E3B...`), the register's own
identifier, non-null and distinct over the whole layer; `OBJECTID` is 1..N.

**Species is `LATBOOMSOORT`** (618 values).  `AANLEGJAAR` is the planting
year.  **`DIAMETER` is a trunk-diameter class in centimetres** (`< 20` ...
`> 100`), published as its midpoint.  `BOOMHOOGTE` is a height band and is not
published.

**Dropped**: rows whose `BOOMTYPE`, `BOOMHOOGTE` or species is `Niet aanwezig`
("not present", some 370 over the three towns), a tree that is no longer there.
"""

from __future__ import annotations

from shared.dutch import ClassReader, Register, Tree, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services5.arcgis.com/YcaUb9DjrbJgZAt2/arcgis/rest/services/"
    "BOR_gedeeld_Bomen_weergave/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,OBJECT_GUID,LATBOOMSOORT,AANLEGJAAR,DIAMETER,BOOMTYPE,BOOMHOOGTE"
GONE = "Niet aanwezig"

DIAMETER = ClassReader("DIAMETER")


def read(row: dict, register: Register) -> Tree | None:
    if GONE in (row["BOOMTYPE"], row["BOOMHOOGTE"], row["LATBOOMSOORT"]):
        return register.drop("not present")
    species, cultivar = parse_name(row["LATBOOMSOORT"])
    return Tree(
        number=(row["OBJECT_GUID"] or "").strip() or None,
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["AANLEGJAAR"]),
        dbh_cm=DIAMETER(row["DIAMETER"]),
    )


def publish_town(*, city: str, city_code: str, prefix: str, municipality: str) -> None:
    """Write one town's share of the register to stdout."""
    publish(
        read, city=city, city_code=city_code, data_source=f"{city.upper()}_OPENDATA", prefix=prefix,
        layer=LAYER, fields=FIELDS, where=f"GEMCO = '{municipality}'", classes=(DIAMETER,),
    )
