"""The Lower Rhine towns' tree registers, from the KRZN's shared tree WFS.

The Kommunales Rechenzentrum Niederrhein (KRZN), the municipal data centre
of the Lower Rhine, serves its member towns' tree registers (Baumkataster)
from one deegree WFS, `geoservices.krzn.de/security-proxy/services/
wfs_verb_baum` ("WFS Baum"), one feature type per town: `gis:skre_baum`
(Stadt Krefeld), `gis:moer_baum` (Moers, kept by ENNI Stadt & Service
Niederrhein), and Kleve, Viersen, Xanten, Emmerich, Kevelaer, ... beside
them.  Each town's register is catalogued on GovData / Open.NRW under
Datenlizenz Deutschland – Zero – Version 2.0.

* **One request per town**, in GeoJSON (`application/geo+json`; the server
  refuses `application/json`), WGS84 longitude and latitude.  The layer is
  read whole (81,019 Krefeld features are ~25 MB) and checked against a
  `resultType=hits` count, so a truncated answer raises instead of
  publishing a shrunken town.
* **No id survives a reload.**  The feature id (`ID_SKRE_BAUM110`) is the
  server's row number, 1..N with no gaps, and the register's own
  `BAUMNUMMER` is a number within a district or a site that repeats across
  them.  So a tree is keyed on its position (`coordinate_tree_id`), and rows
  stacked on one point are dropped by the town's ingest.
* A point may come as a one-point `MultiPoint` (351 in Krefeld); its point
  is the tree's.
* **`BOTANISCHER_NAME` is the Latin name**, read by `parse_species`: a quoted
  cultivar or an unquoted capitalised word after the binomial is the cultivar
  (`Tilia vulgaris Pallida 'Typ Lappen'`, `Acer platanoides Globosum`), the
  word `Hybride` is dropped, `×` is written `x`, and `species` after a genus
  is the genus.  Names of no taxon (`neuer Baum`, a newly planted tree not
  yet identified; `unbekannt`) publish as `Unknown`; names of a stand rather
  than a tree are the town's to drop (`NOT_A_TREE`).  Double quotes and
  `*...*` mark a cultivar as single quotes do, an unclosed quote runs to the
  end, a glued cultivar (`triacanthosSkyline`) is split at its capital, a
  parenthesis (`(=T.vulgaris)`, `(Dach)`) is a note, training forms
  (`Kopf`, `geschnitten`, `Spalier`) are not cultivars, `spec.`/`sp.`/
  `species` after a genus is the genus, and a German fruit name standing for
  the genus (`Apfel "Jonagold"`) is its species.

* **Some layers only export GML.**  A layer holding even one
  `MultiGeometry` (Viersen) is refused as GeoJSON ("Could not export multi
  geometry"), so `town_features_gml` reads it as GML 3.2 in its native
  EPSG:25832 and converts each point with `shared/utm.py`, giving features of
  the same shape.  The text the server writes has its umlauts replaced by
  U+FFFD (`Ro\ufffdkastanie`) in every format, so only Latin names are read.
* A multi-point (or multi-geometry of points) whose members coincide is one
  tree at that point; one whose members differ is several positions for one
  row and has no point (`point` returns None).

There is no edit date on any layer and the service answers with no
Last-Modified, so a town's probe is a fixed date and its weekly OSM extract
is what re-reads the register (Norderstedt's arrangement).
"""

from __future__ import annotations

import re
import sys

import xml.etree.ElementTree as ET

import pyarrow as pa

from shared.ingest import (
    cm_to_inches,
    coordinate_key,
    coordinate_tree_id,
    get_json_with_retry,
    get_with_retry,
    parse_plant_date_year,
)
from shared.utm import utm32_to_wgs84

WFS_URL = "https://geoservices.krzn.de/security-proxy/services/wfs_verb_baum"
OUTPUT_FORMAT = "application/geo+json"
TIMEOUT = 300

