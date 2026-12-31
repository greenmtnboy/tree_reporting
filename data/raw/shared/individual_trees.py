"""Wikipedia's "List of individual trees", with each tree's Wikidata record.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.

The `register-individualtrees` job stages it (`register_staging/portals.py`
calls `parse_list` and `features`); the world tiles read the copy
(`shared/registers.py`) and lend each tree's name and description to the
inventory tree it is (`shared/tile_build.py attach_notables`), in whichever
city it stands.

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

# Wikidata classes of a single tree, any one of which an item needs.
TREE_CLASSES = frozenset({
    "Q811534",  # remarkable tree
    "Q33036816",  # notable oak tree
    "Q5739210",  # heritage tree
    "Q59668787",  # pine tree
    "Q59805407",  # eucalypt tree
    "Q10855152",  # individual organism
})
# A coordinate with no stated precision: four decimals, about 11 m.
DEFAULT_PRECISION_DEGREES = 0.0001
_METRES_PER_DEGREE = 111_320.0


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


def _species(cell: str) -> str | None:
    """The cell's scientific name, folded as every inventory's is."""
    match = next((m for m in (pattern.search(cell) for pattern in _SPECIES) if m), None)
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
    return {
        "id": entity["id"],
        "geometry": {"type": "Point", "coordinates": [point["longitude"], point["latitude"]]},
        "properties": {
            "name": name,
            "description": description and description[0].upper() + description[1:],
            "species": listed.species,
            "article": article_url,
            "precision_m": round((point.get("precision") or DEFAULT_PRECISION_DEGREES) * _METRES_PER_DEGREE, 1),
            "modified": entity.get("modified"),
        },
    }


def features(rows: Iterable[tuple[Listed, str, dict]]) -> list[dict]:
    """The features of (row, article address, item), one per item, in the page's order."""
    found: dict[str, dict] = {}
    for listed, url, entity in rows:
        tree = feature(listed, url, entity)
        if tree is not None:
            found.setdefault(tree["id"], tree)
    return list(found.values())
