#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy", "pytest"]
# ///

"""Tests for shared/ingest.py helper module.

Run with:
    pytest data/raw/tests/test_ingest_shared.py
or standalone:
    uv run data/raw/tests/test_ingest_shared.py
"""

import io
import struct
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pyarrow as pa
import pytest

# Allow import from data/raw/
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.ingest import (
    PORTAL_UNAVAILABLE_TIMESTAMP,
    TREE_COLUMN_TYPES,
    TREE_NAME_MAX_REPEATS,
    UpstreamUnavailable,
    circumference_cm_to_dbh_inches,
    cm_to_inches,
    emit_freshness,
    enforce_tree_schema,
    report_species_cleanup,
    get_json_with_retry,
    response_json,
    make_point_wkt,
    normalize_species,
    normalize_species_parts,
    parse_plant_date_year,
    parse_wkb_point,
    rd_centroid,
    rd_to_wgs84,
    UNKNOWN_SPECIES,
    sanitize_species,
    form_sentinel_for,
    is_not_a_tree,
    DEAD_SPECIES,
    SPECIES_SENTINELS,
    PALM_SPECIES,
    SHRUB_SPECIES,
    CACTUS_SPECIES,
    validate_coordinates,
)


# ---------------------------------------------------------------------------
# normalize_species
# ---------------------------------------------------------------------------

class TestNormalizeSpecies:
    def test_none(self):
        assert normalize_species(None) is None

    def test_empty_string(self):
        assert normalize_species("") is None

    def test_whitespace_only(self):
        assert normalize_species("   ") is None

    def test_single_word(self):
        assert normalize_species("quercus") == "Quercus"

    def test_binomial(self):
        assert normalize_species("platanus x hispanica") == "Platanus x hispanica"

    def test_binomial_already_mixed_case(self):
        assert normalize_species("PLATANUS X HISPANICA") == "Platanus x hispanica"

    def test_strip_double_colon_suffix(self):
        assert normalize_species("Platanus x hispanica :: London Plane") == "Platanus x hispanica"

    def test_strip_dash_suffix(self):
        assert normalize_species("Quercus robur - English Oak") == "Quercus robur"

    def test_strip_double_colon_no_space(self):
        # Suffix starts right after "::" with no leading space — split still strips
        result = normalize_species("Acer platanoides::Norway Maple")
        assert result == "Acer platanoides"

    def test_mixed_case_binomial(self):
        assert normalize_species("ACER PLATANOIDES") == "Acer platanoides"

    def test_preserves_cultivar_in_name(self):
        # We don't strip cultivar notation — that's left to individual scripts
        result = normalize_species("Betula pendula 'youngii'")
        assert result == "Betula pendula 'youngii'"


# ---------------------------------------------------------------------------
# sanitize_species
# ---------------------------------------------------------------------------

class TestSanitizeSpecies:
    """The `species` value is the join key into the enrichment table, so the
    question this answers is not "how is it spelled" but "is it a taxon at
    all".  Anything that is not becomes null."""

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Acer platanoides", "Acer platanoides"),
            ("Acer", "Acer"),                       # genus alone is a real answer
            ("quercus ROBUR", "Quercus robur"),
            ("Quercus robur - English Oak", "Quercus robur"),
            ("Platanus x hispanica :: London Plane", "Platanus x hispanica"),
        ],
    )
    def test_keeps_scientific_names(self, raw, expected):
        assert sanitize_species(raw) == expected

    @pytest.mark.parametrize(
        "raw,expected",
        [
            # Both spellings are recognised; only ASCII is emitted.  The same
            # taxon under two spellings was two rows in the enrichment table,
            # two LLM calls and two entries in every species rollup.
            ("Platanus x hispanica", "Platanus x hispanica"),
            ("Citrus × limon", "Citrus x limon"),
            ("Tilia × euchlora", "Tilia x euchlora"),
            ("Quercus × kewensis", "Quercus x kewensis"),
            # A leading mark is the first word, so it takes the capital that
            # normalize_species gives one.
            ("X amelasorbus jackii", "X amelasorbus jackii"),   # nothogenus
            ("× chitalpa tashkentensis", "X chitalpa tashkentensis"),
        ],
    )
    def test_canonicalises_the_hybrid_mark(self, raw, expected):
        assert sanitize_species(raw) == expected

    def test_both_spellings_collapse_onto_one_key(self):
        """The point of the change: one taxon, one row, one enrichment call."""
        assert sanitize_species("Alnus × spaethii") == sanitize_species("Alnus x spaethii")

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Gleditsia triacanthos var. inermis", "Gleditsia triacanthos"),
            ("Rhododendron degronianum ssp. yakushimanum", "Rhododendron degronianum"),
            ("Lonicera chrysantha forma villosa", "Lonicera chrysantha"),
            ("Viburnum cf. corylifolium", "Viburnum"),
            ("Fagus spp", "Fagus"),
            ("Tilia spec.", "Tilia"),
        ],
    )
    def test_truncates_to_species_rank(self, raw, expected):
        assert sanitize_species(raw) == expected

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Prunus serrulata 'kwanzan'", "Prunus serrulata"),
            # The note trailing a cultivar goes with it, rather than being
            # mistaken for the epithet.
            ("Malus 'spring snow' high brnch", "Malus"),
            ("Arbutus 'marina'", "Arbutus"),
        ],
    )
    def test_drops_cultivars_and_trailing_notes(self, raw, expected):
        assert sanitize_species(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            # Inventory placeholders for an empty or unidentifiable site.
            "Vacant", "Vacant well", "Vacant/ok to replant", "Unknown",
            "Unknown tree", "Unbekannt", "Onbekend", "No identificado",
            "Other", "Dead tree", "Stump stump", "Empty pit/planting site",
            # OSM contributors free-type into the species tag.
            "Pin oak", "Red maple", "Serviceberry or dogwood?",
            "Gymnocladus dioicus espresso or amur maackia",
            # An abbreviated genus cannot be resolved to a real name.
            "Amel. laevis 'spring flurry'",
            # Numeric content is never part of a name.
            "Tree(s) 2",
            None, "", "   ",
        ],
    )
    def test_drops_non_taxa(self, raw):
        assert sanitize_species(raw) is None

    def test_common_name_rule_only_applies_to_the_epithet(self):
        """"Maple" as an epithet means a common name; as a genus it is real."""
        assert sanitize_species("Red maple") is None
        assert sanitize_species("Magnolia grandiflora") == "Magnolia grandiflora"
        assert sanitize_species("Catalpa speciosa") == "Catalpa speciosa"

    @pytest.mark.parametrize(
        "raw",
        [
            # A common name standing alone is genus-shaped and the structural
            # rules cannot see it; _NON_TAXON_REWRITES names them.
            "Oak", "Willow", "Cedar", "Redwood", "Eucalypt", "Greengage",
            # ...including the adjective half of one.
            "Red", "White", "Northern red", "Eastern white", "European horse",
            # ...and the same thing in the languages the wired cities publish
            # in.  Accents are stripped before the lookup.
            "Kastanie", "Kiefer", "Birke", "Néflier", "Süsskirsche",
            "Gewone esdoorn", "Pin maritime",
            # A specific epithet whose genus was lost upstream.  "Japonica" is
            # not a genus, but nothing about its shape says so.
            "Japonica", "Nigra", "Biloba", "Serrulata", "Negundo",
            # Cultivar and marketing names with no genus attached.
            "Tai haku", "Sunset boulevard", "James grieve", "Heaven scent",
            # Free text an inventory left in the species column.
            "Misc", "Mixed species", "Scheduled planting", "Uknown taxus",
        ],
    )
    def test_drops_values_that_name_no_genus(self, raw):
        assert sanitize_species(raw) is None

    def test_family_is_not_a_species_rank_name(self):
        """A family would otherwise be handed to the LLM as if it were a tree."""
        assert sanitize_species("Platanaceae") is None
        assert sanitize_species("Platanus") == "Platanus"

    @pytest.mark.parametrize(
        "raw,expected",
        [
            # A placeholder in epithet position says the source gave up on the
            # species -- but it did record the genus, which is a real answer.
            ("Acer unidentified", "Acer"),
            ("Quercus unidentified", "Quercus"),
            ("Ceanothus species", "Ceanothus"),
            ("Thuja type", "Thuja"),
            ("Malus spec", "Malus"),
            ("Yucca no", "Yucca"),
            # Same for a cultivar name that is not a Latin epithet.
            ("Callistemon king", "Callistemon"),
            ("Cydonia champion", "Cydonia"),
            ("Prunus tai", "Prunus"),
            # A mark with nothing after it is dangling, not a hybrid.
            ("Parkinsonia x", "Parkinsonia"),
        ],
    )
    def test_keeps_the_genus_when_only_the_epithet_is_junk(self, raw, expected):
        assert sanitize_species(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        ["X ambigua", "X media", "X soulangeana", "× acerifolia"],
    )
    def test_drops_a_hybrid_epithet_whose_genus_is_missing(self, raw):
        """A nothogenus name is still genus + epithet.

        With one token after the mark, the genus is what went missing: these
        are `Genus × epithet` values that lost their genus upstream, and
        reading them as a nothogenus would invent one.
        """
        assert sanitize_species(raw) is None

    def test_a_real_nothogenus_still_survives(self):
        assert sanitize_species("X amelasorbus jackii") == "X amelasorbus jackii"
        assert sanitize_species("× chitalpa tashkentensis") == "X chitalpa tashkentensis"

    def test_accents_are_stripped_from_a_latin_name(self):
        """A scientific name is ASCII; an accent means a typo or a common name.

        Stripping first lets one rule cover both -- "Mālus" is the real genus
        misspelled, "Néflier" is French for medlar.
        """
        assert sanitize_species("Mālus") == "Malus"
        assert sanitize_species("Néflier") is None

    def test_a_misspelled_binomial_is_left_for_enrichment(self):
        """Badly typed is not the same as not a taxon.

        Dropping these to Unknown would lose a tree we can identify; the
        enrichment step resolves the spelling.
        """
        assert sanitize_species("Crataegus monogna") == "Crataegus monogna"
        assert sanitize_species("Sequioa sempervirens") == "Sequioa sempervirens"

    def test_a_hyphenated_epithet_survives(self):
        """A hyphen is legal in a specific epithet, and several are street trees.

        `str.isalpha()` rejected every one, so each collapsed onto its bare
        genus and silently merged with every other species in it -- cockspur
        hawthorn became an undifferentiated `Crataegus`.
        """
        assert sanitize_species("Crataegus crus-galli") == "Crataegus crus-galli"
        assert sanitize_species("Vaccinium vitis-idaea") == "Vaccinium vitis-idaea"
        assert sanitize_species("Coix lacryma-jobi") == "Coix lacryma-jobi"

    def test_a_hyphen_does_not_admit_a_cultivar_code(self):
        """One internal hyphen with letters on both sides, and no more."""
        assert sanitize_species("Ulmus parvifolia 'Emer-II'") == "Ulmus parvifolia"
        assert sanitize_species("Acer rubrum jfs-ks-x") == "Acer rubrum"
        assert sanitize_species("Acer rubrum -galli") == "Acer rubrum"

    def test_a_digit_in_the_cultivar_does_not_lose_the_binomial(self):
        """The digit check asks only what is left after the cultivar comes off.

        It used to run on the whole value, so whether a real name survived came
        down to whether its nurseryman's cultivar code happened to contain a
        number -- 'Caddo' lived and 'JFS-Caddo2' was dropped entirely.
        """
        assert sanitize_species("Acer saccharum 'Caddo'") == "Acer saccharum"
        assert sanitize_species("Acer saccharum 'JFS-Caddo2'") == "Acer saccharum"
        assert sanitize_species("Ulmus parvifolia 'Emer II'") == "Ulmus parvifolia"

    def test_a_digit_outside_a_cultivar_is_still_not_a_taxon(self):
        assert sanitize_species("Quercus 2") is None
        assert sanitize_species("Site 1234") is None

    def test_free_typed_uncertainty_is_still_rejected(self):
        """The " or " check has to stay ahead of the cultivar truncation."""
        assert sanitize_species("Serviceberry or dogwood?") is None
        assert sanitize_species("Pin oak?") is None