# A point recorded for a stand, a wood or a mixture, not one tree.
NOT_A_TREE = frozenset({
    "bestand",
    "geschlossener bestand",
    "forst",
    "verschiedene",
    "verschiedene baumarten",
    "baumgruppe",
    "gemischte baumgruppe",
    # The tree is gone, or the site is empty (`Frei`): a site, not a tree.
    "nicht mehr vorhanden",
    "nicht vorhanden",
    "frei",
    "sträucher",  # shrubs (Emmerich)
})
# Names of no taxon: a tree, species unrecorded.
UNNAMED = frozenset({
    "neuer baum",
    "unbekannt",
    "laubbaum unbekannt",
    "nadelbaum unbekannt",
    "aa laubbaum unbekannt",
    "ab nadelbaum unbekannt",
    "obst",  # a fruit tree
})
# Words after a name that say how the tree is trained or what it is, not
# which cultivar: a pollard (`Salix Kopf`), a pruned or espaliered tree.
FORM_WORDS = frozenset({
    "hybride", "hybriden", "kopf", "geschnitten", "spalier",
    # A note on the epithet, not a cultivar: `Prunus avium aggregat`, `Tilia
    # euchlora selektion` (Emmerich).
    "aggregat", "selektion",
})
# `spec.` after a genus: a tree known to its genus.
GENUS_ONLY = frozenset({"spec.", "spec", "sp.", "sp", "spp.", "spp", "species"})
# A genus glued to `spec.` and cut short (`Betulspec.`, Kevelaer, Issum,
# Schwalmtal and Bedburg-Hau): the whole name is the genus.
GLUED_GENUS = {"betulspec.": "Betula"}
ABBREVIATED_EPITHETS = {"com.": "communis", "av.": "avium", "av": "avium"}
# German fruit names written where the Latin name belongs (Viersen's orchards).
GERMAN_NAMES = {
    "apfel": ("Malus", "domestica"),
    "birne": ("Pyrus", "communis"),
    "mirabelle": ("Prunus", "domestica"),
}
# Lower-case words that open a cultivar, not an epithet (`Malus van Eseltine`,
# and Kleve's `Malus eseltine`).
_PARTICLES = frozenset({"van", "von", "de", "eseltine"})

_QUOTES = str.maketrans({
    "‘": "'", "’": "'", "`": "'", "´": "'", "„": "'", "“": "'", "”": "'",
    '"': "'", "*": "'", ",": " ", "\ufffd": None,
})
_PARENS = re.compile(r"\([^)]*\)")
# `triacanthosSkyline`, `cordataGlenleven`: a cultivar glued to its epithet.
_GLUED = re.compile(r"(?<=[a-z])(?=[A-Z])")
# `'Paul's Scarlet'`: an apostrophe inside the cultivar.
_QUOTED = re.compile(r"'((?:[^']|'s\b)*)'")


def _params(type_name: str, **extra) -> dict[str, str]:
    params = {
        "SERVICE": "WFS",
        "VERSION": "2.0.0",
        "REQUEST": "GetFeature",
        "TYPENAMES": type_name,
    }
    params.update(extra)
    return params


def feature_count(type_name: str) -> int:
    """`numberMatched` from a hits request (the server answers it in GML)."""
    text = get_with_retry(WFS_URL, params=_params(type_name, RESULTTYPE="hits"), timeout=TIMEOUT).text
    match = re.search(r'numberMatched="(\d+)"', text)
    if not match:
        raise RuntimeError(f"KRZN {type_name}: resultType=hits returned no numberMatched")
    return int(match.group(1))


def town_features(type_name: str) -> list[dict]:
    """Every feature of one town's layer, checked complete."""
    expected = feature_count(type_name)
    payload = get_json_with_retry(
        WFS_URL, params=_params(type_name, outputFormat=OUTPUT_FORMAT), timeout=TIMEOUT
    )
    features = payload.get("features")
    if not isinstance(features, list) or not features:
        raise RuntimeError(f"KRZN {type_name}: the layer came back empty")
    if len(features) != expected:
        raise RuntimeError(
            f"KRZN {type_name}: {len(features)} features returned of {expected} matched; "
            "the server truncated the response"
        )
    print(f"KRZN {type_name}: {len(features)} features", file=sys.stderr)
    return features


_GML = "{http://www.opengis.net/gml/3.2}"
_WFS = "{http://www.opengis.net/wfs/2.0}"
GEOMETRY_FIELD = "GEOMETRY"
# EPSG:25832 window around the Lower Rhine, wide enough for any member town:
# its job is to tell metres from degrees, not to bound a town.  A point
# outside it is a slip in one row (Viersen has 8 eastings with an extra
# leading digit, 3317423.234) and has no point; more than this share of them
# is the layer's coordinate system changing, and refuses the read.
_EASTINGS = (250_000.0, 400_000.0)
_NORTHINGS = (5_600_000.0, 5_800_000.0)
MAX_OUTSIDE_SHARE = 0.01


