"""France's protected buildings (the Ministry of Culture's Merimee export).

NOT a uv inline script -- a regular importable module.  The ministry publishes
one CSV of the whole country, about 100 MB; the `register-merimee` job reads
it and the cities read the columns below from the staged copy
(`shared.registers`), each keeping its own department and communes.
"""

from __future__ import annotations

from collections.abc import Iterator

from shared.registers import staged_features

LAYER = "merimee"
COLUMNS = (
    "Reference",
    "Titre_editorial_de_la_notice",
    "Denomination_de_l_edifice",
    "Adresse_forme_editoriale",
    "Commune_forme_editoriale",
    "Commune_forme_index",
    "COG_Insee_lors_de_la_protection",
    "Departement_format_numerique",
    "Date_et_typologie_de_la_protection",
    "coordonnees_au_format_WGS84",
)


def protected_buildings() -> Iterator[dict]:
    """The export's records, in its order."""
    for feature in staged_features("merimee", LAYER):
        yield feature["properties"]
