#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Pune's 2019 tree census, from a staged copy of OpenCity's release.

Source: https://data.opencity.in/dataset/pune-tree-census-2019 (Pune Municipal
Corporation, via OpenCity; public domain), 17 CSV parts and 4,009,623 trees.

**Never read from the portal.**  data.opencity.in answers scripts with a
browser challenge, so a person downloads the parts and
`tools/stage_pune_census.py` publishes them as
`staging/inpnq_census_staging.parquet`; this file and the freshness probe read
only that object.

Field mapping:
  id             -> tree_id (prefixed "inpnq-"); `saar_uid`, the survey's own
                    number, is on two different trees 141 times
  botanical_name -> species (a binomial with its authority, which is cut off)
  girth_cm       -> diameter_at_breast_height (a circumference; over pi, inches)
  height_m       -> height_m (whole metres, 2 to 25, never blank)
  canopy_dia_m   -> crown_width_m (whole metres; 0, on 38,161 trees, is null)
  geom           -> longitude, latitude (WGS84)

`condition = Dead` (40,890) is a standing dead tree and stays, as in every
other city.  A tree with no botanical name is `Dead` where its common name says
so and Unknown otherwise (`Unidentified`, `Mixed Tree Growth`).

The census is of 2019, and its sizes are that year's.  It has no planting date.
"""

import io
import math
import re
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (  # noqa: E402
    enforce_tree_schema,
    get_with_retry,
    normalize_species,
    staging_url,
    validate_coordinates,
)

STAGED = "inpnq_census_staging.parquet"
CM_GIRTH_PER_INCH_DBH = math.pi * 2.54


# The genus and epithet of a census name, without its authority or its variety.
# The authorities are typed loosely enough to spoil a shared parse: the 732,010
# `Leucaena leucocephala (Lamk.)De.wit.` came out as the bare genus, and
# `O'Brien` and `L'Herrit ex Vent` as cultivars.
BINOMIAL = re.compile(r"^([A-Z][a-z]+) (x )?([A-Za-z][a-z-]+)")


def species_of(botanical: str | None, common: str | None) -> str:
    if botanical and botanical != "N/A":
        name = BINOMIAL.match(" ".join(botanical.split()))
        if name is None:
            raise RuntimeError(f"Pune census: {botanical!r} does not start with a binomial")
        genus, cross, epithet = name.groups()
        return normalize_species(f"{genus} {cross or ''}{epithet.lower()}") or "Unknown"
    return "Dead" if common == "Dead" else "Unknown"


def _species(census: pa.Table) -> pa.Array:
    """`species_of` once per distinct pair of names: 400 of them on 4M rows."""
    pair = pc.binary_join_element_wise(
        pc.fill_null(census["botanical_name"], ""), pc.fill_null(census["common_name"], ""), "\t"
    ).combine_chunks().dictionary_encode()
    names = [species_of(*(part or None for part in value.split("\t"))) for value in pair.dictionary.to_pylist()]
    return pc.take(pa.array(names, pa.string()), pair.indices)


def build_table(census: pa.Table) -> pa.Table:
    """The staged census in the tree schema."""
    n = census.num_rows
    canopy = census["canopy_dia_m"]
    return pa.table({
        "tree_id": pc.binary_join_element_wise("inpnq", census["id"].cast(pa.string()), "-"),
        "city": pa.repeat("INPNQ", n),
        "species": _species(census),
        "plant_date": pa.nulls(n, pa.date32()),
        "latitude": census["latitude"],
        "longitude": census["longitude"],
        "diameter_at_breast_height": pc.divide(census["girth_cm"], CM_GIRTH_PER_INCH_DBH),
        "crown_width_m": pc.if_else(pc.greater(canopy, 0), canopy, pa.scalar(None, pa.float64())),
        "height_m": census["height_m"],
    })


def tree_info() -> pa.Table:
    body = get_with_retry(staging_url(STAGED), timeout=600).content
    table = build_table(pq.read_table(io.BytesIO(body)))
    table = validate_coordinates(table, city="Pune", city_code="INPNQ")
    return enforce_tree_schema(table, city="Pune", data_source="PUNE_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
