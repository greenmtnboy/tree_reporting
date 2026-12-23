#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Dortmund's tree register (Baumkataster), from open-data.dortmund.de.

Source: OpenDataSoft dataset `baumkataster` on the city's portal
(https://open-data.dortmund.de/explore/dataset/baumkataster/), published by
Stadt Dortmund (Grünflächenamt, with the Vermessungs- und Katasteramt) under
Datenlizenz Deutschland – Zero – Version 2.0.  The register of the city's own
trees -- streets, parks, schools, cemeteries -- **155,592 rows** when this was
written, re-uploaded every night (`upload_am` is yesterday on every row).
The bulk parquet export returns the whole layer (~10 MB); the records API caps
its offset at 10,000 and is not used.

**Keyed on `id`** (`00008100:00096e91`): the register's object key, a fixed
prefix and a hex number.  Unique and non-null over the whole layer.  It is
not a row number: the 155,592 numbers are spread over a range of 4.6 million
(615,719 to 5,245,138), the gaps of a database that deletes and adds trees,
where a reload would number them 1..N.  Whether it survives the nightly
re-upload unchanged could not be checked on the day it was wired (one export
was read); the `@source_kept` guard is what notices a re-keying, which would
look like every tree vanishing and reappearing.  Published as
`dortmund-00008100-00096e91`, the colon swapped for a dash so the id stays
safe in a URL.

**Species is `art_botani`, the Latin name in capitals** (`ACER PLATANOIDES
'COLUMNARE'`), with some rows in mixed case (`Pinus nigra ssp. Austriaca`).
Written here in botanical case: the genus capitalised, the epithet in lower
case, the hybrid sign `x` kept, and the quoted cultivar title-cased
(`'Columnare'`).  The register's own habits handled here:

* the London plane is written as its three names in one value
  (`PLATANUS ACERIFOLIA, PLATANUS x HISPANICA, PLATANUS x HYBRIDA`, 7,159
  rows): the first name before a comma is the tree's, and the shared synonym
  map folds `Platanus acerifolia` into `Platanus x hispanica`;
* a parenthetical is an old name or a synonym (`MALUS SYLVESTRIS (COMMUNIS)`,
  `MALUS TORINGO (M. SIEBOLDII)`) and is dropped, as are the nursery marks
  `(R)` (registered) and `(S)` (plant variety right) after a cultivar;
* Resista is a trade series of elm cultivars, not an epithet
  (`ULMUS RESISTA (R) 'NEW HORIZON'` is `Ulmus 'New Horizon'`);
* `SPEC.` is "some species of the genus" (`ACER SPEC.`, 6,019 rows), which
  the shared hygiene reads as the genus.

`UNBEKANNT` (677) and `kein` ("none", 51) publish as `Unknown`, as do rows
with no name.  `art_deutsc` is the German common name and is not mapped.  The
register records no empty sites and no status column.

**Trunk.**  `stammdurch` is the trunk diameter in whole centimetres (median
39), and `stammumfan` the circumference in centimetres; where both are
recorded they agree (circumference / diameter has median 3.1416).  The
diameter is read, and the circumference only where the diameter is 0; 0 in
either is "not recorded" (26,858 rows have no diameter, 26,801 neither), and
those publish with no trunk.  There is no stem count.

**`baumhoehe` is the tree's height in metres** (91,563 rows recorded) and is
published as `height_m`; **`kronendurc` the crown diameter in metres**
(89,955), published as `crown_width_m`.  A 0 in either is unrecorded, which
the shared guards null.

**`pflanzjahr` is the planting year** as text, on 74,724 rows, published as
January 1 of the year.  The register says the planting years were partly
carried over from older records, and the round years (1970, 1980, 1990,
2000) stand out as estimates; they are published as the register states
them.  `standalter`, the age, is derived from it and not read.

A numeric column that stops parsing on more than 1% of its non-blank values
refuses the build.
"""

import re
import sys
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    circumference_cm_to_dbh_inches,
    cm_to_inches,
    download_parquet,
    enforce_tree_schema,
    parse_plant_date_year,
    parse_wkb_point,
    validate_coordinates,
)

DATASET = "baumkataster"
FIELDS = [
    "id",
    "art_botani",
    "pflanzjahr",
    "stammdurch",
    "stammumfan",
    "kronendurc",
    "baumhoehe",
    "geo_point_2d",
]
SOURCE_URL = (
    f"https://open-data.dortmund.de/api/explore/v2.1/catalog/datasets/{DATASET}/exports/parquet"
    f"?select={','.join(FIELDS)}&timezone=UTC"
)
ID_PREFIX = "dortmund-"

# Above this share of unreadable non-blank planting years, the column has
# changed meaning and the build is refused.
MAX_UNREADABLE_SHARE = 0.01

# Values that name no taxon.  `unbekannt` is already a shared placeholder.
_UNNAMED = frozenset({"kein", "unbekannt"})

# `'PAUL'S SCARLET'`: an apostrophe inside the cultivar, not its closing quote.
_QUOTED = re.compile(r"'((?:[^']|'S\b)*)'", re.IGNORECASE)
_PARENTHETICAL = re.compile(r"\s*\([^)]*\)")
_RESISTA = re.compile(r"^(ULMUS)\s+RESISTA\b", re.IGNORECASE)


def _cultivar_case(text: str) -> str:
    """`'COLUMNARE'` -> `'Columnare'`; a cultivar in mixed case is left alone."""
    if text != text.upper():
        return text
    return " ".join(word.capitalize() for word in text.split())


def parse_species(value) -> tuple[str | None, str | None]:
    """The register's name in botanical case and its cultivar, apart.

    The cultivar is returned on its own (`Paul's Scarlet`), since an
    apostrophe inside a quoted one would close the shared parser's quote.
    (None, None) for an unnamed tree.
    """
    if value is None:
        return None, None
    text = " ".join(str(value).replace("’", "'").replace("‘", "'").split())
    if not text or text.lower() in _UNNAMED:
        return None, None
    # `PLATANUS ACERIFOLIA, PLATANUS x HISPANICA, ...`: the first name.
    text = text.split(",", 1)[0].strip()
    # Nursery marks and old names in parentheses.
    text = _PARENTHETICAL.sub("", text).strip()
    text = _RESISTA.sub(r"\1", text)
    cultivar = None
    quoted = _QUOTED.search(text)
    if quoted:
        cultivar = _cultivar_case(" ".join(quoted.group(1).split()))
        text = text[: quoted.start()].strip()
    words = text.split()
    if not words:
        return None, None
    name = " ".join([words[0].capitalize()] + [w.lower() for w in words[1:]])
    return name, cultivar or None


def parse_id(value) -> str | None:
    text = "".join(str(value or "").split())
    if not text:
        return None
    return ID_PREFIX + text.replace(":", "-")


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


class YearReader:
    """Reads the text planting years and counts the ones it could not."""

    def __init__(self) -> None:
        self.seen = 0
        self.unreadable: list[str] = []

    def read(self, value) -> date | None:
        text = str(value or "").strip()
        if not text:
            return None
        self.seen += 1
        try:
            year = int(text)
        except ValueError:
            self.unreadable.append(text)
            return None
        return parse_plant_date_year(year)

    def check(self) -> None:
        if self.seen and len(self.unreadable) / self.seen > MAX_UNREADABLE_SHARE:
            raise RuntimeError(
                f"Dortmund: {len(self.unreadable)} of {self.seen} planting years are not "
                f"years (e.g. {self.unreadable[:5]}); the column changed meaning"
            )
        if self.unreadable:
            print(
                f"Dortmund OpenData: {len(self.unreadable)} unreadable planting year(s) nulled",
                file=sys.stderr,
            )


def transform(table: pa.Table) -> pa.Table:
    missing = set(FIELDS) - set(table.schema.names)
    if missing:
        raise RuntimeError(f"Dortmund ingest: export is missing field(s) {sorted(missing)}")

    years = YearReader()
    tree_id: list[str] = []
    species: list[str | None] = []
    cultivar: list[str | None] = []
    plant_date: list[date | None] = []
    latitude: list[float | None] = []
    longitude: list[float | None] = []
    dbh: list[float | None] = []
    crown: list[float | None] = []
    height: list[float | None] = []
    no_id = 0

    for key, name, planted, diameter, circumference, crown_m, height_m, point in zip(
        *(table[f].to_pylist() for f in FIELDS)
    ):
        tid = parse_id(key)
        if tid is None:
            no_id += 1
            continue
        lon, lat = parse_wkb_point(point)
        tree_id.append(tid)
        name, selection = parse_species(name)
        species.append(name)
        cultivar.append(selection)
        plant_date.append(years.read(planted))
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(parse_dbh(diameter, circumference))
        crown.append(positive(crown_m))
        height.append(positive(height_m))

    years.check()
    print(
        f"Dortmund OpenData: {table.num_rows} rows; dropped {no_id} with no id",
        file=sys.stderr,
    )
    return pa.table(
        {
            "tree_id": pa.array(tree_id, type=pa.string()),
            "city": pa.array(["DEDTM"] * len(tree_id), type=pa.string()),
            "species": pa.array(species, type=pa.string()),
            "cultivar": pa.array(cultivar, type=pa.string()),
            "plant_date": pa.array(plant_date, type=pa.date32()),
            "latitude": pa.array(latitude, type=pa.float64()),
            "longitude": pa.array(longitude, type=pa.float64()),
            "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
            "crown_width_m": pa.array(crown, type=pa.float64()),
            "height_m": pa.array(height, type=pa.float64()),
        }
    )


def tree_info() -> pa.Table:
    table = transform(pq.read_table(download_parquet(SOURCE_URL)))
    table = validate_coordinates(table, city="Dortmund", city_code="DEDTM")
    table = enforce_tree_schema(table, city="Dortmund", data_source="DORTMUND_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