# ---------------------------------------------------------------------------
# normalize_species_parts
# ---------------------------------------------------------------------------

class TestNormalizeSpeciesParts:
    def test_none_genus(self):
        assert normalize_species_parts(None, "robur") is None

    def test_empty_genus(self):
        assert normalize_species_parts("", "robur") is None

    def test_none_epithet(self):
        assert normalize_species_parts("Quercus", None) == "Quercus"

    def test_empty_epithet(self):
        assert normalize_species_parts("Quercus", "") == "Quercus"

    def test_both_present(self):
        assert normalize_species_parts("Platanus", "hispanica") == "Platanus hispanica"

    def test_uppercase_genus(self):
        assert normalize_species_parts("PLATANUS", "HISPANICA") == "Platanus hispanica"

    def test_whitespace_stripping(self):
        assert normalize_species_parts("  Acer  ", "  platanoides  ") == "Acer platanoides"


# ---------------------------------------------------------------------------
# parse_wkb_point
# ---------------------------------------------------------------------------

def _make_wkb_point(lon: float, lat: float) -> bytes:
    """Build a little-endian WKB Point blob."""
    return struct.pack("<BIdd", 1, 1, lon, lat)


class TestParseWkbPoint:
    def test_valid_little_endian(self):
        lon, lat = 4.9, 52.37
        wkb = _make_wkb_point(lon, lat)
        result_lon, result_lat = parse_wkb_point(wkb)
        assert abs(result_lon - lon) < 1e-9
        assert abs(result_lat - lat) < 1e-9

    def test_none_returns_none(self):
        lon, lat = parse_wkb_point(None)
        assert lon is None
        assert lat is None

    def test_too_short_returns_none(self):
        # 20 bytes is one short of the minimum 21
        lon, lat = parse_wkb_point(b"\x01" * 20)
        assert lon is None
        assert lat is None

    def test_empty_bytes_returns_none(self):
        lon, lat = parse_wkb_point(b"")
        assert lon is None
        assert lat is None

    def test_big_endian(self):
        # byte 0 = 0 → big-endian
        lon_val, lat_val = -0.1276, 51.5074
        wkb = struct.pack(">BIdd", 0, 1, lon_val, lat_val)
        result_lon, result_lat = parse_wkb_point(wkb)
        assert abs(result_lon - lon_val) < 1e-9
        assert abs(result_lat - lat_val) < 1e-9


# ---------------------------------------------------------------------------
# make_point_wkt
# ---------------------------------------------------------------------------

class TestMakePointWkt:
    def test_both_present(self):
        assert make_point_wkt(4.9, 52.37) == "POINT(4.9 52.37)"

    def test_lon_none(self):
        assert make_point_wkt(None, 52.37) is None

    def test_lat_none(self):
        assert make_point_wkt(4.9, None) is None

    def test_both_none(self):
        assert make_point_wkt(None, None) is None


# ---------------------------------------------------------------------------
# rd_to_wgs84
# ---------------------------------------------------------------------------

class TestRdToWgs84:
    def test_amsterdam_city_center(self):
        # Amsterdam city centre in RD New is approximately (121000, 487000)
        # Expected WGS84: ~52.37°N, 4.90°E
        lat, lon = rd_to_wgs84(121000, 487000)
        assert 52.30 < lat < 52.45, f"lat={lat} out of expected range"
        assert 4.80 < lon < 5.00, f"lon={lon} out of expected range"

    def test_reference_point(self):
        # The polynomial is defined around (155000, 463000) → (52.155..., 5.387...)
        lat, lon = rd_to_wgs84(155000, 463000)
        assert abs(lat - 52.15517440) < 0.01
        assert abs(lon - 5.38720621) < 0.01


# ---------------------------------------------------------------------------
# rd_centroid
# ---------------------------------------------------------------------------

class TestRdCentroid:
    def test_simple_square(self):
        # A square with corners at (0,0), (4,0), (4,4), (0,4)
        ring = [(0, 0), (4, 0), (4, 4), (0, 4)]
        cx, cy = rd_centroid(ring)
        assert cx == pytest.approx(2.0)
        assert cy == pytest.approx(2.0)

    def test_single_point(self):
        ring = [(100000, 450000)]
        cx, cy = rd_centroid(ring)
        assert cx == 100000
        assert cy == 450000


# ---------------------------------------------------------------------------
# parse_plant_date_year
# ---------------------------------------------------------------------------

class TestParsePlantDateYear:
    def test_valid_int(self):
        assert parse_plant_date_year(2010) == date(2010, 1, 1)

    def test_valid_string(self):
        assert parse_plant_date_year("1985") == date(1985, 1, 1)

    def test_zero(self):
        assert parse_plant_date_year(0) is None

    def test_none(self):
        assert parse_plant_date_year(None) is None

    def test_negative(self):
        assert parse_plant_date_year(-5) is None

    def test_out_of_range_high(self):
        assert parse_plant_date_year(2200) is None

    def test_boundary_2100(self):
        assert parse_plant_date_year(2100) == date(2100, 1, 1)

    def test_non_numeric_string(self):
        assert parse_plant_date_year("not-a-year") is None

    def test_float_string(self):
        # int("1990.0") raises ValueError, so None
        assert parse_plant_date_year("1990.0") is None


# ---------------------------------------------------------------------------
# circumference_cm_to_dbh_inches
# ---------------------------------------------------------------------------

class TestCircumferenceCmToDbhInches:
    def test_known_value(self):
        import math
        circ_cm = 100.0
        expected = circ_cm / (math.pi * 2.54)
        assert circumference_cm_to_dbh_inches(circ_cm) == pytest.approx(expected)

    def test_zero(self):
        assert circumference_cm_to_dbh_inches(0) is None

    def test_none(self):
        assert circumference_cm_to_dbh_inches(None) is None

    def test_string_number(self):
        import math
        result = circumference_cm_to_dbh_inches("50")
        assert result == pytest.approx(50 / (math.pi * 2.54))


# ---------------------------------------------------------------------------
# cm_to_inches
# ---------------------------------------------------------------------------

class TestCmToInches:
    def test_known_value(self):
        assert cm_to_inches(25.4) == pytest.approx(10.0)

    def test_none(self):
        assert cm_to_inches(None) is None

    def test_zero(self):
        assert cm_to_inches(0) == pytest.approx(0.0)

    def test_string_number(self):
        assert cm_to_inches("2.54") == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# validate_coordinates
# ---------------------------------------------------------------------------

class TestValidateCoordinates:
    def _good_table(self, n: int = 10) -> pa.Table:
        return pa.table({
            "latitude": pa.array([52.37] * n, type=pa.float64()),
            "longitude": pa.array([4.90] * n, type=pa.float64()),
        })

    def test_passes_with_good_table(self):
        # Should not raise
        validate_coordinates(self._good_table())

    def test_fails_on_zero_rows(self):
        table = pa.table({
            "latitude": pa.array([], type=pa.float64()),
            "longitude": pa.array([], type=pa.float64()),
        })
        with pytest.raises(ValueError, match="0 rows"):
            validate_coordinates(table, city="Test")

    def test_fails_on_high_null_pct(self):
        # 5 out of 10 rows null → 50% > default 10% threshold
        lats = [52.37] * 5 + [None] * 5
        lons = [4.90] * 5 + [None] * 5
        table = pa.table({
            "latitude": pa.array(lats, type=pa.float64()),
            "longitude": pa.array(lons, type=pa.float64()),
        })
        with pytest.raises(ValueError, match="50%"):
            validate_coordinates(table, city="Test")

    def test_passes_with_custom_threshold(self):
        # 3 out of 10 null = 30% — passes with threshold=0.50
        lats = [52.37] * 7 + [None] * 3
        lons = [4.90] * 7 + [None] * 3
        table = pa.table({
            "latitude": pa.array(lats, type=pa.float64()),
            "longitude": pa.array(lons, type=pa.float64()),
        })
        validate_coordinates(table, city="Test", threshold=0.50)

    def test_fails_when_all_null(self):
        table = pa.table({
            "latitude": pa.array([None] * 5, type=pa.float64()),
            "longitude": pa.array([None] * 5, type=pa.float64()),
        })
        with pytest.raises(ValueError):
            validate_coordinates(table, city="Test")


