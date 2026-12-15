#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Almelo's municipal trees: `Bomen_Almelo`.

Source: the gemeente's hosted layer of that name (ArcGIS Online item
ab0ec123387942f4bd94b4ea8cf8f75d), licence CC0.  42,187 rows on 2026-12-13.

**The register number is not published**, and `OBJECTID` is 1..N of a layer
that is reloaded whole, so the key is the position (`almelo-{lon}_{lat}`); 58
points hold two rows each, resolved by `drop_stacked_coordinates`.

**Species comes from `Soortnaam`, a Dutch name**, through
`shared/species/dutch.py`; no scientific name is published.  All 250 values
resolve, and 4,309 rows have none and publish as Unknown.  A name the table
does not know is counted, and the run refuses above 1%.

**`Stamdiameterklasse` is a trunk-diameter class in centimetres** (`< 20 cm.`
... `125 tot 150 cm.`), published as its midpoint.  `Boomhoogte` is a height
band and is not published; there is no planting year.

**Dropped**: `Type` `Stobbe` (a stump, 156).
"""

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import ClassReader, Register, Tree, publish
from shared.platforms.arcgis import FeatureLayer
from shared.species.dutch import species_from_dutch_name

LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/2FmtZGxkWSsSDBQm/arcgis/rest/services/"
    "Bomen_Almelo/FeatureServer/0",
    timeout=180,
)
MAX_UNRESOLVED = 0.01

DIAMETER = ClassReader("Stamdiameterklasse")


class Names:
    """Counts the Dutch names the table does not know, and refuses above 1%."""

    def __init__(self) -> None:
        self.read = 0
        self.unresolved: Counter[str] = Counter()

    def __call__(self, value: str | None) -> tuple[str | None, str | None]:
        self.read += 1
        species, cultivar = species_from_dutch_name(value)
        if species is None and (value or "").strip():
            self.unresolved[value.strip()] += 1
        return species, cultivar

    def check(self, city: str) -> None:
        count = sum(self.unresolved.values())
        if count:
            print(f"{city}: {count} row(s) with a name shared/species/dutch.py lacks: "
                  f"{self.unresolved.most_common(20)}", file=sys.stderr)
        if count > MAX_UNRESOLVED * max(self.read, 1):
            raise RuntimeError(f"{city}: {count} of {self.read} tree names are unresolved")


NAMES = Names()


def read(row: dict, register: Register) -> Tree | None:
    if row["Type"] == "Stobbe":
        return register.drop("stump")
    species, cultivar = NAMES(row["Soortnaam"])
    return Tree(number=None, species=species, cultivar=cultivar, dbh_cm=DIAMETER(row["Stamdiameterklasse"]))


if __name__ == "__main__":
    publish(
        read, city="Almelo", city_code="NLALM", data_source="ALMELO_OPENDATA", prefix="almelo",
        layer=LAYER, classes=(DIAMETER, NAMES), placed_ids=True,
        fields="OBJECTID,Soortnaam,Type,Stamdiameterklasse",
    )
