#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Luxembourg City's trees: the Service Parcs' tree register ("Cadastre des
arbres").

Source: the Ville de Luxembourg's ArcGIS Enterprise, layer "Arbres (Service
Parcs)" (DYNDATA/SCENERY/FeatureServer/0), which the city's interactive tree
cadastre on maps.vdl.lu draws (web scene 8dff5c9efe5c410d8a1c66ea9f9c5131,
"Cadastre des arbres du Service Parcs").  24,035 rows on 2026-12-15.  **No
licence is stated** on the layer, the scene or the portal item (the city's
datasets on data.public.lu are CC0, but this one is not among them), so it is
displayed with attribution only, not licensed for reuse.

  * **`BAUMID` is the key** (a GUID, distinct and non-null on every row):
    `vdl-{guid}`, lower case, braces dropped.  `OBJECTID` is the layer's own.
  * **Species is `BAUMART`**, a scientific name that sometimes carries the
    cultivar (`Ulmus x hollandica 'Commelin'`) or `species` for a genus
    (`Malus species`); `SORTE` is the cultivar when it is not in the name.
    `k.A.` (keine Angabe, 52) and `Baumgruppe-gemischt` (a mixed group, 65)
    publish as Unknown.
  * **`PFLANZDATUM`** is a date at local midnight; 19,000 of 21,600 are a 1
    January, a year.  A date after this year (one 2923) is dropped.
  * **`KRONENDURCHMESSER`** is the crown diameter in metres.
  * **`BAUMHOEHE`** is the height in metres (on all 24,039 trees on
    2026-12-16; median 8, max 40), published as `recorded_height_m`, apart
    from the LIDAR lookup's `height_m` (docs/TREE_HEIGHT.md).  No trunk
    diameter.

The layer also holds 353 city-owned trees in Roeser, Hesperange, Walferdange
and Strassen; `validate_coordinates` clips them to the city's line.
"""

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pyarrow as pa

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import Register, Tree, parse_name, publish, register_table  # noqa: E402
from shared.ingest import UNKNOWN_SPECIES  # noqa: E402
from shared.platforms.arcgis import FeatureLayer  # noqa: E402

LAYER = FeatureLayer(
    "https://maps.vdl.lu/arcgis/rest/services/DYNDATA/SCENERY/FeatureServer/0",
    timeout=180,
)
FIELDS = "OBJECTID,BAUMID,BAUMART,SORTE,KRONENDURCHMESSER,BAUMHOEHE,PFLANZDATUM"
DATA_SOURCE = "LUXEMBOURG_VDL"
NOT_NAMED = {"k.a.", "baumgruppe-gemischt"}
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
# Local midnight is 22:00 or 23:00 UTC the day before; two hours forward lands
# on the local day in both seasons.
LOCAL_OFFSET = timedelta(hours=2)
EARLIEST_YEAR = 1500


def guid(value) -> str | None:
    text = (value or "").strip().strip("{}").lower()
    return text or None


def planted(ms) -> date | None:
    if ms is None:
        return None
    day = (EPOCH + timedelta(milliseconds=ms) + LOCAL_OFFSET).date()
    if day.year < EARLIEST_YEAR or day.year > datetime.now(timezone.utc).year:
        return None
    return day


def cultivar_of(value) -> str | None:
    text = (value or "").strip().strip("'`\"‘’").strip()
    return text or None


def read(row: dict, register: Register) -> Tree | None:
    name = (row.get("BAUMART") or "").strip()
    if name.lower() in NOT_NAMED:
        species, cultivar = UNKNOWN_SPECIES, None
    else:
        species, cultivar = parse_name(name)
    crown = row.get("KRONENDURCHMESSER")
    height = row.get("BAUMHOEHE")
    return Tree(
        number=guid(row.get("BAUMID")),
        species=species,
        cultivar=cultivar_of(row.get("SORTE")) or cultivar,
        planted=planted(row.get("PFLANZDATUM")),
        crown_m=float(crown) if crown else None,
        height_m=float(height) if height and height > 0 else None,
    )


def load_register() -> pa.Table:
    """The published partition, as `luxembourg_remarkable_trees.py` links into it."""
    return register_table(
        read, city="Luxembourg City", city_code="LULUX", data_source=DATA_SOURCE,
        prefix="vdl", layer=LAYER, fields=FIELDS,
    )


if __name__ == "__main__":
    publish(
        read, city="Luxembourg City", city_code="LULUX", data_source=DATA_SOURCE,
        prefix="vdl", layer=LAYER, fields=FIELDS,
    )