# ---------------------------------------------------------------------------
# JSON responses and freshness probes
# ---------------------------------------------------------------------------

# The exact body gdi.berlin.de serves — HTTP 200, no content-type, HTML — for
# every path (WFS and metadata API alike) while the platform is in maintenance.
MAINTENANCE_PAGE = (
    "\n        <!DOCTYPE html>\n        <html lang=\"de\">\n"
    "        <head><title>Wartungsarbeiten</title></head>\n        </html>"
)


class _FakeResponse:
    def __init__(self, text: str, status_code: int = 200, headers: dict | None = None):
        self.text = text
        self.status_code = status_code
        self.headers = headers or {}
        self.content = text.encode()

    def json(self):
        import json

        return json.loads(self.text)

    def raise_for_status(self):
        import requests

        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"HTTP {self.status_code}")


def _capture_stdout(monkeypatch) -> io.BytesIO:
    buf = io.BytesIO()

    class _FakeStdout:
        buffer = buf

    monkeypatch.setattr(sys, "stdout", _FakeStdout())
    return buf


class TestResponseJson:
    def test_parses_json(self):
        assert response_json(_FakeResponse('{"a": 1}'), "http://x") == {"a": 1}

    def test_overpass_remark_raises_upstream_unavailable(self):
        """Overpass reports an overloaded/timed-out query as HTTP 200 with a
        well-formed body, an empty `elements` list and the failure in `remark`.

        Unclassified, that reaches the caller as a valid payload with no rows,
        and the script's own "no features" guard turns a transient Overpass
        hiccup into a fatal error with no retry -- which is exactly how the
        London landmarks refresh failed.
        """
        body = (
            '{"version": 0.6, "elements": [], "remark": "runtime error: Query '
            'timed out in \\"query\\" at line 3 after 180 seconds."}'
        )
        with pytest.raises(UpstreamUnavailable) as e:
            response_json(_FakeResponse(body), "http://overpass")
        assert "timed out" in str(e.value)

    def test_overpass_benign_remark_is_not_an_error(self):
        """`remark` also carries attribution and tag advisories."""
        body = (
            '{"elements": [{"id": 1}], '
            '"remark": "Please note: data is licensed ODbL."}'
        )
        assert response_json(_FakeResponse(body), "http://overpass") == {
            "elements": [{"id": 1}],
            "remark": "Please note: data is licensed ODbL.",
        }

    def test_arcgis_error_envelope_raises_upstream_unavailable(self):
        """A 200 carrying {"error": {...}} is the portal failing, not our schema.

        Burlington's ArcGIS answered a statistics query this way during an
        outage; classified as a payload, it reached the probe's "no features"
        guard and aborted the whole refresh.
        """
        body = '{"error":{"code":500,"message":"Error performing query operation"}}'
        with pytest.raises(UpstreamUnavailable) as e:
            response_json(_FakeResponse(body), "http://arcgis/query")
        assert "Error performing query operation" in str(e.value)

    def test_socrata_error_flag_raises(self):
        with pytest.raises(UpstreamUnavailable):
            response_json(
                _FakeResponse('{"error": true, "message": "backend down"}'), "http://x"
            )

    def test_ckan_success_false_raises(self):
        with pytest.raises(UpstreamUnavailable):
            response_json(_FakeResponse('{"success": false}'), "http://x")

    def test_payload_with_unrelated_error_field_is_returned(self):
        """Only an error *envelope* counts; a data column named error does not."""
        payload = response_json(
            _FakeResponse('{"features": [{"error": 0.5}], "success": true}'),
            "http://x",
        )
        assert payload["features"] == [{"error": 0.5}]

    def test_maintenance_page_raises_upstream_unavailable(self):
        with pytest.raises(UpstreamUnavailable) as e:
            response_json(_FakeResponse(MAINTENANCE_PAGE), "http://portal/api")
        # The message must name the host and what it served — the bare
        # JSONDecodeError this replaces said only "line 2 column 9".
        assert "http://portal/api" in str(e.value)
        assert "HTTP 200" in str(e.value)
        assert "Wartungsarbeiten" in str(e.value)


class TestGetJsonWithRetry:
    def test_retries_non_json_body_then_raises(self, monkeypatch):
        calls = []

        def fake_request(method, url, **kwargs):
            calls.append(url)
            return _FakeResponse(MAINTENANCE_PAGE)

        import requests

        monkeypatch.setattr(requests, "request", fake_request)
        monkeypatch.setattr(time, "sleep", lambda _s: None)

        with pytest.raises(UpstreamUnavailable):
            get_json_with_retry("http://portal/api", max_retries=3)
        assert len(calls) == 3

    def test_returns_payload_once_the_portal_recovers(self, monkeypatch):
        bodies = [MAINTENANCE_PAGE, '{"ok": true}']

        import requests

        monkeypatch.setattr(
            requests, "request", lambda method, url, **kw: _FakeResponse(bodies.pop(0))
        )
        monkeypatch.setattr(time, "sleep", lambda _s: None)

        assert get_json_with_retry("http://portal/api") == {"ok": True}


class TestIncompleteChainHosts:
    """maps.burlingtonvt.gov omits its intermediate; verification stays on."""

    def _capture(self, monkeypatch):
        seen = {}

        def fake_request(method, url, **kwargs):
            seen.update(kwargs)
            return _FakeResponse('{"ok": true}')

        import requests

        monkeypatch.setattr(requests, "request", fake_request)
        return seen

    def test_burlington_gets_certifi_plus_intermediate(self, monkeypatch):
        import certifi

        from shared.tls_intermediates import SSL2BUY_EMEA_RSA_DV_CA

        seen = self._capture(monkeypatch)
        get_json_with_retry("https://maps.burlingtonvt.gov/arcgis/rest/x?f=json")
        bundle = Path(seen["verify"]).read_text()
        assert SSL2BUY_EMEA_RSA_DV_CA.strip() in bundle
        assert Path(certifi.where()).read_text().strip() in bundle

    def test_other_hosts_use_requests_default(self, monkeypatch):
        seen = self._capture(monkeypatch)
        get_json_with_retry("https://services.arcgis.com/x?f=json")
        assert "verify" not in seen

    def test_explicit_verify_is_respected(self, monkeypatch):
        from shared.ingest import _send

        seen = self._capture(monkeypatch)
        _send("GET", "https://maps.burlingtonvt.gov/x", verify="/custom/ca.pem")
        assert seen["verify"] == "/custom/ca.pem"


class TestEmitFreshness:
    """`emit_freshness` serves the probe through `trilogy.io.run` and exits."""

    def _serve(self, monkeypatch, *args, **kwargs) -> tuple[int, io.BytesIO]:
        buf = _capture_stdout(monkeypatch)
        monkeypatch.setattr(sys, "argv", ["probe.py"])
        with pytest.raises(SystemExit) as exited:
            emit_freshness(*args, **kwargs)
        buf.seek(0)
        return exited.value.code, buf

    def test_emits_the_fetched_timestamp(self, monkeypatch):
        ts = datetime(2025, 11, 19, tzinfo=timezone.utc)
        code, buf = self._serve(monkeypatch, "DEBER", lambda: ts)

        assert code == 0
        table = pa.ipc.open_stream(buf).read_all()
        assert table.column("city")[0].as_py() == "DEBER"
        assert table.column("data_updated_through")[0].as_py() == ts
        assert table.schema.field("data_updated_through").type.equals(
            pa.timestamp("us", tz="UTC")
        )

    def test_unavailable_portal_degrades_instead_of_raising(self, monkeypatch):
        """A dead portal must not abort the run — one raising probe fails every city."""

        def fetch():
            raise UpstreamUnavailable("portal in maintenance")

        code, buf = self._serve(monkeypatch, "DEBER", fetch)

        assert code == 0
        table = pa.ipc.open_stream(buf).read_all()
        assert (
            table.column("data_updated_through")[0].as_py()
            == PORTAL_UNAVAILABLE_TIMESTAMP
        )

    def test_parse_failure_still_fails(self, monkeypatch, capsys):
        """A payload we can't read means our field mapping drifted: stay loud."""

        def fetch():
            raise KeyError("gmd:dateStamp")

        code, buf = self._serve(monkeypatch, "DEBER", fetch)

        assert code == 65
        assert buf.getvalue() == b""
        assert '"type": "KeyError"' in capsys.readouterr().err

    def test_city_is_omitted_when_none(self, monkeypatch):
        code, buf = self._serve(
            monkeypatch,
            None,
            lambda: datetime(2025, 1, 1, tzinfo=timezone.utc),
            label="ecoregion",
        )
        assert code == 0
        assert pa.ipc.open_stream(buf).read_all().schema.names == ["data_updated_through"]


# ---------------------------------------------------------------------------
# enforce_tree_schema
# ---------------------------------------------------------------------------