def town_features_gml(type_name: str) -> list[dict]:
    """Every feature of one town's layer from GML 3.2, checked complete.

    For a layer the server will not write as GeoJSON.  Each feature comes back
    in GeoJSON's shape, `{"properties": {...}, "geometry": {...}}`, with WGS84
    longitude and latitude, and with every property a string or None.
    """
    expected = feature_count(type_name)
    response = get_with_retry(
        WFS_URL, params=_params(type_name, SRSNAME="urn:ogc:def:crs:EPSG::25832"), timeout=TIMEOUT
    )
    root = ET.fromstring(response.content)
    if root.tag.endswith("ExceptionReport"):
        raise RuntimeError(f"KRZN {type_name}: the server refused the request: {response.text[:300]}")
    features = [gml_feature(member[0]) for member in root.iter(f"{_WFS}member") if len(member)]
    outside = sum(1 for f in features if (f["geometry"] or {}).get("type") == OUTSIDE)
    if outside > MAX_OUTSIDE_SHARE * len(features):
        raise RuntimeError(
            f"KRZN {type_name}: {outside} of {len(features)} points are not EPSG:25832 "
            "eastings and northings on the Lower Rhine; the layer's coordinate system changed"
        )
    if outside:
        print(f"KRZN {type_name}: {outside} point(s) outside the EPSG:25832 window have no point", file=sys.stderr)
    if not features:
        raise RuntimeError(f"KRZN {type_name}: the layer came back empty")
    if len(features) != expected:
        raise RuntimeError(
            f"KRZN {type_name}: {len(features)} features returned of {expected} matched; "
            "the server truncated the response"
        )
    print(f"KRZN {type_name}: {len(features)} features (GML)", file=sys.stderr)
    return features


OUTSIDE = "OutsideWindow"


def _in_window(easting: float, northing: float) -> bool:
    return _EASTINGS[0] <= easting <= _EASTINGS[1] and _NORTHINGS[0] <= northing <= _NORTHINGS[1]


def gml_feature(element: ET.Element) -> dict:
    """One GML feature as a GeoJSON-shaped dict (points in lon, lat)."""
    properties: dict[str, str | None] = {}
    geometry: dict | None = None
    for child in element:
        field = child.tag.rsplit("}", 1)[-1]
        if field != GEOMETRY_FIELD:
            properties[field] = child.text
            continue
        if child.find(f".//{_GML}posList") is not None:
            geometry = {"type": "Other", "coordinates": None}
            continue
        positions = [tuple(float(v) for v in pos.text.split()[:2]) for pos in child.iter(f"{_GML}pos")]
        if not all(_in_window(*p) for p in positions):
            geometry = {"type": OUTSIDE, "coordinates": None}
            continue
        coordinates = [list(reversed(utm32_to_wgs84(*p))) for p in positions]
        if len(coordinates) == 1:
            geometry = {"type": "Point", "coordinates": coordinates[0]}
        elif coordinates:
            geometry = {"type": "MultiPoint", "coordinates": coordinates}
    return {"properties": properties, "geometry": geometry}


def _lon_lat(coords) -> tuple[float, float] | None:
    if not isinstance(coords, list) or len(coords) < 2 or coords[0] is None or coords[1] is None:
        return None
    return float(coords[0]), float(coords[1])


def point(feature: dict) -> tuple[float, float] | None:
    """(lon, lat) of a Point, or of a MultiPoint whose members coincide.

    A MultiPoint whose members are different positions is not one tree's
    point, so it is None, as is any other geometry.
    """
    geometry = feature.get("geometry") or {}
    coords = geometry.get("coordinates")
    if geometry.get("type") == "Point":
        return _lon_lat(coords)
    if geometry.get("type") != "MultiPoint" or not isinstance(coords, list) or not coords:
        return None
    points = [_lon_lat(c) for c in coords]
    if any(p is None for p in points) or len({coordinate_key(*p) for p in points}) != 1:
        return None
    return points[0]


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def is_stand(value) -> bool:
    text = clean(value)
    return text is not None and text.lstrip("*").strip().lower() in NOT_A_TREE


