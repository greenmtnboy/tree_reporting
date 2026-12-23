#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Norderstedt's tree register (Baumkataster), from the city's GeoServer WFS.

Source: `vek:vw_GIS_Baum` ("Baumkataster - GeoVal Live") on
`geoservice.norderstedt.de/geoserver/ows`, the WFS catalogued as "WFS
Baumkataster Stadt Norderstedt (Downloaddienst)" (GDI-DE record
242f8b1a-0d2e-494e-a9a3-b802037bf5da) under Datenlizenz Deutschland –
Namensnennung – Version 2.0; the service's access constraint is the
attribution "Herausgeber: Stadtverwaltung Norderstedt".  The trees on the
city's own ground: streets, green spaces, public buildings, playgrounds,
cemeteries.

**The live view, not the published snapshot.**  The same service carries
`gru:gruen_baum` ("Baumkataster", 31,084 rows), the extract the catalogue
describes, dated 2022.  `vw_GIS_Baum` is the tree-management system's own
view of the same register (40,910 rows; 31,066 of the snapshot's tree
numbers are in it), with each tree's status; its trunk sizes differ from the
snapshot's on 24,754 of the trees both hold, so it is the one being kept.
Of its rows, 8,531 are `Baumstatus` `gefällt` (felled) and are dropped, and
so are the 1,309 `Kategorie` `Privatbäume`, private trees the city records
but leaves out of its published register (`pub = 0` there) and names no
species for.  **31,214 trees** when this was written.

**Keyed on `BaumID`** (`100000017`): unique over the view, the system's
tree key; `Baumnummer` is the number painted on the tree, also unique, but
the key is what the system joins on.  Published as `norderstedt-100000017`.

**The points are read in EPSG:25832** (ETRS89 / UTM 32N) and converted here
(`shared/utm.py`): the server's EPSG:4326 output is rounded to four decimal
places, about 7 m.

**Species is `Baumart_bot`, the Latin name with the cultivar quoted**
(`Carpinus betulus 'Fastigiata'`), passed to the shared hygiene with the
cultivar apart; `spec.` is a tree known to its genus.  820 kept trees name
no species and publish as `Unknown`.  `Baumart_de` is the German name and is
not mapped.