def _tree_table(**overrides) -> pa.Table:
    """A minimal canonical tree table; pass kwargs to swap in off-type columns."""
    cols = {
        "tree_id": pa.array(["t-1"], type=pa.string()),
        "city": pa.array(["USSFO"], type=pa.string()),
        "data_source": pa.array(["SF_OPENDATA"], type=pa.string()),
        "species": pa.array(["Platanus x hispanica"], type=pa.string()),
        "cultivar": pa.array([None], type=pa.string()),
        "tree_name": pa.array(["London Plane"], type=pa.string()),
        "plant_date": pa.array([date(2001, 5, 4)], type=pa.date32()),
        "latitude": pa.array([37.77], type=pa.float64()),
        "longitude": pa.array([-122.42], type=pa.float64()),
        "diameter_at_breast_height": pa.array([12.5], type=pa.float64()),
        "crown_width_m": pa.array([None], type=pa.float64()),
        "height_m": pa.array([None], type=pa.float64()),
        "submission_photo_url": pa.array([None], type=pa.string()),
        "stem_count": pa.array([None], type=pa.int32()),
    }
    cols.update(overrides)
    return pa.table(cols)


class TestEnforceTreeSchemaSpecies:
    """The species column is cleaned at this one chokepoint, for every city."""

    def _table(self, species):
        return pa.table(
            {
                "tree_id": pa.array(["t%d" % i for i in range(len(species))]),
                "city": pa.array(["USBOS"] * len(species)),
                "species": pa.array(species, type=pa.string()),
            }
        )

    def test_non_taxa_become_the_sentinel(self):
        out = enforce_tree_schema(
            self._table(["Acer rubrum", "Unbekannt", "Pin oak", None]),
            city="Test",
            data_source="CITY_OF_BOSTON",
        )
        assert out.column("species").to_pylist() == [
            "Acer rubrum",
            UNKNOWN_SPECIES,
            UNKNOWN_SPECIES,
            UNKNOWN_SPECIES,
        ]

    def test_each_distinct_value_is_judged_once(self, monkeypatch):
        """A city repeats a few hundred names over a million rows: judged per
        row, the rules were most of a big ingest's time."""
        from shared import ingest

        seen = []
        judge = ingest.sanitize_species
        monkeypatch.setattr(ingest, "sanitize_species", lambda v: seen.append(v) or judge(v))
        species = ["Acer rubrum", "Vacant", None, "Palm"] * 1000
        table = pa.Table.from_batches(self._table(species).to_batches(max_chunksize=700))
        out = enforce_tree_schema(table, city="Test", data_source="CITY_OF_BOSTON")
        assert sorted(seen, key=str) == sorted(["Acer rubrum", "Vacant", None, "Palm"], key=str)
        assert out.num_rows == 3000
        assert out.column("species").to_pylist()[:3] == ["Acer rubrum", UNKNOWN_SPECIES, "Palm"]

    def test_empty_sites_and_stumps_are_dropped(self):
        """A vacant pit is not an unidentified tree; it is nothing to map.

        The row goes, and the rows around it keep their own ids -- a filter,
        not a re-index.  "Unknown" and "Dead tree" stay: both describe a
        standing tree.
        """
        out = enforce_tree_schema(
            self._table([
                "Acer rubrum", "Vacant", "Vacant site medium",
                "Scheduled Planting Site - Spring 2026", "Empty pit/planting site",
                "Stump", "Unknown", "Dead tree",
            ]),
            city="Test",
            data_source="CITY_OF_BOSTON",
        )
        assert out.column("tree_id").to_pylist() == ["t0", "t6", "t7"]
        assert out.column("species").to_pylist() == [
            "Acer rubrum", UNKNOWN_SPECIES, DEAD_SPECIES,
        ]

    def test_growth_form_values_keep_their_own_sentinel(self):
        """"Palm" is not a taxon, but it is not nothing either.

        Merging it into UNKNOWN_SPECIES throws away the one fact the source did
        record, which is what the map icon is chosen from.
        """
        out = enforce_tree_schema(
            self._table(["Palm", "arbusto", "Cactus", "Onbekend", "Dead"]),
            city="Test",
            data_source="CITY_OF_BOSTON",
        )
        assert out.column("species").to_pylist() == [
            PALM_SPECIES,
            SHRUB_SPECIES,
            CACTUS_SPECIES,
            UNKNOWN_SPECIES,
            DEAD_SPECIES,
        ]

    def test_species_column_is_never_null(self):
        """`species` is a Trilogy key; a null there is what silently dropped
        rows from Boston's species-keyed dbh imputation."""
        out = enforce_tree_schema(
            self._table([None, "", "   ", "Quercus robur"]),
            city="Test",
            data_source="CITY_OF_BOSTON",
        )
        assert out.column("species").null_count == 0

    def test_cleanup_is_reported(self, capsys):
        enforce_tree_schema(
            self._table(["Unbekannt", "Prunus serrulata 'kwanzan'", "Vacant"]),
            city="Test",
            data_source="CITY_OF_BOSTON",
        )
        err = capsys.readouterr().err
        assert "species cleanup" in err
        assert "1 value(s)" in err
        assert "dropped 1 row(s)" in err


class TestTreeIdGrain:
    """`tree_id` is the declared grain, and nothing else checks it.

    A repeat does not error anywhere -- it fans out the joins Trilogy builds on
    that grain, so the city's Parquet comes back with more rows than the portal
    published and every count on the map is quietly wrong.
    """

    def _table(self, ids):
        return pa.table(
            {
                "tree_id": pa.array(ids, type=pa.string()),
                "city": pa.array(["USDEN"] * len(ids)),
                "species": pa.array(["Acer rubrum"] * len(ids)),
            }
        )

    def test_a_repeat_raises(self):
        with pytest.raises(ValueError, match="declared grain"):
            enforce_tree_schema(
                self._table(["den-1", "den-2", "den-1"]),
                city="Denver",
                data_source="DENVER_OPENDATA",
            )

    def test_the_message_names_the_offenders(self):
        """A city with a broken id scheme has thousands; naming a few is what
        turns the failure into a diagnosis."""
        with pytest.raises(ValueError, match="den-1"):
            enforce_tree_schema(
                self._table(["den-1", "den-1", "den-2"]),
                city="Denver",
                data_source="DENVER_OPENDATA",
            )

    def test_unique_ids_pass(self):
        out = enforce_tree_schema(
            self._table(["den-1", "den-2", "den-3"]),
            city="Denver",
            data_source="DENVER_OPENDATA",
        )
        assert out.num_rows == 3

    def test_a_null_id_raises_too(self):
        """A null in the grain column is the other half of the same violation.

        Trilogy joins the grain with a plain `=`, and `NULL = NULL` is never
        true, so the row is dropped from the Parquet with nothing reporting it.
        Boston was losing 43 rows a rebuild that way.
        """
        with pytest.raises(ValueError, match="no value"):
            enforce_tree_schema(
                self._table(["den-1", None, "den-2"]),
                city="Denver",
                data_source="DENVER_OPENDATA",
            )

    def test_an_empty_string_id_counts_as_null(self):
        """A CSV source spells "no id" as an empty field, not as NULL."""
        with pytest.raises(ValueError, match="no value"):
            enforce_tree_schema(
                self._table(["den-1", "", "den-2"]),
                city="Denver",
                data_source="DENVER_OPENDATA",
            )

    def test_the_message_reports_both_problems_at_once(self):
        with pytest.raises(ValueError, match="repeat.*no value|no value.*repeat"):
            enforce_tree_schema(
                self._table(["den-1", "den-1", None]),
                city="Denver",
                data_source="DENVER_OPENDATA",
            )


class TestEnforceTreeSchema:
    def test_canonical_table_is_unchanged(self):
        table = _tree_table()
        assert enforce_tree_schema(table).schema.equals(table.schema)

    def test_all_canonical_columns_have_declared_types(self):
        out = enforce_tree_schema(_tree_table())
        for name, expected in TREE_COLUMN_TYPES.items():
            assert out.schema.field(name).type.equals(expected), name

    def test_int_dbh_is_widened_to_float(self):
        """USNYC/USSFO regression: whole-number dbh inferred as int64 → BIGINT parquet."""
        table = _tree_table(
            diameter_at_breast_height=pa.array([12], type=pa.int64())
        )
        out = enforce_tree_schema(table)
        assert out.schema.field("diameter_at_breast_height").type.equals(pa.float64())
        assert out.column("diameter_at_breast_height")[0].as_py() == 12.0

    def test_null_typed_plant_date_becomes_date32(self):
        """FRPAR regression: pa.null() plant_date materialised as INT32, breaking year()."""
        table = _tree_table(plant_date=pa.array([None], type=pa.null()))
        out = enforce_tree_schema(table)
        assert out.schema.field("plant_date").type.equals(pa.date32())
        assert out.column("plant_date")[0].as_py() is None

    def test_string_dbh_is_parsed(self):
        table = _tree_table(
            diameter_at_breast_height=pa.array(["12.5"], type=pa.string())
        )
        out = enforce_tree_schema(table)
        assert out.column("diameter_at_breast_height")[0].as_py() == 12.5

    def test_column_overrides_map_source_native_names(self):
        table = pa.table({
            "treeid": pa.array(["sf-1"], type=pa.string()),
            "city": pa.array(["USSFO"], type=pa.string()),
            "qspecies": pa.array(["Platanus x hispanica"], type=pa.string()),
            "plantdate": pa.array([None], type=pa.null()),
            "dbh": pa.array([12], type=pa.int64()),
        })
        out = enforce_tree_schema(
            table,
            data_source="SF_OPENDATA",
            columns={
                "tree_id": "treeid",
                "species": "qspecies",
                "plant_date": "plantdate",
                "diameter_at_breast_height": "dbh",
            },
        )
        assert out.schema.field("dbh").type.equals(pa.float64())
        assert out.schema.field("plantdate").type.equals(pa.date32())

    def test_extra_columns_pass_through_untouched(self):
        table = _tree_table().append_column(
            "borough", pa.array(["Camden"], type=pa.string())
        )
        out = enforce_tree_schema(table)
        assert out.column("borough")[0].as_py() == "Camden"

    def test_absent_optional_columns_are_backfilled_as_typed_nulls(self):
        """Every ingest must emit the identical column set.

        The preql datasources map `submission_photo_url: ?submission_photo_url`
        for every city, including the ones with no photos, so the column has to
        exist or the generated SELECT fails on a missing column.
        """
        table = _tree_table().drop_columns(["plant_date", "tree_name"])
        out = enforce_tree_schema(table)
        assert set(TREE_COLUMN_TYPES).issubset(out.schema.names)
        assert out.schema.field("plant_date").type.equals(pa.date32())
        assert out.column("plant_date")[0].as_py() is None
        assert out.column("tree_name")[0].as_py() is None

    def test_backfill_respects_column_overrides(self):
        table = pa.table({
            "treeid": pa.array(["sf-1"], type=pa.string()),
            "city": pa.array(["USSFO"], type=pa.string()),
            "qspecies": pa.array(["Platanus x hispanica"], type=pa.string()),
        })
        out = enforce_tree_schema(
            table,
            data_source="SF_OPENDATA",
            columns={"tree_id": "treeid", "species": "qspecies", "diameter_at_breast_height": "dbh"},
        )
        assert out.schema.field("dbh").type.equals(pa.float64())
        assert "diameter_at_breast_height" not in out.schema.names

    def test_data_source_kwarg_is_validated_against_the_picklist(self):
        with pytest.raises(ValueError, match="not a known source label"):
            enforce_tree_schema(_tree_table(), data_source="NOT_A_REAL_SOURCE")

    def test_data_source_kwarg_overrides_any_existing_column(self):
        out = enforce_tree_schema(_tree_table(), data_source="NYC_OPENDATA")
        assert out.column("data_source").to_pylist() == ["NYC_OPENDATA"]

    def test_missing_required_column_raises(self):
        table = _tree_table().drop_columns(["species"])
        with pytest.raises(ValueError, match="required column 'species'"):
            enforce_tree_schema(table, city="Testville")

    def test_unknown_override_key_raises(self):
        with pytest.raises(ValueError, match="unknown canonical column"):
            enforce_tree_schema(_tree_table(), columns={"dbh": "dbh"})

    def test_lossy_cast_raises_rather_than_truncating(self):
        table = _tree_table(
            diameter_at_breast_height=pa.array(["not-a-number"], type=pa.string())
        )
        with pytest.raises(ValueError, match="cannot be safely cast"):
            enforce_tree_schema(table, city="Testville")


