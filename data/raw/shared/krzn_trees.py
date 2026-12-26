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
  than a tree are the town's to drop (`NOT_A_TREE`).

There is no edit date on any layer and the service answers with no
Last-Modified, so a town's probe is a fixed date and its weekly OSM extract
is what re-reads the register (Norderstedt's arrangement).
"""

from __future__ import annotations

import re
import sys

from shared.ingest import get_json_with_retry, get_with_retry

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
})
# Names of no taxon: a tree, species unrecorded.
UNNAMED = frozenset({"neuer baum", "unbekannt"})

_QUOTES = str.maketrans({"‘": "'", "’": "'", "`": "'", "´": "'", "„": "'", "“": "'", "”": "'"})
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


def point(feature: dict) -> tuple[float, float] | None:
    """(lon, lat) of a Point or a one-point MultiPoint; None otherwise."""
    geometry = feature.get("geometry") or {}
    coords = geometry.get("coordinates")
    if geometry.get("type") == "MultiPoint" and isinstance(coords, list) and len(coords) == 1:
        coords = coords[0]
    elif geometry.get("type") != "Point":
        return None
    if not isinstance(coords, list) or len(coords) < 2 or coords[0] is None or coords[1] is None:
        return None
    return float(coords[0]), float(coords[1])


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def is_stand(value) -> bool:
    text = clean(value)
    return text is not None and text.lower() in NOT_A_TREE


def parse_species(value) -> tuple[str | None, str | None]:
    """The Latin name and the cultivar, apart; (None, None) for no taxon."""
    text = clean(value)
    if text is None or text.lower() in UNNAMED:
        return None, None
    text = text.translate(_QUOTES).replace("×", " x ")
    cultivar = None
    quoted = _QUOTED.search(text)
    if quoted:
        cultivar = clean(quoted.group(1))
        text = text[: quoted.start()]
    words = [w for w in text.split() if w.lower() != "hybride"]
    if not words:
        return None, cultivar
    name, rest = [words[0]], words[1:]
    if rest and rest[0] == "x":
        name.append("x")
        rest = rest[1:]
    if rest and rest[0][:1].islower():
        name.append(rest[0])
        rest = rest[1:]
    if name[-1] == "x":
        name.pop()
    if rest and rest[0][:1].isupper():
        unquoted = " ".join(rest)
        cultivar = f"{unquoted} {cultivar}" if cultivar else unquoted
        rest = []
    return " ".join(name + rest), cultivar