**Trunk.**  `Stammdurchmesser` is the trunk diameter in centimetres and
`Stammumfang` the circumference; they agree (ratio 3.14).  `Staemme` is the
number of stems, and the diameter is the combined one: on the register's
English oaks the median diameter is 53 cm for one stem, 76 for two (√2 × 53
= 75), so a multi-stem tree's diameter is published as it stands and the
count as `stem_count`.  A 0 is unrecorded.  **`Hoehe` is the height in
metres** (`height_m`) and **`Kronendurchmesser` the crown diameter in
metres** (`crown_width_m`).  The view has no planting date.
"""

import re
import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.diameters import stem_count
from shared.ingest import (
    circumference_cm_to_dbh_inches,
    cm_to_inches,
    enforce_tree_schema,
    get_json_with_retry,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.wfs import WfsLayer
from shared.utm import utm32_to_wgs84_checked

LAYER = WfsLayer("https://geoservice.norderstedt.de/geoserver/ows", "vek:vw_GIS_Baum", timeout=300)
SOURCE_SRS = "EPSG:25832"
PROPERTIES = [
    "BaumID",
    "Baumart_bot",
    "Kategorie",
    "Staemme",
    "Stammumfang",
    "Stammdurchmesser",
    "Kronendurchmesser",
    "Hoehe",
    "Baumstatus",
    "geom",
]
ID_PREFIX = "norderstedt-"

ACTIVE = "aktiv"
FELLED = "gefällt"
PRIVATE = "Privatbäume"

# A UTM 32N point anywhere near Norderstedt, tens of kilometres wider.
EASTING_RANGE = (500_000.0, 620_000.0)
NORTHING_RANGE = (5_900_000.0, 6_010_000.0)

# `'Paul's Scarlet'`: an apostrophe inside the cultivar.
_QUOTED = re.compile(r"'((?:[^']|'s\b)*)'")


def parse_species(value) -> tuple[str | None, str | None]:
    """The name and its quoted cultivar, apart."""
    if value is None:
        return None, None
    text = " ".join(str(value).replace("‘", "'").replace("’", "'").split())
    if not text:
        return None, None
    quoted = _QUOTED.search(text)
    if quoted:
        cultivar = " ".join(quoted.group(1).split()) or None
        return text[: quoted.start()].strip() or None, cultivar
    return text, None


def positive(value) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if number > 0 else None


def parse_dbh(diameter_cm, circumference_cm) -> float | None:
    diameter = positive(diameter_cm)
    if diameter is not None:
        return cm_to_inches(diameter)
    circumference = positive(circumference_cm)
    if circumference is not None:
        return circumference_cm_to_dbh_inches(circumference)
    return None


def make_transform(counts: dict[str, int]):
    def transform(features: list[dict]) -> pa.Table:
        cols: dict[str, list] = {
            k: [] for k in ("tree_id", "species", "cultivar", "latitude", "longitude",
                            "diameter_at_breast_height", "height_m", "crown_width_m", "stem_count")
        }
        for feature in features:
            props = feature.get("properties") or {}
            status = props.get("Baumstatus")
            if status == FELLED:
                counts["felled"] += 1
                continue
            if status != ACTIVE:
                raise RuntimeError(f"Norderstedt WFS: unknown Baumstatus {status!r}")
            if props.get("Kategorie") == PRIVATE:
                counts["private"] += 1
                continue
            key = props.get("BaumID")
            geometry = feature.get("geometry") or {}
            coords = geometry.get("coordinates") or []
            if key is None:
                counts["no_id"] += 1
                continue
            if geometry.get("type") != "Point" or len(coords) < 2:
                counts["no_point"] += 1
                continue
            lat, lon = utm32_to_wgs84_checked(
                float(coords[0]), float(coords[1]),
                easting_range=EASTING_RANGE, northing_range=NORTHING_RANGE, label="Norderstedt",
            )
            species, cultivar = parse_species(props.get("Baumart_bot"))
            cols["tree_id"].append(f"{ID_PREFIX}{int(key)}")
            cols["species"].append(species)
            cols["cultivar"].append(cultivar)
            cols["latitude"].append(lat)
            cols["longitude"].append(lon)
            cols["diameter_at_breast_height"].append(
                parse_dbh(props.get("Stammdurchmesser"), props.get("Stammumfang"))
            )
            cols["height_m"].append(positive(props.get("Hoehe")))
            cols["crown_width_m"].append(positive(props.get("Kronendurchmesser")))
            cols["stem_count"].append(stem_count(props.get("Staemme")))
        n = len(cols["tree_id"])
        return pa.table(
            {
                "tree_id": pa.array(cols["tree_id"], type=pa.string()),
                "city": pa.array(["DENOR"] * n, type=pa.string()),
                "species": pa.array(cols["species"], type=pa.string()),
                "cultivar": pa.array(cols["cultivar"], type=pa.string()),
                "plant_date": pa.nulls(n, type=pa.date32()),
                "latitude": pa.array(cols["latitude"], type=pa.float64()),
                "longitude": pa.array(cols["longitude"], type=pa.float64()),
                "diameter_at_breast_height": pa.array(cols["diameter_at_breast_height"], type=pa.float64()),
                "height_m": pa.array(cols["height_m"], type=pa.float64()),
                "crown_width_m": pa.array(cols["crown_width_m"], type=pa.float64()),
                "stem_count": pa.array(cols["stem_count"], type=pa.int32()),
            }
        )

    return transform


def iter_feature_chunks():
    """The whole view in one request, checked complete.

    Paging fails on this server: any `startIndex` past 30,000 (sorted or
    not) ends the JSON half way with a SQL Server exception from the view's
    `geometry::Point` constructor, so offset paging cannot reach the last
    rows.  One unpaged request returns every row (40,910, ~17 MB with these
    properties), and GeoServer's own count says whether it did: a response
    short of `numberMatched` raises rather than publish a truncated city.
    """
    payload = get_json_with_retry(
        LAYER.base_url,
        params=LAYER.params(srsName=SOURCE_SRS, propertyName=",".join(PROPERTIES)),
        timeout=LAYER.timeout,
    )
    features = payload.get("features") or []
    matched = payload.get("numberMatched")
    if not isinstance(matched, int) or len(features) != matched:
        raise RuntimeError(
            f"Norderstedt WFS: {len(features)} features returned of {matched!r} matched; "
            "the server truncated the response"
        )
    yield features


def tree_info() -> pa.Table:
    counts = {"felled": 0, "private": 0, "no_id": 0, "no_point": 0}
    table = stream_to_table(iter_feature_chunks(), make_transform(counts), label="Norderstedt OpenData")
    print(
        f"Norderstedt OpenData: dropped {counts['felled']} felled, {counts['private']} private, "
        f"{counts['no_id']} with no BaumID and {counts['no_point']} with no point, "
        f"leaving {table.num_rows}",
        file=sys.stderr,
    )
    table = validate_coordinates(table, city="Norderstedt", city_code="DENOR")
    table = enforce_tree_schema(table, city="Norderstedt", data_source="NORDERSTEDT_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