# ---------------------------------------------------------------------------
# Entry point (standalone uv run)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))


# ---------------------------------------------------------------------------
# Growth-form sentinels


class TestFormSentinels:
    """Non-taxa that still name a growth form keep it; the rest merge."""

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Palm", PALM_SPECIES),
            ("palm tree", PALM_SPECIES),
            ("Palmera", PALM_SPECIES),
            ("Shrub", SHRUB_SPECIES),
            ("arbusto", SHRUB_SPECIES),
            ("Struik", SHRUB_SPECIES),
            ("Cactus", CACTUS_SPECIES),
            ("Cactaceae", CACTUS_SPECIES),
            ("Dead tree", DEAD_SPECIES),
            ("dood", DEAD_SPECIES),
            ("Vacant", None),
            ("Unbekannt", None),
            ("Acer rubrum", None),
        ],
    )
    def test_form_sentinel_for(self, raw, expected):
        assert form_sentinel_for(raw) == expected

    @pytest.mark.parametrize("raw", ["Palm", "Shrub", "Cactus", "arbusto"])
    def test_a_form_value_is_never_kept_as_a_genus(self, raw):
        """These are genus-shaped and would otherwise pass the genus test,
        landing in the species key as invented genera."""
        assert sanitize_species(raw) is None

    def test_sentinels_are_the_full_set(self):
        assert SPECIES_SENTINELS == frozenset(
            {UNKNOWN_SPECIES, PALM_SPECIES, SHRUB_SPECIES, CACTUS_SPECIES, DEAD_SPECIES,
             "Unknown deciduous", "Unknown conifer", "Unknown evergreen"}
        )

    @pytest.mark.parametrize(
        "raw", ["Unbekannt", "Nvt", "Privet", "Tree(s)", "--", "Unknown tree species"]
    )
    def test_leaked_non_taxa_are_placeholders(self, raw):
        """Values measured in the published data that survived as fake genera."""
        assert sanitize_species(raw) is None
        assert form_sentinel_for(raw) is None


class TestNotATree:
    """Empty sites and stumps are dropped; unnamed and dead trees are kept."""

    @pytest.mark.parametrize(
        "raw",
        [
            "Vacant", "Vacant well", "Vacant/ok to replant", "Vacant site medium",
            "Vacant Unacceptable/Retired", "VACANT/INADEQUATE SPACING",
            "Scheduled Planting Site - Spring 2026", "Empty pit/planting site",
            "Stump", "Stump stump", "Stobbe",
            # San Francisco's, found while checking whether its portal flags a
            # removed tree.  "Potential Site" is the dangerous one: it reads as
            # a binomial, so it reached the map (149 dots) and the enrichment
            # queue rather than being dropped like the stumps beside it.
            "Potential Site", "Potential site", "Landscape Plants",
            "Basin(s)", "Basins", "pave", "Paved over", "Paved temp",
            "Pavedtemp",
        ],
    )
    def test_empty_sites(self, raw):
        assert is_not_a_tree(raw) is True

    @pytest.mark.parametrize(
        "raw",
        ["Unknown", "Unbekannt", "Dead tree", "Dead", "Acer rubrum", "Palm",
         "Tree(s)", None, "", "Vaccinium corymbosum",
         # *Pavetta* is a real genus of some 400 species and starts with the
         # same four letters as San Francisco's paved-over sites, which is why
         # the marker for those is "paved" and not "pave".
         "Pavetta indica", "Pavonia hastata"],
    )
    def test_trees_are_not_dropped(self, raw):
        assert is_not_a_tree(raw) is False


class TestCoordinateDropReporting:
    """A dropped row's *cause* matters more than the count.

    Null and (0, 0) coordinates fail the bounding-box comparison exactly like a
    genuinely distant one, so reporting every drop as "outside bounds" reads as
    a too-tight bounding box. LA drops 262,112 rows and every one of them is a
    missing or null-island coordinate -- 120,000 sampled records contained no
    valid coordinate outside the box at all -- but the message said geography
    and cost a real investigation to disprove.
    """

    @staticmethod
    def _table(lat, lon):
        return pa.table(
            {
                "latitude": pa.array(lat, type=pa.float64()),
                "longitude": pa.array(lon, type=pa.float64()),
            }
        )

    def test_breaks_the_count_down_by_cause(self, capsys):
        table = self._table(
            [34.0] * 90 + [None] * 3 + [0.0] * 5 + [40.0] * 2,
            [-118.3] * 93 + [0.0] * 5 + [-70.0] * 2,
        )
        kept = validate_coordinates(table, city="Test", city_code="USLAX")
        err = capsys.readouterr().err
        assert kept.num_rows == 90
        assert "3 missing a coordinate" in err
        assert "5 at (0, 0)" in err
        assert "2 outside" in err

    def test_says_nothing_when_every_row_is_usable(self, capsys):
        table = self._table([34.0, 34.1], [-118.3, -118.2])
        assert validate_coordinates(table, city="Test", city_code="USLAX").num_rows == 2
        assert capsys.readouterr().err == ""


# ---------------------------------------------------------------------------
# extract_cultivar
# ---------------------------------------------------------------------------


class TestExtractCultivar:
    """A cultivar is a fact about the tree, not the species; the quoted
    selection comes off the raw string and lands on the tree row."""

    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("Malus sargentii 'Tina'", "Tina"),
            ("Malus 'Spring Snow'", "Spring Snow"),
            ("Malus 'spring snow' high brnch", "Spring Snow"),
            ("Acer saccharum 'JFS-Caddo2'", "JFS-Caddo2"),
            ("Prunus serrulata \u2018Kanzan\u2019", "Kanzan"),
            ('Platanus x hispanica "Bloodgood"', "Bloodgood"),
            ("Malus 'Spring Snow", "Spring Snow"),
            ("Carpinus betulus 'Fastigiata' (columnar)", "Fastigiata"),
        ],
    )
    def test_extracts_the_quoted_selection(self, raw, expected):
        from shared.ingest import extract_cultivar

        assert extract_cultivar(raw) == expected

    @pytest.mark.parametrize("raw", [None, "", "Acer platanoides", "Vacant", "Malus ''", "Malus ' '"])
    def test_nothing_quoted_is_none(self, raw):
        from shared.ingest import extract_cultivar

        assert extract_cultivar(raw) is None

    def test_mixed_case_is_left_as_written(self):
        """Nursery codes are case-significant; only an all-lower-case value
        is a typist's habit worth correcting."""
        from shared.ingest import extract_cultivar

        assert extract_cultivar("Acer rubrum 'October Glory'") == "October Glory"
        assert extract_cultivar("Acer rubrum 'JFS-KW78'") == "JFS-KW78"
        assert extract_cultivar("Acer rubrum 'october glory'") == "October Glory"


# ---------------------------------------------------------------------------
# SPECIES_SYNONYMS
# ---------------------------------------------------------------------------


