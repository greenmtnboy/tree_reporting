"""The tree register Woerden keeps for itself and Oudewater.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.

Source: `open_data_groenbeheer_archief`, a hosted layer on the ArcGIS Online
account of the gemeente Woerden (item 3019bc9ddb6d4e86a032d5e23c873085), which
runs Oudewater's public space as well as its own: 32,000 rows on 2026-12-13,
last edited 2026-02-02, exported from the Obsurv register.

**No licence is stated** on the item. The trees are displayed with attribution
only and are not licensed for reuse; the catalogue label says so.

Each council reads its own rows by `WOONPLAATS`, the place a tree stands in.

`BEHEEROBJECTOMSCHRIJVING` is the key (`WO0487.bm108`), distinct over the
whole layer. `AANLEGJAAR` is the planting year. `AAA Onbekend Bert` (450) is
the register's own "unknown".

**`DIAMETER` is the trunk in centimetres on a few hundred trees**: 0 on most
rows and 1 on 462, trees up to 18 m tall among them, so 1 is read as
unrecorded too.
"""

from __future__ import annotations

from shared.dutch import Register, Tree, measured_cm, parse_name, planting_date, publish
from shared.platforms.arcgis import FeatureLayer

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/6eidercomFO9xiVB/arcgis/rest/services/"
    "open_data_groenbeheer/FeatureServer/1",
    timeout=180,
)
FIELDS = "OBJECTID,BEHEEROBJECTOMSCHRIJVING,BOOMSORTIMENT,AANLEGJAAR,DIAMETER"
OUDEWATER = "('Oudewater', 'Snelrewaard', 'Papekop', 'Hekendorp')"
NAME_FIXES = {"Bol Acacia": "Robinia pseudoacacia 'Umbraculifera'"}


def read(row: dict, register: Register) -> Tree | None:
    species, cultivar = parse_name(row["BOOMSORTIMENT"], NAME_FIXES)
    dbh = measured_cm(row["DIAMETER"])
    return Tree(
        number=row["BEHEEROBJECTOMSCHRIJVING"],
        species=species,
        cultivar=cultivar,
        planted=planting_date(row["AANLEGJAAR"]),
        dbh_cm=dbh if dbh != 1 else None,
    )


def publish_town(*, city: str, city_code: str, prefix: str, oudewater: bool) -> None:
    """Write one council's share of the register to stdout."""
    publish(
        read, city=city, city_code=city_code, data_source=f"{city.upper()}_OPENDATA", prefix=prefix,
        layer=LAYER, fields=FIELDS, where=f"WOONPLAATS {'IN' if oudewater else 'NOT IN'} {OUDEWATER}",
    )
