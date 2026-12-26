#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Würzburg's tree register (Baumkataster), from the city's OpenDataSoft portal.

Source: dataset `baumkataster_stadt_wuerzburg` on wuerzburg.opendatasoft.com
(catalogued on open.bydata and GovData as "Baumkataster der Stadt
Würzburg"), published by the Stadt Würzburg, Fachabteilung Gartenamt, under
Datenlizenz Deutschland – Namensnennung – Version 2.0.  Over 40,000 trees on
public ground: streets, parks, cemeteries, schools; **43,311 rows** when this
was written.  The bulk parquet export returns the whole layer (~1.3 MB); the
records API caps its offset at 10,000 and is not used.

**Keyed on `source_id`**, the register's tree number: a bare number for a
street tree (`58911`) or a prefix and a number for the other holdings
(`Wf1447`, `Bg003`, `ND...` natural monuments, ...).  43,309 distinct values
over the 43,311 rows: two numbers name two different trees each (different
species, hundreds of metres apart), and all four rows are dropped with a
count, since neither tree can be told from the other by its id.  Published
as `wuerzburg-{source_id}` in lower case.

**Shrub areas are not trees.**  The `GF` rows (416, every one named
`Gehölzfläche`, "woody area") are planted beds recorded as a point and are
dropped.

**Species is `baumart_la`**, the Latin name cut at 30 characters, written
with the register's abbreviations, all expanded here:

* the epithet abbreviated: `exc.` / `ex.` excelsior, `dom.` domestica,
  `com.` communis, `plat.` platanoides, `chin.` chinensis, `laws.`
  lawsoniana; `spec.` a tree known to its genus; `i.S.` / `i. Sorten` ("in
  varieties") and `hybr.` the genus;
* an unquoted capitalised word after the name is the cultivar (`Ulmus Lobel`,
  `Fraxinus exc. Westhof's Glori`, kept as cut); a quoted one is taken from
  its quotes;
* the hybrid sign is a capital `X` (`Platanus X hispanica`) and is written
  `x`;
* `Kirschen` and `Pflaumen` (cherries and plums, the orchard trees) are
  `Prunus avium` and `Prunus domestica`.

`Unbekannt` (59) publishes as `Unknown`.  `baumart` is the German name and is
not mapped.

**Trunk.**  `stammumfan` is the trunk circumference in centimetres, converted
to a diameter; **`baumhoehe` the height in metres** (`height_m`) and
**`kronenbrei` the crown width in metres** (`crown_width_m`).  A 0 is
unrecorded and publishes as null.  There is no planting date and no stem
count.
"""

import re
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    circumference_cm_to_dbh_inches,
    download_parquet,
    enforce_tree_schema,
    parse_wkb_point,
    validate_coordinates,
)

DATASET = "baumkataster_stadt_wuerzburg"
FIELDS = ["source_id", "baumart_la", "stammumfan", "baumhoehe", "kronenbrei", "geo_punkt"]
SOURCE_URL = (
    f"https://wuerzburg.opendatasoft.com/api/explore/v2.1/catalog/datasets/{DATASET}/exports/parquet"
    f"?select={','.join(FIELDS)}&timezone=UTC"
)
ID_PREFIX = "wuerzburg-"

SHRUB_AREA = "gehölzfläche"

# The register's abbreviated epithets.  None: the name is the genus alone.
EPITHETS: dict[str, str | None] = {
    "exc.": "excelsior",
    "ex.": "excelsior",
    "dom.": "domestica",
    "com.": "communis",
    "plat.": "platanoides",
    "chin.": "chinensis",
    "laws.": "lawsoniana",
    "spec.": None,
    "i.s.": None,
    "i.": None,
    "hybr.": None,
}
# German orchard names standing where a genus would.
ORCHARD = {"kirschen": "Prunus avium", "pflaumen": "Prunus domestica"}
# Words that carry no cultivar after a genus-only abbreviation.
_FILLER = frozenset({"sorten"})

_QUOTES = str.maketrans({"‘": "'", "’": "'", "`": "'", "´": "'", "„": "'", "“": "'", "”": "'"})
# `'Paul's Scarlet'`: an apostrophe inside the cultivar.
_QUOTED = re.compile(r"'((?:[^']|'s\b)*)'")


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def parse_species(value) -> tuple[str | None, str | None]:
    """The Latin name and the cultivar, apart."""
    text = clean(value)
    if text is None:
        return None, None
    text = text.translate(_QUOTES)
    cultivar = None
    quoted = _QUOTED.search(text)
    if quoted:
        cultivar = clean(quoted.group(1))
        text = text[: quoted.start()].strip()
    words = text.split()
    if not words:
        return None, cultivar
    orchard = ORCHARD.get(words[0].lower())
    if orchard is not None:
        rest = [w for w in words[1:] if w.lower() not in EPITHETS and w.lower() not in _FILLER]
        return orchard, cultivar or (" ".join(rest) or None)
    genus, rest = words[0], words[1:]
    if rest and rest[0].lower() in EPITHETS:
        epithet = EPITHETS[rest[0].lower()]
        rest = [w for w in rest[1:] if w.lower() not in _FILLER]
        name = f"{genus} {epithet}" if epithet else genus
        if rest and rest[0] in ("X", "x") and len(rest) > 1:
            name, rest = f"{name} x {rest[1]}", rest[2:]
        return name, cultivar or (" ".join(rest) or None)
    if len(rest) >= 2 and rest[0] in ("X", "x"):
        name, rest = f"{genus} x {rest[1]}", rest[2:]
    elif rest and rest[0][:1].islower():
        name, rest = f"{genus} {rest[0]}", rest[1:]
    else:
        name = genus
    # What follows the name: a capitalised word starts the cultivar.
    if rest and rest[0][:1].isupper():
        return name, cultivar or " ".join(rest)
    if rest:
        name = f"{name} {' '.join(rest)}"
    return name, cultivar


def parse_id(value) -> str | None:
    text = clean(value)
    return f"{ID_PREFIX}{text.lower()}" if text else None


def positive(value) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if number > 0 else None


def transform(table: pa.Table) -> pa.Table:
    missing = set(FIELDS) - set(table.schema.names)
    if missing:
        raise RuntimeError(f"Würzburg ingest: export is missing field(s) {sorted(missing)}")

    rows = []
    dropped = {"shrub_area": 0, "no_id": 0, "no_point": 0}
    for key, name, circumference, height, crown, point in zip(
        *(table[f].to_pylist() for f in FIELDS)
    ):
        if (clean(name) or "").lower() == SHRUB_AREA:
            dropped["shrub_area"] += 1
            continue
        tid = parse_id(key)
        if tid is None:
            dropped["no_id"] += 1
            continue
        if point is None:
            dropped["no_point"] += 1
            continue
        lon, lat = parse_wkb_point(point)
        species, cultivar = parse_species(name)
        circ = positive(circumference)
        rows.append((
            tid, species, cultivar, lat, lon,
            circumference_cm_to_dbh_inches(circ) if circ else None,
            positive(height), positive(crown),
        ))

    seen: dict[str, int] = {}
    for row in rows:
        seen[row[0]] = seen.get(row[0], 0) + 1
    repeated = {k for k, n in seen.items() if n > 1}
    kept = [row for row in rows if row[0] not in repeated]
    print(
        f"Würzburg OpenData: {table.num_rows} rows; dropped {dropped['shrub_area']} shrub "
        f"area(s), {dropped['no_id']} with no id, {dropped['no_point']} with no point and "
        f"{len(rows) - len(kept)} sharing {len(repeated)} repeated id(s), leaving {len(kept)}",
        file=sys.stderr,
    )
    cols = list(zip(*kept)) if kept else [[] for _ in range(8)]
    n = len(kept)
    return pa.table(
        {
            "tree_id": pa.array(cols[0], type=pa.string()),
            "city": pa.array(["DEWUE"] * n, type=pa.string()),
            "species": pa.array(cols[1], type=pa.string()),
            "cultivar": pa.array(cols[2], type=pa.string()),
            "plant_date": pa.nulls(n, type=pa.date32()),
            "latitude": pa.array(cols[3], type=pa.float64()),
            "longitude": pa.array(cols[4], type=pa.float64()),
            "diameter_at_breast_height": pa.array(cols[5], type=pa.float64()),
            "height_m": pa.array(cols[6], type=pa.float64()),
            "crown_width_m": pa.array(cols[7], type=pa.float64()),
        }
    )


def tree_info() -> pa.Table:
    table = transform(pq.read_table(download_parquet(SOURCE_URL)))
    table = validate_coordinates(table, city="Würzburg", city_code="DEWUE")
    table = enforce_tree_schema(table, city="Würzburg", data_source="WUERZBURG_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