class TestSpeciesSynonyms:
    def test_a_synonym_folds_onto_its_accepted_name(self):
        from shared.ingest import sanitize_species

        assert sanitize_species("Platanus x acerifolia") == "Platanus x hispanica"
        assert sanitize_species("Platanus \u00d7 acerifolia") == "Platanus x hispanica"
        assert sanitize_species("Sophora japonica") == "Styphnolobium japonicum"
        assert sanitize_species("\u00d7 Cupressocyparis leylandii") == "Cupressus x leylandii"

    def test_the_cultivar_does_not_block_the_fold(self):
        from shared.ingest import extract_cultivar, sanitize_species

        raw = "Platanus x acerifolia 'Bloodgood'"
        assert sanitize_species(raw) == "Platanus x hispanica"
        assert extract_cultivar(raw) == "Bloodgood"

    def test_a_hybrid_published_without_its_mark_is_the_same_taxon(self):
        from shared.ingest import sanitize_species

        assert sanitize_species("Prunus yedoensis") == "Prunus x yedoensis"
        assert sanitize_species("Prunus x yedoensis") == "Prunus x yedoensis"

    def test_the_accepted_name_is_unchanged(self):
        from shared.ingest import SPECIES_SYNONYMS, sanitize_species

        for accepted in set(SPECIES_SYNONYMS.values()):
            assert sanitize_species(accepted) == accepted

    def test_keys_and_values_are_written_as_the_ingest_emits_them(self):
        """One lookup is enough only if the map is keyed on what
        `_sanitize_taxon` produces -- ASCII mark, capitalised genus, species
        rank -- and a value is never itself a key (no chains)."""
        from shared.ingest import SPECIES_SYNONYMS, _sanitize_taxon

        for key, value in SPECIES_SYNONYMS.items():
            assert _sanitize_taxon(key) == key, f"{key!r} is not in canonical form"
            assert _sanitize_taxon(value) == value, f"{value!r} is not in canonical form"
            assert value not in SPECIES_SYNONYMS, f"{value!r} is both a synonym and an accepted name"
            assert key != value

    def test_synonyms_of_inverts_the_map(self):
        from shared.ingest import SPECIES_SYNONYMS, synonyms_of

        assert synonyms_of("Platanus x hispanica") == ['Platanus acerifolia', 'Platanus hispanica', 'Platanus hybrida', 'Platanus x acerifolia', 'Platanus x hybrida']
        assert synonyms_of("Acer rubrum") == []
        for accepted in set(SPECIES_SYNONYMS.values()):
            assert all(SPECIES_SYNONYMS[s] == accepted for s in synonyms_of(accepted))

    def test_a_sentinel_is_never_an_accepted_name(self):
        from shared.ingest import SPECIES_SENTINELS, SPECIES_SYNONYMS

        assert not SPECIES_SENTINELS & set(SPECIES_SYNONYMS.values())
        assert not SPECIES_SENTINELS & set(SPECIES_SYNONYMS)


# ---------------------------------------------------------------------------
# SPECIES_MISSPELLINGS
# ---------------------------------------------------------------------------


class TestSpeciesMisspellings:
    def test_a_misspelling_folds_onto_the_name_it_meant(self):
        from shared.ingest import sanitize_species

        assert sanitize_species("Acer platenoides") == "Acer platanoides"
        assert sanitize_species("Liquidambar stryaciflua") == "Liquidambar styraciflua"
        assert sanitize_species("Sorbus aucaparia") == "Sorbus aucuparia"

    def test_a_spliced_portal_value_folds_onto_its_species(self):
        from shared.ingest import sanitize_species

        assert sanitize_species("Lophostemon confertusersica") == "Lophostemon confertus"
        assert sanitize_species("Lophostemon confertusting Site") == "Lophostemon confertus"
        assert sanitize_species("Utilis jacquemontii") == "Betula jacquemontii"

    def test_the_cultivar_does_not_block_the_fold(self):
        from shared.ingest import extract_cultivar, sanitize_species

        raw = "Acer platenoides 'Crimson King'"
        assert sanitize_species(raw) == "Acer platanoides"
        assert extract_cultivar(raw) == "Crimson King"

    def test_the_accepted_name_is_unchanged(self):
        from shared.ingest import SPECIES_MISSPELLINGS, sanitize_species

        for accepted in set(SPECIES_MISSPELLINGS.values()):
            assert sanitize_species(accepted) == accepted

    def test_keys_and_values_are_written_as_the_ingest_emits_them(self):
        """Same contract as SPECIES_SYNONYMS: one lookup is enough only if the
        map is keyed on what `_sanitize_taxon` produces and no value is itself
        a key."""
        from shared.ingest import SPECIES_MISSPELLINGS, _sanitize_taxon

        for key, value in SPECIES_MISSPELLINGS.items():
            assert _sanitize_taxon(key) == key, f"{key!r} is not in canonical form"
            assert _sanitize_taxon(value) == value, f"{value!r} is not in canonical form"
            assert value not in SPECIES_MISSPELLINGS, f"{value!r} is both a typo and a name"
            assert key != value

    def test_the_two_maps_never_disagree(self):
        """A name resolves through one map or the other, never both -- and a
        misspelling's target is never itself folded onward, which the single
        lookup in `sanitize_species` could not follow."""
        from shared.ingest import SPECIES_MISSPELLINGS, SPECIES_SYNONYMS

        assert not set(SPECIES_MISSPELLINGS) & set(SPECIES_SYNONYMS)
        for value in SPECIES_MISSPELLINGS.values():
            assert value not in SPECIES_SYNONYMS, f"{value!r} folds on to a third name"

    def test_misspellings_of_inverts_the_map(self):
        from shared.ingest import SPECIES_MISSPELLINGS, misspellings_of

        for accepted in set(SPECIES_MISSPELLINGS.values()):
            assert all(SPECIES_MISSPELLINGS[m] == accepted for m in misspellings_of(accepted))

    def test_a_typo_is_not_published_as_a_synonym(self):
        """`synonyms` says what else the taxon is called, and a typo is not one
        of its names -- so the two maps stay separate all the way out."""
        from shared.ingest import SPECIES_MISSPELLINGS, synonyms_of

        for misspelling, accepted in SPECIES_MISSPELLINGS.items():
            assert misspelling not in synonyms_of(accepted)

    def test_a_sentinel_is_never_involved(self):
        from shared.ingest import SPECIES_MISSPELLINGS, SPECIES_SENTINELS

        assert not SPECIES_SENTINELS & set(SPECIES_MISSPELLINGS.values())
        assert not SPECIES_SENTINELS & set(SPECIES_MISSPELLINGS)

    # A name two edits from another is not evidence of anything: these pairs
    # are all real, all published, and folding either direction would relabel
    # thousands of trees as a different species with nothing to report it.
    # `species_audit.py` refuses them because POWO returns both as accepted;
    # this is the same verdict pinned so a later hand-edit cannot undo it.
    CONFUSABLE = [
        ("Acer saccharum", "Acer saccharinum"),        # sugar / silver maple
        ("Celtis occidentalis", "Cercis occidentalis"),  # hackberry / redbud
        ("Pinus nigra", "Prunus nigra"),               # Austrian pine / Canada plum
        ("Morus alba", "Cornus alba"),                 # white mulberry / dogwood
        ("Taxus baccata", "Malus baccata"),            # yew / Siberian crab
        ("Alnus rubra", "Ulmus rubra"),                # red alder / slippery elm
        ("Quercus lobata", "Quercus lyrata"),          # valley / overcup oak
        ("Prunus virginiana", "Pinus virginiana"),     # chokecherry / Virginia pine
        ("Quercus coccinea", "Quercus coccifera"),     # scarlet / kermes oak
        ("Laburnum", "Viburnum"),
    ]

    @pytest.mark.parametrize("a,b", CONFUSABLE)
    def test_two_real_species_are_never_folded_together(self, a, b):
        from shared.ingest import sanitize_species

        assert sanitize_species(a) == a
        assert sanitize_species(b) == b


# ---------------------------------------------------------------------------
# enforce_tree_schema: cultivar
# ---------------------------------------------------------------------------


class TestEnforceTreeSchemaCultivar:
    def _table(self, species, **extra):
        n = len(species)
        cols = {
            "tree_id": pa.array([f"t-{i}" for i in range(n)], pa.string()),
            "city": pa.array(["USSFO"] * n, pa.string()),
            "species": pa.array(species, pa.string()),
        }
        cols.update(extra)
        return pa.table(cols)

    def test_the_quoted_cultivar_moves_to_its_own_column(self):
        from shared.ingest import enforce_tree_schema

        out = enforce_tree_schema(
            self._table(["Malus sargentii 'Tina'", "Malus 'Spring Snow'", "Acer rubrum"]),
            data_source="SF_OPENDATA",
        )
        assert out.column("species").to_pylist() == ["Malus sargentii", "Malus", "Acer rubrum"]
        assert out.column("cultivar").to_pylist() == ["Tina", "Spring Snow", None]
        assert out.schema.field("cultivar").type == pa.string()

    def test_a_cultivar_needs_a_taxon(self):
        """A selection is a choice within a taxon; quoted junk on a
        placeholder says nothing about a plant."""
        from shared.ingest import UNKNOWN_SPECIES, enforce_tree_schema

        out = enforce_tree_schema(self._table(["Onbekend 'x'", "'Bloodgood'"]), data_source="SF_OPENDATA")
        assert out.column("species").to_pylist() == [UNKNOWN_SPECIES] * 2
        assert out.column("cultivar").to_pylist() == [None, None]

    def test_a_source_column_wins_over_the_parsed_value(self):
        from shared.ingest import enforce_tree_schema

        out = enforce_tree_schema(
            self._table(
                ["Acer rubrum 'October Glory'", "Acer rubrum", "Acer rubrum 'Armstrong'"],
                sort=pa.array(["Red Sunset", "Bowhall", None], pa.string()),
            ),
            columns={"cultivar": "sort"},
            data_source="SF_OPENDATA",
        )
        assert out.column("sort").to_pylist() == ["Red Sunset", "Bowhall", "Armstrong"]
        assert "cultivar" not in out.schema.names

    def test_the_synonym_fold_applies_at_the_chokepoint(self):
        from shared.ingest import enforce_tree_schema

        out = enforce_tree_schema(
            self._table(["Platanus x acerifolia 'Bloodgood'", "Platanus \u00d7 hispanica"]),
            data_source="SF_OPENDATA",
        )
        assert out.column("species").to_pylist() == ["Platanus x hispanica"] * 2
        assert out.column("cultivar").to_pylist() == ["Bloodgood", None]

    def test_the_cleanup_summary_counts_cultivars(self, capsys):
        from shared.ingest import enforce_tree_schema

        enforce_tree_schema(self._table(["Malus sargentii 'Tina'"]), data_source="SF_OPENDATA")
        assert "1 carry a cultivar on the tree row" in capsys.readouterr().err


