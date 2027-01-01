"""Wikipedia's "List of individual trees", with each tree's Wikidata record.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.

The `register-individualtrees` job stages it (`register_staging/portals.py`
calls `parse_list` and `features`); the world tiles read the copy
(`shared/registers.py`) and give each tree's name and description to the
inventory tree it is, or add it as a tree of its own where the city has none
(`shared/tile_build.py add_notables`).  One that stands in no city is
published by `raw/world_trees.preql`, for the map alone.

* **The list says which trees, Wikidata says what.**  The page gives the
  membership, whether the tree still stands (its "Living" tables) and the
  species.  The point, the name and the description are Wikidata's, which is
  CC0; none of the page's prose (CC BY-SA) is copied, and the card links the
  tree's article.
* **An item has to be a tree.**  A name in the list can link a town, a park
  or a person (Tombstone, for its rosebush), and a link to a section of an
  article (`Alley Pond Park#Queens Giant`) names the article's own subject.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from shared.ingest import sanitize_species

REGISTER = "individualtrees"
LAYER = "living"
PAGE = "List of individual trees"

# The `data_source` of a listed tree no inventory holds.  One label, not one a
# city: the rows are added by ground, and no city's model has them as a partition.
DATA_SOURCE = "WIKIDATA"
# The `city` of one outside every city: a code no registry lists, so the map
# draws the tree and the bookmark stays where it was.
NO_CITY = "WORLD"

# Wikidata classes of a single tree, any one of which an item needs.
TREE_CLASSES = frozenset({
    "Q811534",  # remarkable tree
    "Q33036816",  # notable oak tree
    "Q5739210",  # heritage tree
    "Q59668787",  # pine tree
    "Q59805407",  # eucalypt tree
    "Q10855152",  # individual organism
})
_METRES_PER_DEGREE = 111_320.0
# The steps a coordinate can be written in, coarsest first: arc minutes and
# seconds, and two to four decimals.
_STEPS = (1 / 60, 0.01, 0.001, 1 / 3600, 0.0001)
_FINEST_STEP = 0.00001
# A point known no better than this is somewhere near a tree: three decimals
# (111 m) are in, two (1.1 km) are out.
MAX_PRECISION_METRES = 150.0


@dataclass(frozen=True)
class Listed:
    """A row of the page: the article its name links and its species or
    genus, if given."""

    article: str
    species: str | None


_HEADING = re.compile(r"(?m)^(==+)\s*([^=\n]+?)\s*==+\s*$")
_LINK = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]")
# A scientific name is in italics; a cell with none links its genus or species
# (`[[Acacia]]`). `[[European pear]] (''Pyrus communis'')` has both.
_TAXON = r"([A-Z][a-z]+(?: [x×])?(?: [a-z][a-z-]+)?)"
_SPECIES = (re.compile(r"''\W*" + _TAXON), re.compile(r"\[\[" + _TAXON))
# The English names the page gives alone; read as a link they would be a genus
# (`[[Coast Douglas-fir]]`, "Coast").
_ENGLISH = {
    "aspen": "Populus", "coast douglas-fir": "Pseudotsuga menziesii", "kauri": "Agathis", "live oak": "Quercus",
    "mulberry": "Morus", "oak": "Quercus", "strangler fig": "Ficus", "white oak": "Quercus alba",
}
_ENGLISH_NAME = re.compile(rf"\b({'|'.join(sorted(_ENGLISH, key=len, reverse=True))})\b", re.IGNORECASE)


def _species(cell: str) -> str | None:
    """The cell's scientific name, folded as every inventory's is."""
    italic, link = (pattern.search(cell) for pattern in _SPECIES)
    english = _ENGLISH_NAME.search(cell)
    if italic is None and english is not None:
        return _ENGLISH[english[1].lower()]
    match = italic or link
    return sanitize_species(match[1]) if match else None


def parse_list(wikitext: str) -> list[Listed]:
    """The rows of every "Living" table whose name links an article, once each."""
    found: dict[str, Listed] = {}
    parts = _HEADING.split(wikitext)
    for heading, body in zip(parts[2::3], parts[3::3]):
        if heading != "Living":
            continue
        for row in re.split(r"(?m)^\|-.*$", body):
            # Image, name, species, location, age, notes: one cell a line.
            cells = re.split(r"(?m)^\|(?![}-])", row)[1:]
            link = _LINK.search(cells[1]) if len(cells) > 2 else None
            if link is None or "#" in link[1]:
                continue
            article = link[1].strip()
            found.setdefault(article, Listed(article, _species(cells[2])))
    return list(found.values())


def _values(entity: dict, claim: str) -> list:
    return [
        s["mainsnak"]["datavalue"]["value"]
        for s in sorted(entity.get("claims", {}).get(claim, []), key=lambda s: s.get("rank") != "preferred")
        if s.get("rank") != "deprecated" and "datavalue" in s["mainsnak"]
    ]


def _english(entity: dict, field: str) -> str | None:
    return ((entity.get(field) or {}).get("en") or {}).get("value")


def tree_id(item: str) -> str:
    return f"wikidata-{item}"


def _step(degrees: float) -> float:
    return next((s for s in _STEPS if abs(degrees - round(degrees / s) * s) < 2e-7), _FINEST_STEP)


def precision_metres(point: dict) -> float:
    """How well a Wikidata point is known.  The stated precision is often a
    default (0.01 degrees on a point given to five decimals), so the digits
    count when they say more."""
    written = max(_step(point["latitude"]), _step(point["longitude"]))
    return round(min(point.get("precision") or written, written) * _METRES_PER_DEGREE, 1)


def feature(listed: Listed, article_url: str, entity: dict) -> dict | None:
    """The tree as a GeoJSON feature; None when the item is no standing tree with a point."""
    points = _values(entity, "P625")
    classes = {v.get("id") for v in _values(entity, "P31")}
    if not points or not classes & TREE_CLASSES or entity.get("claims", {}).get("P576"):  # P576: dissolved or demolished
        return None
    name = _english(entity, "labels")
    if name == listed.species:  # `Magnolia grandiflora`, a magnolia in Brooklyn
        name = None
    description = _english(entity, "descriptions")
    if not name and not description:
        return None
    point = points[0]
    precision = precision_metres(point)
    if precision > MAX_PRECISION_METRES:
        return None
    return {
        "id": entity["id"],
        "geometry": {"type": "Point", "coordinates": [point["longitude"], point["latitude"]]},
        "properties": {
            "name": name,
            "description": description and description[0].upper() + description[1:],
            "species": listed.species,
            "article": article_url,
            "precision_m": precision,
            "modified": entity.get("modified"),
        },
    }


def placed(tree: dict) -> dict:
    """A staged feature as one flat row: its id, its point and its properties."""
    longitude, latitude = tree["geometry"]["coordinates"]
    return {**tree["properties"], "tree_id": tree_id(tree["id"]), "latitude": latitude, "longitude": longitude}


def features(rows: Iterable[tuple[Listed, str, dict]]) -> list[dict]:
    """The features of (row, article address, item), one per item, in the page's order."""
    found: dict[str, dict] = {}
    for listed, url, entity in rows:
        tree = feature(listed, url, entity)
        if tree is not None:
            found.setdefault(tree["id"], tree)
    return list(found.values())