def parse_species(value) -> tuple[str | None, str | None]:
    """The Latin name and the cultivar, apart; (None, None) for no taxon."""
    text = clean(value)
    if text is None or text.lower() in UNNAMED:
        return None, None
    if text.lower() in GLUED_GENUS:
        return GLUED_GENUS[text.lower()], None
    text = text.translate(_QUOTES).replace("×", " x ")
    text = _GLUED.sub(" ", _PARENS.sub(" ", text))
    cultivar = None
    quoted = _QUOTED.search(text)
    if quoted:
        cultivar = clean(quoted.group(1))
        text = text[: quoted.start()]
    elif "'" in text:
        # An unclosed quote (`Malus "Elstar`): the cultivar runs to the end.
        text, _, rest = text.partition("'")
        cultivar = clean(rest)
    words = [w for w in text.split() if w.lower() not in FORM_WORDS]
    if not words:
        return None, cultivar
    if words[0].islower():
        words[0] = words[0].capitalize()
    german = GERMAN_NAMES.get(words[0].lower())
    if german:
        words = [*german, *words[1:]]
    name, rest = [words[0]], words[1:]
    if rest and rest[0].lower() in GENUS_ONLY:
        rest = rest[1:]
    if rest and rest[0] == "x":
        name.append("x")
        rest = rest[1:]
    if rest and rest[0] in ABBREVIATED_EPITHETS:
        name.append(ABBREVIATED_EPITHETS[rest[0]])
        rest = rest[1:]
    elif rest and rest[0][:1].islower() and rest[0] not in _PARTICLES:
        name.append(rest[0])
        rest = rest[1:]
    if name[-1] == "x":
        name.pop()
    if rest and (rest[0][:1].isupper() or rest[0] in _PARTICLES):
        unquoted = " ".join(rest)
        cultivar = f"{unquoted} {cultivar}" if cultivar else unquoted
        rest = []
    return " ".join(name + rest), cultivar