class TestStreamedIngest:
    """A city emitted a page at a time (New York) still gets one grain check
    and one cleanup summary, because the shared set and dict carry both
    across the calls."""

    def _page(self, ids, species):
        return pa.table(
            {
                "tree_id": pa.array(ids, type=pa.string()),
                "city": pa.array(["USNYC"] * len(ids)),
                "species": pa.array(species, type=pa.string()),
            }
        )

    def test_a_repeat_across_pages_raises(self):
        seen: set[str] = set()
        enforce_tree_schema(
            self._page(["nyc-1", "nyc-2"], ["Acer rubrum"] * 2),
            city="New York City",
            data_source="NYC_OPENDATA",
            seen_ids=seen,
        )
        with pytest.raises(ValueError, match="declared grain"):
            enforce_tree_schema(
                self._page(["nyc-3", "nyc-1"], ["Acer rubrum"] * 2),
                city="New York City",
                data_source="NYC_OPENDATA",
                seen_ids=seen,
            )

    def test_pages_without_a_shared_set_are_checked_alone(self):
        for ids in (["nyc-1"], ["nyc-1"]):
            enforce_tree_schema(
                self._page(ids, ["Acer rubrum"]),
                city="New York City",
                data_source="NYC_OPENDATA",
            )

    def test_the_summary_accumulates_and_prints_once(self, capsys):
        summary: dict[str, int] = {}
        for ids, species in (
            (["nyc-1", "nyc-2"], ["Unbekannt", "Vacant"]),
            (["nyc-3"], ["Prunus serrulata 'kwanzan'"]),
        ):
            enforce_tree_schema(
                self._page(ids, species),
                city="New York City",
                data_source="NYC_OPENDATA",
                summary=summary,
            )
        assert capsys.readouterr().err == ""
        assert summary == {
            "not_a_tree": 1,
            "dropped": 1,
            "rewritten": 1,
            "formed": 0,
            "cultivared": 1,
        }
        report_species_cleanup(summary, city="New York City")
        err = capsys.readouterr().err
        assert err.count("species cleanup") == 1
        assert "dropped 1 row(s)" in err
        assert "1 value(s) were not scientific names" in err
        assert "1 carry a cultivar" in err


# ---------------------------------------------------------------------------
# The DBH plausibility guard
# ---------------------------------------------------------------------------


class TestImplausibleDbh:
    """Zero, negative, or over 200 in becomes null, with a count in the log.

    Burlington ON published a linden with a DBH of 192,913,385 in; a handful
    of cities carry hundreds of inches that are centimetres in the wrong
    column.  Nothing downstream can use them, so the ingest nulls them.
    """

    def _table(self, dbh):
        n = len(dbh)
        return pa.table(
            {
                "tree_id": pa.array([f"t-{i}" for i in range(n)], type=pa.string()),
                "city": pa.array(["USSFO"] * n, type=pa.string()),
                "species": pa.array(["Quercus robur"] * n, type=pa.string()),
                "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
            }
        )

    def test_nulls_the_implausible_and_keeps_the_rest(self, capsys):
        from shared.ingest import DBH_MAX_INCHES

        table = enforce_tree_schema(
            self._table([10.0, 0.0, -3.0, 250.0, None, DBH_MAX_INCHES, 199.9]),
            city="Test",
            data_source="SF_OPENDATA",
        )
        assert table.column("diameter_at_breast_height").to_pylist() == [
            10.0, None, None, None, None, DBH_MAX_INCHES, 199.9,
        ]
        assert "3 diameter(s) were zero, negative or over 200 in" in capsys.readouterr().err

    def test_says_nothing_when_every_diameter_is_plausible(self, capsys):
        table = enforce_tree_schema(
            self._table([1.0, 12.5, 90.0]), city="Test", data_source="SF_OPENDATA"
        )
        assert table.column("diameter_at_breast_height").to_pylist() == [1.0, 12.5, 90.0]
        assert "diameter(s)" not in capsys.readouterr().err

    def test_a_streaming_ingest_accumulates_the_count(self, capsys):
        summary: dict[str, int] = {}
        for page in ([5.0, 999.0], [0.0, 7.0]):
            enforce_tree_schema(
                self._table(page), city="Test", data_source="SF_OPENDATA", summary=summary
            )
        assert summary["implausible_dbh"] == 2
        assert capsys.readouterr().err == ""
        report_species_cleanup(summary, city="Test")
        assert "2 diameter(s) were zero, negative or over 200 in" in capsys.readouterr().err


class TestSpeciesTrunkCeiling:
    """A diameter wider than its species grows is nulled under the 5 m ceiling."""

    def _table(self, species, dbh):
        n = len(dbh)
        return pa.table(
            {
                "tree_id": pa.array([f"t-{i}" for i in range(n)], type=pa.string()),
                "city": pa.array(["CAMIS"] * n, type=pa.string()),
                "species": pa.array(species, type=pa.string()),
                "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
            }
        )

    def test_the_norway_maples_that_led_the_species_page(self, capsys):
        # Mississauga's 505 cm and Waterloo's 495 cm, beside a real big one.
        table = enforce_tree_schema(
            self._table(
                ["Acer platanoides", "Acer platanoides", "Acer platanoides"],
                [198.8, 194.9, 60.0],
            ),
            city="Test",
            data_source="MISSISSAUGA_OPENDATA",
        )
        assert table.column("diameter_at_breast_height").to_pylist() == [None, None, 60.0]
        assert "2 diameter(s) were wider than their species'" in capsys.readouterr().err

    def test_a_species_entry_wins_over_its_genus(self):
        from shared.diameters import species_dbh_max_inches

        assert species_dbh_max_inches("Acer platanoides") < species_dbh_max_inches("Acer")
        assert species_dbh_max_inches("Acer macrophyllum") > species_dbh_max_inches("Acer")
        # A bigleaf maple past the genus's figure is a real tree.
        table = enforce_tree_schema(
            self._table(["Acer macrophyllum", "Acer"], [150.0, 150.0]),
            city="Test",
            data_source="MISSISSAUGA_OPENDATA",
        )
        assert table.column("diameter_at_breast_height").to_pylist() == [150.0, None]

    def test_a_taxon_with_no_entry_keeps_only_the_global_ceiling(self):
        from shared.diameters import species_dbh_max_inches

        assert species_dbh_max_inches("Quercus virginiana") is None
        assert species_dbh_max_inches(None) is None
        table = enforce_tree_schema(
            self._table(["Quercus virginiana", "Unknown", None], [180.0, 180.0, 180.0]),
            city="Test",
            data_source="MISSISSAUGA_OPENDATA",
        )
        assert table.column("diameter_at_breast_height").to_pylist() == [180.0, 180.0, 180.0]

    def test_a_cultivar_is_judged_by_its_taxon(self):
        # The quoted selection moves to `cultivar` before the ceiling runs.
        table = enforce_tree_schema(
            self._table(["Malus 'Prairifire'", "Malus 'Prairifire'"], [90.0, 20.0]),
            city="Test",
            data_source="MISSISSAUGA_OPENDATA",
        )
        assert table.column("species").to_pylist() == ["Malus", "Malus"]
        assert table.column("diameter_at_breast_height").to_pylist() == [None, 20.0]

    def test_a_streaming_ingest_accumulates_the_count(self, capsys):
        summary: dict[str, int] = {}
        for page in ([150.0, 10.0], [10.0, 120.0]):
            enforce_tree_schema(
                self._table(["Acer platanoides"] * 2, page),
                city="Test",
                data_source="MISSISSAUGA_OPENDATA",
                summary=summary,
            )
        assert summary["over_species_dbh"] == 2
        assert capsys.readouterr().err == ""
        report_species_cleanup(summary, city="Test")
        assert "2 diameter(s) were wider than their species'" in capsys.readouterr().err

    def test_every_ceiling_is_under_the_global_one(self):
        from shared.diameters import GENUS_DBH_MAX_INCHES, SPECIES_DBH_MAX_INCHES
        from shared.ingest import DBH_MAX_INCHES

        for taxon, ceiling in {**GENUS_DBH_MAX_INCHES, **SPECIES_DBH_MAX_INCHES}.items():
            assert 0 < ceiling < DBH_MAX_INCHES, taxon
        for species in SPECIES_DBH_MAX_INCHES:
            assert " " in species, f"{species} is a genus; it belongs in GENUS_DBH_MAX_INCHES"


class TestImplausibleRecordedHeights:
    """A recorded height of zero, below, or over 60 m is a placeholder or a slip."""

    def _table(self, heights):
        n = len(heights)
        return pa.table(
            {
                "tree_id": pa.array([f"t-{i}" for i in range(n)], type=pa.string()),
                "city": pa.array(["AUSYD"] * n, type=pa.string()),
                "species": pa.array(["Acer rubrum"] * n, type=pa.string()),
                "height_m": pa.array(heights, type=pa.float64()),
            }
        )

    def test_nulls_the_implausible_and_keeps_the_rest(self, capsys):
        from shared.ingest import RECORDED_HEIGHT_MAX_M

        table = enforce_tree_schema(
            self._table([8.0, 0.0, -1.0, 812.0, None, RECORDED_HEIGHT_MAX_M]),
            city="Test",
            data_source="SYDNEY_OPENDATA",
        )
        assert table.column("height_m").to_pylist() == [
            8.0, None, None, None, None, RECORDED_HEIGHT_MAX_M,
        ]
        assert "3 recorded height(s) were zero, negative or over 60 m" in capsys.readouterr().err

    def test_a_streaming_ingest_accumulates_the_count(self, capsys):
        summary: dict[str, int] = {}
        for page in ([5.0, 999.0], [0.0, 7.0]):
            enforce_tree_schema(
                self._table(page), city="Test", data_source="SYDNEY_OPENDATA", summary=summary
            )
        assert summary["implausible_recorded_height"] == 2
        report_species_cleanup(summary, city="Test")
        assert "2 recorded height(s)" in capsys.readouterr().err

    def test_a_source_without_heights_gets_a_typed_null_column(self):
        table = enforce_tree_schema(
            self._table([1.0]).drop_columns(["height_m"]), data_source="SYDNEY_OPENDATA"
        )
        assert table.schema.field("height_m").type.equals(pa.float64())


