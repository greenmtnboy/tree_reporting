#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Duisburg's street trees (Straßenbäume), from the city's ArcGIS MapServer.

Source: layer 17 `Strassenbaeume` of
`geoportal2.duisburg.de/arcgisserver/rest/services/Masterportal/WFS_Fachdaten_WBD_MP/MapServer`,
the layer behind the dataset "Straßenbäume Duisburg" on opendata-duisburg.de
(Creative Commons Namensnennung 3.0 Deutschland, CC BY 3.0 DE), kept by the
Wirtschaftsbetriebe Duisburg (WBD), who manage the city's streets.  It holds
the trees in the public street space only -- not the parks, cemeteries or
woods -- **51,277 rows** when this was written.  The server reprojects, so
the points are requested in EPSG:4326.

**Keyed on `BAUMID`** (`100000014`), the WBD's tree number: unique and
non-null over the layer, and sparse (51,277 numbers over a range of 139,029),
the gaps of a register that retires trees, where a reload would number them
densely.  `OBJECTID` is dense 1..N and is not used; `BAUMNR` is a tree's
number within its street (1..529).  Published as `duisburg-100000014`.

**Species is `BAUMART`, the Latin name with the cultivar quoted**
(`Acer platanoides 'Columnare'`); `SORTE` repeats the cultivar alone.  The
cultivar is taken from `SORTE` (else the quotes) and passed as its own
column, since an apostrophe inside one (`'Paul's Scarlet'`, 70 rows) would
close the shared parser's quote.  `spec.` is a tree known to its genus, and
so is `Malus-hybriden spec.` (38 rows, "apple hybrids").  517 rows carry no
name and `Verschiedene Baumarten/Gruppe` ("various", 54) none either; both
publish as `Unknown`.  `BAUMART_DE` is the German
common name and is not mapped.

**`UMFANG` is the trunk circumference in centimetres** (on 50,929 rows,
median 110), converted to a diameter; 0 is unrecorded.  **`KRONENDM` is the
crown diameter in metres** (51,053 rows), published as `crown_width_m`.
**`PFLANZJAHR` is the planting year** (8,291 rows; 460 carry 0, which is
unrecorded), published as January 1 of the year.  The layer records no
height, no stem count and no empty sites.
"""

import re
import sys
from datetime import date
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    circumference_cm_to_dbh_inches,
    enforce_tree_schema,
    parse_plant_date_year,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features

LAYER = FeatureLayer(
    "https://geoportal2.duisburg.de/arcgisserver/rest/services/Masterportal/"
    "WFS_Fachdaten_WBD_MP/MapServer/17",
    timeout=300,
)
OUT_FIELDS = "OBJECTID,BAUMID,BAUMART,SORTE,UMFANG,KRONENDM,PFLANZJAHR"
ID_PREFIX = "duisburg-"

_QUOTES = "'‘’"
# `Malus-hybriden spec.`: hybrids of the genus, known to the genus.
_GENUS_HYBRIDS = re.compile(r"^([A-Z][a-z]+)-hybriden\b.*$")


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def parse_species(name, sorte) -> tuple[str | None, str | None]:
    """The name without its quoted cultivar, and the cultivar, apart."""
    text = clean(name)
    cultivar = clean(sorte)
    if text is None:
        return None, None
    cut = min((text.find(q) for q in _QUOTES if q in text), default=-1)
    if cut >= 0:
        quoted = text[cut + 1 :].strip().strip(_QUOTES).strip()
        cultivar = cultivar or quoted or None
        text = text[:cut].strip()
    text = _GENUS_HYBRIDS.sub(r"\1", text)
    return text or None, cultivar


def parse_id(value) -> str | None:
    if value is None:
        return None
    number = float(value)
    if number != int(number) or number <= 0:
        return None
    return f"{ID_PREFIX}{int(number)}"


def positive(value) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if number > 0 else None


def parse_plant_year(value) -> date | None:
    if not value:
        return None
    return parse_plant_date_year(int(value))


def make_transform(dropped: dict[str, int]):
    def transform(features: list[dict]) -> pa.Table:
        tree_id: list[str] = []
        species: list[str | None] = []
        cultivar: list[str | None] = []
        plant_date: list[date | None] = []
        latitude: list[float | None] = []
        longitude: list[float | None] = []
        dbh: list[float | None] = []
        crown: list[float | None] = []
        for feature in features:
            attrs = feature.get("attributes") or {}
            tid = parse_id(attrs.get("BAUMID"))
            if tid is None:
                dropped["no_id"] += 1
                continue
            lat, lon = esri_point(feature.get("geometry"))
            name, selection = parse_species(attrs.get("BAUMART"), attrs.get("SORTE"))
            tree_id.append(tid)
            species.append(name)
            cultivar.append(selection)
            plant_date.append(parse_plant_year(attrs.get("PFLANZJAHR")))
            latitude.append(lat)
            longitude.append(lon)
            circumference = positive(attrs.get("UMFANG"))
            dbh.append(circumference_cm_to_dbh_inches(circumference) if circumference else None)
            crown.append(positive(attrs.get("KRONENDM")))
        return pa.table(
            {
                "tree_id": pa.array(tree_id, type=pa.string()),
                "city": pa.array(["DEDUI"] * len(tree_id), type=pa.string()),
                "species": pa.array(species, type=pa.string()),
                "cultivar": pa.array(cultivar, type=pa.string()),
                "plant_date": pa.array(plant_date, type=pa.date32()),
                "latitude": pa.array(latitude, type=pa.float64()),
                "longitude": pa.array(longitude, type=pa.float64()),
                "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
                "crown_width_m": pa.array(crown, type=pa.float64()),
            }
        )

    return transform


def iter_feature_chunks():
    return iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True, out_sr=4326)


def tree_info() -> pa.Table:
    dropped = {"no_id": 0}
    table = stream_to_table(iter_feature_chunks(), make_transform(dropped), label="Duisburg OpenData")
    print(
        f"Duisburg OpenData: dropped {dropped['no_id']} row(s) with no BAUMID, "
        f"leaving {table.num_rows}",
        file=sys.stderr,
    )
    table = validate_coordinates(table, city="Duisburg", city_code="DEDUI")
    table = enforce_tree_schema(table, city="Duisburg", data_source="DUISBURG_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