def positive(value) -> float | None:
    """A measurement; 0, blank or negative is unrecorded."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    number = float(value)
    return number if number > 0 else None


# The schema Krefeld, Kleve and Viersen share: the Latin name, the trunk
# diameter in centimetres, the crown diameter in metres, and `STAMMHOEHE`,
# the clear-trunk height up to the crown (not the tree's height, not mapped).
TRUNK_FIELDS = ("BOTANISCHER_NAME", "STAMMDURCHMESSER", "KRONENDURCHMESSER")


def trunk_layer_table(features: list[dict], *, city_code: str, id_prefix: str, label: str) -> pa.Table:
    """A trunk-schema layer as tree rows: stands dropped, keyed on position."""
    props0 = features[0].get("properties") or {}
    missing = set(TRUNK_FIELDS) - set(props0)
    if missing:
        raise RuntimeError(f"{label}: the layer is missing field(s) {sorted(missing)}")

    columns: dict[str, list] = {
        k: [] for k in ("tree_id", "species", "cultivar", "latitude", "longitude",
                        "diameter_at_breast_height", "crown_width_m")
    }
    dropped = {"stand": 0, "no_point": 0}
    for feature in features:
        props = feature.get("properties") or {}
        name = props.get("BOTANISCHER_NAME")
        if is_stand(name):
            dropped["stand"] += 1
            continue
        position = point(feature)
        if position is None:
            dropped["no_point"] += 1
            continue
        lon, lat = position
        species, cultivar = parse_species(name)
        diameter = positive(props.get("STAMMDURCHMESSER"))
        columns["tree_id"].append(coordinate_tree_id(id_prefix, lon, lat))
        columns["species"].append(species)
        columns["cultivar"].append(cultivar)
        columns["latitude"].append(lat)
        columns["longitude"].append(lon)
        columns["diameter_at_breast_height"].append(cm_to_inches(diameter) if diameter else None)
        columns["crown_width_m"].append(positive(props.get("KRONENDURCHMESSER")))
    print(
        f"{label}: dropped {dropped['stand']} stand row(s) and "
        f"{dropped['no_point']} with no point",
        file=sys.stderr,
    )
    n = len(columns["tree_id"])
    return pa.table(
        {
            "tree_id": pa.array(columns["tree_id"], type=pa.string()),
            "city": pa.array([city_code] * n, type=pa.string()),
            "species": pa.array(columns["species"], type=pa.string()),
            "cultivar": pa.array(columns["cultivar"], type=pa.string()),
            "plant_date": pa.nulls(n, type=pa.date32()),
            "latitude": pa.array(columns["latitude"], type=pa.float64()),
            "longitude": pa.array(columns["longitude"], type=pa.float64()),
            "diameter_at_breast_height": pa.array(columns["diameter_at_breast_height"], type=pa.float64()),
            "crown_width_m": pa.array(columns["crown_width_m"], type=pa.float64()),
        }
    )


# The schema Xanten, Emmerich, Kevelaer, Issum, Schwalmtal and Bedburg-Hau
# share: the Latin name, `STAMMDURCHMESSER` the trunk diameter in centimetres
# (`UMFANG`, the girth, is pi times it and is not mapped), `BAUMHOEHE` the
# height in metres, `KRONENDURCHMESSER` the crown diameter in metres,
# `PFLANZJAHR` the planting year and `GEFAELLT` = 1 a felled tree.  A 0 or
# blank measurement is unrecorded.  The server omits a null field from a
# feature, so the fields are checked over the whole layer, not its first row.
# `BAUMART` (the German name), `ALTERSPHASE` and `STRASSE` are not mapped.
FULL_FIELDS = (
    "BOTANISCHER_NAME", "STAMMDURCHMESSER", "BAUMHOEHE", "KRONENDURCHMESSER", "PFLANZJAHR", "GEFAELLT",
)
FELLED = 1


def full_layer_table(features: list[dict], *, city_code: str, id_prefix: str, label: str) -> pa.Table:
    """A full-schema layer as tree rows: felled trees and stands dropped, keyed on position."""
    present = {k for f in features for k in (f.get("properties") or {})}
    missing = set(FULL_FIELDS) - present
    if missing:
        raise RuntimeError(f"{label}: the layer is missing field(s) {sorted(missing)}")
    felled_values = {(f.get("properties") or {}).get("GEFAELLT") for f in features}
    if not felled_values <= {0, FELLED, None}:
        raise RuntimeError(f"{label}: GEFAELLT holds {sorted(map(str, felled_values))}, not 0 or 1")

    columns: dict[str, list] = {
        k: [] for k in ("tree_id", "species", "cultivar", "plant_date", "latitude", "longitude",
                        "diameter_at_breast_height", "height_m", "crown_width_m")
    }
    dropped = {"felled": 0, "stand": 0, "no_point": 0}
    for feature in features:
        props = feature.get("properties") or {}
        if props.get("GEFAELLT") == FELLED:
            dropped["felled"] += 1
            continue
        name = props.get("BOTANISCHER_NAME")
        if is_stand(name):
            dropped["stand"] += 1
            continue
        position = point(feature)
        if position is None:
            dropped["no_point"] += 1
            continue
        lon, lat = position
        species, cultivar = parse_species(name)
        diameter = positive(props.get("STAMMDURCHMESSER"))
        columns["tree_id"].append(coordinate_tree_id(id_prefix, lon, lat))
        columns["species"].append(species)
        columns["cultivar"].append(cultivar)
        columns["plant_date"].append(parse_plant_date_year(props.get("PFLANZJAHR")))
        columns["latitude"].append(lat)
        columns["longitude"].append(lon)
        columns["diameter_at_breast_height"].append(cm_to_inches(diameter) if diameter else None)
        columns["height_m"].append(positive(props.get("BAUMHOEHE")))
        columns["crown_width_m"].append(positive(props.get("KRONENDURCHMESSER")))
    print(
        f"{label}: dropped {dropped['felled']} felled tree(s), {dropped['stand']} "
        f"stand row(s) and {dropped['no_point']} with no point",
        file=sys.stderr,
    )
    n = len(columns["tree_id"])
    return pa.table(
        {
            "tree_id": pa.array(columns["tree_id"], type=pa.string()),
            "city": pa.array([city_code] * n, type=pa.string()),
            "species": pa.array(columns["species"], type=pa.string()),
            "cultivar": pa.array(columns["cultivar"], type=pa.string()),
            "plant_date": pa.array(columns["plant_date"], type=pa.date32()),
            "latitude": pa.array(columns["latitude"], type=pa.float64()),
            "longitude": pa.array(columns["longitude"], type=pa.float64()),
            "diameter_at_breast_height": pa.array(columns["diameter_at_breast_height"], type=pa.float64()),
            "height_m": pa.array(columns["height_m"], type=pa.float64()),
            "crown_width_m": pa.array(columns["crown_width_m"], type=pa.float64()),
        }
    )