class TestImplausiblePlantDates:
    """A planting date before 1500 or in the future is not a planting.

    The inventories carry three-digit years, `1000-01-01` on saplings, and
    dates a century ahead; an age model reads each as an age.  The ingest
    nulls them and says how many.
    """

    def _table(self, planted):
        n = len(planted)
        return pa.table(
            {
                "tree_id": pa.array([f"t-{i}" for i in range(n)], type=pa.string()),
                "city": pa.array(["USNYC"] * n, type=pa.string()),
                "species": pa.array(["Acer rubrum"] * n, type=pa.string()),
                "plant_date": pa.array(planted, type=pa.date32()),
            }
        )

    def test_nulls_the_implausible_and_keeps_the_rest(self, capsys):
        from shared.ingest import PLANT_DATE_MIN_YEAR

        today = date.today()
        planted = [
            date(1994, 1, 1),                      # a year-only record: an age
            date(202, 12, 25),                     # a dropped digit
            date(1000, 1, 1),                      # a stamped default
            date(PLANT_DATE_MIN_YEAR - 1, 12, 31),
            date(PLANT_DATE_MIN_YEAR, 1, 1),       # the floor itself is kept
            today,                                 # planted today: kept
            today + timedelta(days=1),             # scheduled, not planted
            date(2157, 11, 1),
            None,
        ]
        table = enforce_tree_schema(self._table(planted), city="Test", data_source="NYC_OPENDATA")
        assert table.column("plant_date").to_pylist() == [
            date(1994, 1, 1), None, None, None, date(PLANT_DATE_MIN_YEAR, 1, 1), today, None, None, None,
        ]
        assert "5 planting date(s) were before 1500 or in the future" in capsys.readouterr().err

    def test_says_nothing_when_every_date_is_a_planting(self, capsys):
        table = enforce_tree_schema(
            self._table([date(1994, 1, 1), date(2020, 6, 1), None]), city="Test", data_source="NYC_OPENDATA"
        )
        assert table.column("plant_date").to_pylist() == [date(1994, 1, 1), date(2020, 6, 1), None]
        assert "planting date(s)" not in capsys.readouterr().err

    def test_a_streaming_ingest_accumulates_the_count(self, capsys):
        summary: dict[str, int] = {}
        for page in ([date(202, 12, 25), date(2001, 5, 5)], [date(2157, 11, 1), None]):
            enforce_tree_schema(self._table(page), city="Test", data_source="NYC_OPENDATA", summary=summary)
        assert summary["implausible_plant_date"] == 2
        assert capsys.readouterr().err == ""
        report_species_cleanup(summary, city="Test")
        assert "2 planting date(s) were before 1500 or in the future" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# tree_name is a tree's own name (docs/NAMED_TREES_AND_CROWN_POSITION.md)
# ---------------------------------------------------------------------------

def _named(names):
    return pa.table({
        "tree_id": [f"t{i}" for i in range(len(names))],
        "city": ["USSFO"] * len(names),
        "species": ["Quercus agrifolia"] * len(names),
        "tree_name": names,
    })


class TestProperTreeNames:
    def test_a_source_name_is_null_unless_the_ingest_declares_proper_names(self):
        out = enforce_tree_schema(_named(["Coast live oak", "The Senator"]), data_source="SF_OPENDATA")
        assert out.column("tree_name").to_pylist() == [None, None]
        assert out.schema.field("tree_name").type == pa.string()

    def test_declared_proper_names_publish(self):
        out = enforce_tree_schema(
            _named(["  The   Senator ", None, "", "Old Glory"]), data_source="SF_OPENDATA", proper_names=True
        )
        assert out.column("tree_name").to_pylist() == ["The Senator", None, None, "Old Glory"]

    def test_a_name_shared_by_many_trees_is_a_common_name(self, capsys):
        names = ["Oak"] * (TREE_NAME_MAX_REPEATS + 1) + ["Oak Tree One", "The Senator"]
        out = enforce_tree_schema(_named(names), data_source="SF_OPENDATA", proper_names=True)
        assert out.column("tree_name").to_pylist() == [None] * (TREE_NAME_MAX_REPEATS + 1) + ["Oak Tree One", "The Senator"]
        assert "were published as null" in capsys.readouterr().err

    def test_a_paged_ingest_counts_repeats_into_the_summary(self):
        summary: dict[str, int] = {}
        names = ["Street tree"] * (TREE_NAME_MAX_REPEATS + 2)
        enforce_tree_schema(_named(names), data_source="SF_OPENDATA", proper_names=True, summary=summary)
        assert summary["repeated_tree_name"] == TREE_NAME_MAX_REPEATS + 2


class TestStemCount:
    """A multi-stem tree publishes its combined diameter and a stem count."""

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (None, None), ("", None), (1, 1), (3, 3), (3.0, 3), ("4", 4),
            ("Single Trunk", 1), ("single", 1), ("No", 1), ("N", 1),
            ("Multiple Trunks", 2), ("Multi", 2), ("Yes", 2), ("O", 2),
            (True, 2), (False, 1), (">5", 6), ("0", None), (0, None),
            (-1, None), (90, None), (float("nan"), None), ("lots", None),
        ],
    )
    def test_a_source_field_reads_as_a_count(self, value, expected):
        from shared.diameters import stem_count

        assert stem_count(value) == expected

    def test_a_flag_whose_no_is_zero(self):
        from shared.diameters import stem_count

        assert stem_count(0, zero_is_single=True) == 1
        assert stem_count("0", zero_is_single=True) == 1

    def test_the_combined_diameter_keeps_the_cross_section(self):
        from shared.diameters import combined_diameter

        assert combined_diameter([3, 4]) == pytest.approx(5.0)
        assert combined_diameter([10]) == pytest.approx(10.0)
        assert combined_diameter([None, 0]) is None

    def test_each_convention_converts_to_the_combined_diameter(self):
        from shared.diameters import (
            combined_from_largest,
            combined_from_mean,
            combined_from_sum,
        )

        # Two equal 10-inch stems: combined is 10 * sqrt(2).
        assert combined_from_sum(20.0, 2) == pytest.approx(14.142, abs=1e-3)
        assert combined_from_mean(10.0, 2) == pytest.approx(14.142, abs=1e-3)
        assert combined_from_largest(10.0, 2) == pytest.approx(12.8)
        assert combined_from_largest(10.0, 9) == pytest.approx(19.4)

    def test_one_stem_or_no_count_is_left_as_recorded(self):
        from shared.diameters import combined_from_mean, combined_from_sum

        assert combined_from_sum(20.0, 1) == 20.0
        assert combined_from_sum(20.0, None) == 20.0
        assert combined_from_mean(None, 3) is None

    def _table(self, stems):
        n = len(stems)
        return pa.table(
            {
                "tree_id": pa.array([f"t-{i}" for i in range(n)], type=pa.string()),
                "city": pa.array(["USFSD"] * n, type=pa.string()),
                "species": pa.array(["Acer saccharinum"] * n, type=pa.string()),
                "diameter_at_breast_height": pa.array([10.0] * n, type=pa.float64()),
                "stem_count": pa.array(stems, type=pa.int32()),
            }
        )

    def test_the_schema_nulls_a_count_off_the_range(self):
        table = enforce_tree_schema(self._table([1, 3, 0, 90, None]), city="Test", data_source="MISSISSAUGA_OPENDATA")
        assert table.column("stem_count").to_pylist() == [1, 3, None, None, None]
        assert table.schema.field("stem_count").type == pa.int32()

    def test_a_source_with_no_count_publishes_a_null_column(self):
        table = enforce_tree_schema(
            self._table([1]).drop_columns(["stem_count"]), city="Test", data_source="MISSISSAUGA_OPENDATA"
        )
        assert table.column("stem_count").to_pylist() == [None]
        assert table.schema.field("stem_count").type == pa.int32()


class TestStemListParsers:
    """The ingests that read typed stem lists hand back the count with the diameter."""

    def test_naperville_reads_a_plain_list_and_nothing_else(self):
        from usnpv.naperville_tree_info import listed_stems

        assert listed_stems("6+6") == [6.0, 6.0]
        assert listed_stems("9+9.5+9.5+12=23.5") == [9.0, 9.5, 9.5, 12.0]
        assert listed_stems(".5+.5+.25") == [0.5, 0.5, 0.25]
        for ambiguous in ("6*1", "2X2X2X2", "10", "12+10+9.5+9..5", None):
            assert listed_stems(ambiguous) is None

    def test_barrie_counts_a_typed_list_of_stems(self):
        from cabar.barrie_tree_info import diameter_and_stems

        diameter, count = diameter_and_stems("30, 40")
        assert count == 2
        assert diameter == pytest.approx(50 / 2.54)
        assert diameter_and_stems("28")[1] is None

    def test_mit_counts_the_stems_it_combines(self):
        from uscam.mit_tree_info import dbh_and_stems

        assert dbh_and_stems({"DBH1": "3", "DBH2": "4"}) == (5.0, 2)
        assert dbh_and_stems({"DBH1": "12"}) == (12.0, None)

    def test_arlington_combines_listed_stems(self):
        from usarc.arlington_county_tree_info import diameter_and_stems

        diameter, count = diameter_and_stems({"DBHIn": 4, "DBHStem1": 3, "DBHStem2": 4})
        assert (round(diameter, 6), count) == (5.0, 2)
        assert diameter_and_stems({"DBHIn": 9, "MultiStem": "Yes"}) == (9, 2)
        assert diameter_and_stems({"DBHIn": 9, "MultiStem": None}) == (9, None)
