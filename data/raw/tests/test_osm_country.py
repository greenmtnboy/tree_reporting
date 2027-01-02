"""A country staged whole (shared.osm.OSM_COUNTRY_EXTRACTS): one file's trees,
each given to the city it stands in."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))

from shared import osm  # noqa: E402
from shared.boundary import city_boundary  # noqa: E402
from shared.ingest import in_city_territory  # noqa: E402

AMSTERDAM, AMSTELVEEN = (52.3731, 4.8926), (52.3030, 4.8600)
NORTH_SEA = (52.5000, 3.5000)


def nodes(*rows):
    """A reader that serves *rows* of (id, (lat, lon), tags) as the country's file."""

    def read(con, _country):
        con.execute("CREATE TABLE nodes (id BIGINT, lat DOUBLE, lon DOUBLE, tags MAP(VARCHAR, VARCHAR))")
        for node, (lat, lon), tags in rows:
            con.execute("INSERT INTO nodes VALUES (?, ?, ?, ?)", [node, lat, lon, {"natural": "tree", **tags}])

    return read


def test_each_tree_is_in_the_city_it_stands_in():
    table = osm.stage_country_rows("NL", nodes(
        (2, AMSTELVEEN, {"species": "Tilia cordata", "circumference": "1.2"}),
        (1, AMSTERDAM, {"species": "Ulmus minor"}),
        (3, NORTH_SEA, {}),
    ))
    rows = {r["tree_id"]: (r["city"], r["data_source"], r["species"]) for r in table.to_pylist()}
    assert rows == {
        "osm-1": ("NLAMS", "OSM_NLAMS", "Ulmus minor"),
        "osm-2": ("NLAMV", "OSM_NLAMV", "Tilia cordata"),
    }


def test_the_rows_are_what_the_city_extract_makes():
    """The same columns and values, so a city reads either."""
    tags = {"species": "Ulmus minor", "circumference": "120 cm", "start_date": "1950", "ref": "A1"}
    country = osm.stage_country_rows("NL", nodes((7, AMSTERDAM, tags)))
    element = {"id": 7, "lat": AMSTERDAM[0], "lon": AMSTERDAM[1], "tags": tags}
    city = osm.build_table([element], "NLAMS", "Amsterdam")
    assert country.schema == city.schema
    assert country.to_pylist() == city.to_pylist()


def test_neighbours_never_share_a_tree():
    """A point on the line two polygons share is one city's, never both's."""
    line = [(lat, lon) for lon, lat in city_boundary("NLAMV").rings[0]][::10]
    table = osm.stage_country_rows("NL", nodes(*((n, point, {}) for n, point in enumerate(line))))
    ids = table["tree_id"].to_pylist()
    assert ids and len(ids) == len(set(ids))


def test_an_empty_file_is_refused():
    with pytest.raises(RuntimeError, match="no natural=tree node"):
        osm.stage_country_rows("NL", nodes())


def test_a_city_in_it_has_no_extract_of_its_own():
    with pytest.raises(ValueError, match="osm_extract.py NL"):
        osm.extract_city("NLAMS")
    assert osm.staging_name("NLAMS") == osm.staging_name("NL") == "nl_osm_staging.parquet"
    assert osm.staging_name("USSFO") == "ussfo_osm_staging.parquet"
    assert in_city_territory("NLAMS", *AMSTERDAM)
