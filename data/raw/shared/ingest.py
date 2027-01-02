"""
Shared helpers for city ingest scripts (tree_info.py / landmarks.py).

NOT a uv inline script — this is a regular importable module.
Scripts that only use non-HTTP helpers need pyarrow and pytrilogy; requests is only needed when calling the HTTP helper functions below.

Usage in each city script:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from shared.ingest import enforce_tree_schema, normalize_species, ...
"""

from __future__ import annotations

import io
import math
import os
import re
import struct
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from typing import TYPE_CHECKING

import pyarrow as pa
from shared import city_registry
from trilogy.io import ContractError, Filter, run

from shared.boundary import boundary_codes, city_boundary, has_boundary
from shared.diameters import (
    STEM_COUNT_MAX,
    DbhFloorPolicy,
    clear_aged_dbh_floor,
    clear_over_species_ceiling,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    import requests


# ---------------------------------------------------------------------------
# Species normalisation
# ---------------------------------------------------------------------------

def normalize_species(s: str | None) -> str | None:
    """Capitalize first word, lowercase the rest.  Strip '::' or ' - ' suffixes.

    Returns None for blank / None input.

    Examples:
        "platanus x hispanica"          -> "Platanus x hispanica"
        "Platanus :: London Plane"      -> "Platanus"
        "Quercus robur - English Oak"   -> "Quercus robur"
    """
    if not s or not s.strip():
        return None
    # Strip any common-name suffix separated by "::" or " - "
    for sep in ("::", " - "):
        if sep in s:
            s = s.split(sep)[0]
    parts = s.strip().split()
    if not parts:
        return None
    return " ".join([parts[0].capitalize()] + [p.lower() for p in parts[1:]])


def normalize_species_parts(genus: str | None, epithet: str | None) -> str | None:
    """Combine genus + epithet into a normalised scientific name.

    Genus is capitalised; epithet is lowercased.  Returns None when genus is
    absent or blank (epithet-only is meaningless).

    Examples:
        ("Platanus", "hispanica") -> "Platanus hispanica"
        ("QUERCUS", "ROBUR")     -> "Quercus robur"
        (None, "robur")          -> None
        ("Quercus", None)        -> "Quercus"
    """
    g = (genus or "").strip()
    e = (epithet or "").strip()
    if not g:
        return None
    parts = [g.capitalize()]
    if e:
        parts.append(e.lower())
    return " ".join(parts)


def _strip_diacritics(s: str) -> str:
    """Drop combining accents from *s*, leaving the hybrid mark alone.

    A scientific name is ASCII by convention -- the botanical code requires
    non-Latin characters to be transliterated -- so an accent is a sign the
    value came from a common name in the portal's own language, or from a typo.
    Stripping it lets one rule catch both: "Mālus" becomes the real genus
    "Malus", and "Néflier" becomes "Neflier", which _NON_TAXON_REWRITES then
    recognises as the French for medlar.  U+00D7 (×) is not a combining
    character, so the hybrid mark survives untouched.
    """
    return "".join(
        ch
        for ch in unicodedata.normalize("NFD", s)
        if not unicodedata.combining(ch)
    )


# Inventory placeholders that several portals use for an empty or
# unidentifiable planting site.  They are not taxa and must never reach the
# `species` key, where they would be handed to the enrichment LLM every run.
_SPECIES_PLACEHOLDERS = frozenset(
    {
        "unknown", "unknown tree", "unknown tree species", "unbekannt",
        "onbekend", "onbekend (algemeen)", "no identificado", "unidentified",
        "unidentified unidentified", "undetermined", "not identified",
        "none", "n/a", "na", "nvt", "other", "vacant", "dead", "stump",
        "empty", "tree", "trees", "tree(s)", "arbol", "árbol", "arbre",
        "boom", "baum", "privet", "--", "-",
        # Inventories that record "we planted a mix here" rather than a taxon.
        "mixed", "misc", "no",
        # New Westminster's, where the surveyor recorded a genus and left the
        # species open ("Magnolia to be determined", "Magnolia undefined",
        # "Tbd") or gave up on a stretch of road ("Various Species Along Road").
        "to be determined", "tbd", "undefined", "various",
        # Alberta's asset systems, where a species was never recorded.  These
        # describe the *record*, not the site, so they are Unknown rather than
        # not-a-tree: there is a tree there and nobody wrote down what it is.
        "not available", "not suitable",
        # The same thing in French, from the Quebec portals.  "Divers" is
        # Montreal's "various" (619 rows) and reads as a genus if left alone;
        # "Essence a determiner" is Quebec City's "species to be identified",
        # and "Autre espece" Longueuil's "other species" (685 rows), which
        # survives the shape rules as a plausible-looking two-word binomial.
        "divers", "essence a determiner", "autre espece",
        # A portal that wrote the *rank* where the epithet goes.  In epithet
        # position "genus" truncates to the genus, which is what the source
        # actually recorded; left alone `Viburnum genus` reads as a binomial,
        # and being two edits from `Viburnum tinus` it is exactly the shape
        # that invites a wrong fold.
        "genus", "species", "spp", "sp",
    }
)

# Values that say the *site* holds no tree at all: an empty planting pit, a
# stump, a scheduled or vacant planting site.  Different in kind from the
# placeholders above -- "Unknown" means there is a tree and the source could
# not name it; "Vacant" means there is nothing to put on a map.  Rows carrying
# one are dropped by enforce_tree_schema rather than published as
# UNKNOWN_SPECIES.  Several ingests already drop the same records from a
# dedicated column (Amsterdam's `Stobbe` record type, Brookline's `IsStump`,
# Burlington's site type, Denver's `_` prefix, LA's NOT_A_TREE_NAMES); this
# catches the portals that only say so in the species field, SF above all
# ("Vacant site medium", "Scheduled Planting Site - Spring 2026").
#
# The second group is San Francisco's, found while checking whether its portal
# flags a removed tree -- it does not, and these are what it says instead.  A
# "Potential Site" is a spot the city has assessed and not planted, which is
# "Vacant" by another name; it read as a plausible binomial ("Potential site")
# and so reached the enrichment queue and the map, 149 dots' worth.  `Basin`,
# `pave` and `Landscape Plants` describe the pit, the paving over it and a bed
# of shrubs, none of which is a tree at a point.
_NOT_A_TREE_MARKERS = frozenset(
    {"vacant", "stump", "empty", "empty pit", "planting site", "stobbe",
     "potential site", "landscape plants", "basin", "basins", "pave", "paved"}
)
_NOT_A_TREE_PREFIXES = (
    "vacant", "stump", "empty pit", "planting site", "scheduled planting",
    "potential site",
    # "Paved over", "Paved temp", "Pavedtemp" -- a site the city tarmacked.
    # The prefix is "paved" and not "pave" on purpose: *Pavetta* is a real
    # genus of some 400 species, and a shared filter must not eat one.
    "paved",
)
_NOT_A_TREE_SUBSTRINGS = ("planting site", "empty pit")


def is_not_a_tree(value: str | None) -> bool:
    """True when a species value records an empty site rather than a tree.

    Examples:
        "Vacant"                                -> True
        "Vacant site medium"                    -> True
        "Scheduled Planting Site - Spring 2026" -> True
        "Empty pit/planting site"               -> True
        "Stump"                                 -> True
        "Potential Site"                        -> True
        "Basin(s)"                              -> True
        "Unknown"                               -> False  (a tree, unnamed)
        "Tree(s)"                               -> False  (a tree, unnamed)
        "Dead tree"                             -> False  (a tree, dead)
        "Acer rubrum"                           -> False
    """
    s = normalize_species(value)
    if s is None:
        return False
    s = _strip_diacritics(s).lower()
    # A portal that pluralises a site marker in parentheses -- SF writes
    # "Basin(s)" -- is naming the same thing.  Safe to strip before matching
    # because the one value that *keeps* its parenthetical, "Tree(s)", reduces
    # to "tree", which is not a marker: an unnamed tree stays a tree.
    s = s.replace("(s)", "").strip()
    if s in _NOT_A_TREE_MARKERS:
        return True
    if any(s.startswith(p) for p in _NOT_A_TREE_PREFIXES):
        return True
    return any(sub in s for sub in _NOT_A_TREE_SUBSTRINGS)


# English common-name nouns that never occur as a Latin specific epithet.  A
# two-word value ending in one of these is a common name ("Pin oak", "Red
# maple"), not a binomial.  Genus-shaped entries (magnolia, catalpa) are safe
# here because they are only ever tested in *epithet* position.
_COMMON_NAME_NOUNS = frozenset(
    {
        "oak", "maple", "elm", "ash", "pine", "spruce", "fir", "cedar",
        "cherry", "plum", "birch", "beech", "linden", "locust", "willow",
        "poplar", "hawthorn", "dogwood", "sycamore", "walnut", "hickory",
        "gum", "holly", "plane", "tree", "palm", "cypress", "hemlock",
        "larch", "alder", "aspen", "buckeye", "chestnut", "catalpa",
        "redbud", "pear", "apple", "crabapple", "magnolia", "ginkgo",
        "juniper", "yew", "laurel", "sweetgum", "cottonwood", "boxelder",
        "fruit", "flower", "fleur", "shrub", "hedge",
    }
)

# Values that survive every structural rule below and are still not taxa.
#
# The rules above are shape-based -- they can see that "Serviceberry or
# dogwood?" is free text and that "Amel. laevis" has an abbreviated genus.
# What they cannot see is that "Japonica" is a specific epithet whose genus was
# dropped upstream, or that "Kastanie" is German for chestnut: both are a
# single capitalised Latin-looking word, exactly like a real genus.  Deciding
# those needs a list of names, and the only honest place to get one is the
# published data -- every entry here was observed in the fourteen wired
# inventories.
#
# The value is the genus to keep, or None when there is none to keep.  A
# source that recorded "Callistemon king" still told us the genus, and merging
# that into UNKNOWN_SPECIES throws away a fact it did record; "Tai haku" is a
# cherry cultivar with no genus attached and has nothing to keep.
#
# Nothing here is a judgement call about a *taxon* -- a value belongs in this
# map only when it names no genus at all.  A misspelled binomial
# ("Crataegus monogna", "Sequioa sempervirens") is a real name badly typed and
# stays out: the enrichment step resolves those, and dropping them to Unknown
# would lose a tree we can identify.
_NON_TAXON_REWRITES: dict[str, str | None] = {
    # Specific epithets that reached the species column with the genus lost.
    "acerifolia": None, "anagynroides": None, "antarctica": None,
    "arizonica": None, "bignonioides": None, "bilboa": None, "biloba": None,
    "colurna": None, "communis": None, "daniellii": None, "dasystyla": None,
    "davidii": None, "glabra": None, "intermedia": None, "involucrata": None,
    "japonica": None, "negundo": None, "nigra": None, "obliqua": None,
    "angustifolia": None, "cornuta": None, "globosum": None,
    "hamabo": None, "koto": None, "pendula": None, "pseudoacacia": None,
    "orientalis": None, "persica": None, "phillus": None,
    "phillyreoides": None, "pungens": None, "robor": None, "serrulata": None,
    "siliquastrum": None, "szechuanica": None, "trichotomum": None,
    # English common names and the adjectives that qualify them, standing on
    # their own.  ("Oak" and friends are in _COMMON_NAME_NOUNS too, but that
    # set is only ever tested in epithet position -- see the note there.)
    "anders": None, "austrian": None, "birch": None, "blue": None,
    "burning": None, "callery": None, "cedar": None, "chestnut": None,
    "common": None, "eastern": None, "eucalypt": None, "fir": None,
    "fruit": None, "green": None, "greengage": None, "japanese": None,
    "kentucky": None, "lombardy": None, "mullberry": None, "nordman": None,
    "norway": None, "oak": None, "ontario": None, "pear": None, "red": None,
    "redwood": None, "siberian": None, "thornless": None, "white": None,
    "willow": None,
    # Prairie-Canadian names that do name a genus, so the genus is kept.  Same
    # shape as "Callistemon king" below: the source recorded something real,
    # it just recorded it in English.
    "chokecherry": "Prunus",   # Prunus virginiana
    "mayday": "Prunus",        # Prunus padus, the mayday tree
    "crabapple": "Malus",
    # Halifax identifies 7,700 trees to genus only and writes the genus with a
    # "(genus)" suffix.  Twenty-nine of the thirty spellings are real genera
    # and pass straight through; "Elm (genus)" is the English name, and elm is
    # Ulmus and nothing else, so the genus is kept -- the same call
    # "orme prive" gets below.
    "elm": "Ulmus",
    # Kelowna writes the English name in its `Genus` column on 21 rows.  A
    # juniper is Juniperus and nothing else, so the genus is kept.
    "juniper": "Juniperus",
    # Rows that describe the *record* rather than a tree.  Victoria marks a
    # tree it does not own as "Private Tree" (78 rows) and Kingston marks a
    # grouped location "Centroid" with the common name "Central data point"
    # (24); New Westminster has one row that is a work order someone typed
    # into the species field.  Each names no taxon, so there is no genus to
    # keep -- but a tree *is* there, which is why these become Unknown rather
    # than being dropped as an empty site.
    "private": None, "centroid": None, "remove": None,
    # The same thing in the languages the wired cities publish in.  Accents are
    # already stripped by the time this is consulted, so the keys are ASCII.
    "birke": None,          # de: birch
    "fleur": None,          # fr: flower
    "haselnuss": None,      # de: hazel
    "kastanie": None,       # de: chestnut
    "kiefer": None,         # de: pine
    "kirsche": None,        # de: cherry
    "klarapfel": None,      # de: an apple cultivar
    "linde": None,          # de: linden
    "neflier": None,        # fr: medlar
    "susskirsche": None,    # de: sweet cherry
    # Quebec City records some privately-owned trees by common name and
    # ownership rather than by taxon.  "Orme" names a genus and keeps it, the
    # same call "Callistemon king" gets; "Conifere" is a growth habit spanning
    # several families and names none.
    "orme prive": "Ulmus",  # fr: private elm
    "conifere prive": None,  # fr: private conifer
    # Multi-word common names and free text with no genus in them.
    "campestre licenco": None,
    "eastern white": None,
    "european horse": None,
    "evergreen holm": None,
    "gewone esdoorn": None,   # nl: sycamore maple
    "heaven scent": None,
    "james grieve": None,
    "northern red": None,
    "pin maritime": None,     # fr: maritime pine
    "scheduled planting": None,
    "sunset boulevard": None,
    "tai haku": None,
    "uknown taxus": None,
    "winter flowering": None,
    # A real genus followed by a cultivar name or a truncated note.  The genus
    # is real information and is kept.
    "callistemon king": "Callistemon",
    "crataegus x gri": "Crataegus",
    "cydonia champion": "Cydonia",
    "gleditsia trican": "Gleditsia",
    "malus riesenboiken": "Malus",
    "prunus sunset": "Prunus",
    "prunus tai": "Prunus",
    "sophora du": "Sophora",
}


# Both spellings of the hybrid mark occur in the wild -- SF publishes
# "Platanus x hispanica", Paris publishes "Platanus × hispanica" (U+00D7) --
# and both are recognised here.  Only the ASCII "x" is ever *emitted*.
#
# They were preserved verbatim for a long time, on the grounds that rewriting
# one into the other would orphan every already-enriched hybrid.  That is true,
# and it is the smaller cost: the same taxon under two spellings is two rows in
# the enrichment table, two LLM calls, and two entries in every species rollup.
# Three were already being paid for twice (Alnus x spaethii, Osmanthus x
# burkwoodii, Quercus x kewensis).  ASCII is the majority form -- 228 distinct
# taxa against 68 -- and the safe one: it survives SQL literals, CSV, filenames
# and a Windows console, which has already mangled U+00D7 to "?" in this repo.
#
# Emitting one spelling only takes effect on the next full refresh; until then
# the published parquets still carry U+00D7.  with_hybrid_aliases() in the
# enrichment pipeline bridges that window.
_HYBRID_MARKS = frozenset({"x", "×"})

CANONICAL_HYBRID_MARK = "x"

# Rank qualifiers introduce infraspecific detail the species key does not
# carry; the name is truncated in front of them ("Viburnum cf. corylifolium"
# -> "Viburnum corylifolium" is wrong, so it becomes "Viburnum").
_RANK_QUALIFIERS = frozenset(
    {"cf", "var", "subsp", "ssp", "forma", "f", "spp", "sp", "spec", "species",
     "type", "group", "x"}
)

# A cultivar epithet is always quoted, and whatever trails it is a note
# ("Malus 'spring snow' high brnch"), so the name is truncated at the quote
# rather than having the quoted run excised from the middle.
_QUOTE_CHARS = "'\"‘’“”"

# A parenthetical in a species field is a note about rank or identification,
# never part of the name.  Halifax writes "Acer (genus)" for a tree identified
# only to genus -- 30 spellings of it, 7,700 trees -- and the epithet loop
# below already truncated those correctly.  It is stripped *up front* instead
# so the lookups that run before the loop see the name: "Elm (genus)" has to
# reach _NON_TAXON_REWRITES as "Elm", or the English common name survives as
# an invented genus.
_PARENTHETICAL = re.compile(r"\s*\([^)]*\)")


def extract_cultivar(value: str | None) -> str | None:
    """The cultivar epithet quoted inside a raw species string, or ``None``.

    A cultivar is a cultivated selection *within* a taxon -- ``Malus sargentii
    'Tina'`` is the species Malus sargentii and the selection 'Tina'; ``Malus
    'Spring Snow'`` is a selection with no species named at all.  It is not a
    rank in the wild taxonomy, which is why it is not part of the `species`
    key: the enrichment table describes the taxon, and one row per cultivar
    would fragment the most common street trees into dozens of keys with the
    same common name.  It is still a fact about *this tree*, so the ingest
    keeps it on the tree row as `cultivar` rather than truncating it away.

    Only the quoted form is recognised, because that is the only one that can
    be told apart from a trailing note or an unquoted trade name.  Casing is
    left alone unless the source wrote it entirely in lower case, since
    nursery codes are case-significant ("JFS-Caddo2") and a lower-cased OSM
    tag is just a typist's habit.

    Examples:
        "Malus sargentii 'Tina'"           -> "Tina"
        "Malus 'spring snow' high brnch"   -> "Spring Snow"
        "Acer saccharum 'JFS-Caddo2'"      -> "JFS-Caddo2"
        "Prunus serrulata \u2018Kanzan\u2019"      -> "Kanzan"
        "Malus 'Spring Snow"               -> "Spring Snow"  (unterminated)
        "Acer platanoides"                 -> None
        "Vacant"                           -> None
    """
    if value is None:
        return None
    s = value.strip()
    starts = [s.find(q) for q in _QUOTE_CHARS if s.find(q) != -1]
    if not starts:
        return None
    start = min(starts)
    rest = s[start + 1:]
    ends = [rest.find(q) for q in _QUOTE_CHARS if rest.find(q) != -1]
    inner = rest[: min(ends)] if ends else rest
    inner = " ".join(inner.split())
    if not inner or not any(ch.isalnum() for ch in inner):
        return None
    if inner == inner.lower():
        inner = " ".join(w[:1].upper() + w[1:] for w in inner.split(" "))
    return inner


# What a tree whose species we do not know is called.  `species` is a Trilogy
# key, and carrying a real value rather than a null keeps it join-safe
# everywhere without relying on null-matching semantics.  It is excluded from
# enrichment by name via SKIP_SPECIES / SPECIES_EXCLUSION_SQL in
# enrichment/_tree_shared.py -- an explicit, greppable exclusion rather than a
# silent skip.
UNKNOWN_SPECIES = "Unknown"

# Some non-taxa still carry real information: a source that gives up on the
# species but records "Palm" or "Shrub" has told us the growth form, which is
# what drives the map icon and colour.  Merging those into UNKNOWN_SPECIES
# throws that away, so they get their own sentinels instead.  Like
# UNKNOWN_SPECIES they are excluded from enrichment by name -- their
# presentation is hardcoded in src/src/data/species.ts rather than
# guessed by an LLM, because "Palm" is not a taxon and asking a model to
# describe one yields a plausible, specific and wrong answer: the "Unknown"
# row came back as Orania timikae, a critically endangered New Guinea palm,
# and labelled 189k trees across every city until it was purged.
PALM_SPECIES = "Palm"
SHRUB_SPECIES = "Shrub"
CACTUS_SPECIES = "Cactus"
# Not a growth form but the same kind of fact: the source recorded a standing
# tree and that it is dead, without a species.  It stays on the map -- a dead
# tree is still a tree at that spot -- under its own sentinel rather than as
# "Unknown", so the condition is not lost.  An empty site or stump is a
# different thing and is dropped; see is_not_a_tree.
DEAD_SPECIES = "Dead"
# The leaf habit of a tree nobody named.  Only the bulk imagery predictions
# write these (shared/tile_build.py): a detection whose species and genus are
# both too unsure to publish, but whose top species candidates all share one
# habit, is still a deciduous tree or a conifer at that spot -- which is what
# the map's icon and season colour need.  A detection whose candidates
# disagree stays plain "Unknown".  "Unknown evergreen" is the broadleaf
# evergreen (live oak, eucalyptus, magnolia), kept apart from the conifers so
# San Francisco's predictions do not all draw as pines.
UNKNOWN_DECIDUOUS_SPECIES = "Unknown deciduous"
UNKNOWN_CONIFER_SPECIES = "Unknown conifer"
UNKNOWN_EVERGREEN_SPECIES = "Unknown evergreen"
# The habit names the staged prediction file's `leaf_habit` column carries.
LEAF_HABIT_SENTINELS: dict[str, str] = {
    "deciduous": UNKNOWN_DECIDUOUS_SPECIES,
    "conifer": UNKNOWN_CONIFER_SPECIES,
    "evergreen": UNKNOWN_EVERGREEN_SPECIES,
}

# Values that name a growth form rather than a taxon, in the languages the
# wired cities publish in.  Anything not listed here that fails
# `sanitize_species` merges into UNKNOWN_SPECIES.
_FORM_SENTINEL_ALIASES: dict[str, str] = {
    "palm": PALM_SPECIES,
    "palms": PALM_SPECIES,
    "palm tree": PALM_SPECIES,
    "palmera": PALM_SPECIES,   # es
    "palmeira": PALM_SPECIES,  # pt
    "palmier": PALM_SPECIES,   # fr
    "palme": PALM_SPECIES,     # de
    "shrub": SHRUB_SPECIES,
    "shrubs": SHRUB_SPECIES,
    "bush": SHRUB_SPECIES,
    "hedge": SHRUB_SPECIES,
    # Mississauga records a hedge and a shrub under one value; both spellings
    # because `form_sentinel_for` lowercases the raw string while
    # `shared.species.english` looks it up after punctuation is stripped.
    "shrub / hedge": SHRUB_SPECIES,
    "shrub hedge": SHRUB_SPECIES,
    "arbusto": SHRUB_SPECIES,  # es/pt
    "arbuste": SHRUB_SPECIES,  # fr
    "struik": SHRUB_SPECIES,   # nl
    "strauch": SHRUB_SPECIES,  # de
    "cactus": CACTUS_SPECIES,
    "cacti": CACTUS_SPECIES,
    "cactaceae": CACTUS_SPECIES,
    # el — Athens's National Garden inventory records self-sown palms as
    # "Αυτοφυής φοίνικας".  Two spellings per phrase because the two lookups
    # normalise differently: sanitize_species strips diacritics first, while
    # form_sentinel_for sees the raw value.
    "φοίνικας": PALM_SPECIES,
    "φοινικας": PALM_SPECIES,
    "αυτοφυής φοίνικας": PALM_SPECIES,
    "αυτοφυης φοινικας": PALM_SPECIES,
    "θάμνος": SHRUB_SPECIES,
    "θαμνος": SHRUB_SPECIES,
    "dead": DEAD_SPECIES,
    "dead tree": DEAD_SPECIES,
    "dood": DEAD_SPECIES,            # nl
    "dode boom": DEAD_SPECIES,       # nl
    "abgestorben": DEAD_SPECIES,     # de
    "tot": DEAD_SPECIES,             # de
    "toter baum": DEAD_SPECIES,      # de
    "muerto": DEAD_SPECIES,          # es
    "arbol muerto": DEAD_SPECIES,    # es
    "árbol muerto": DEAD_SPECIES,    # es
    "mort": DEAD_SPECIES,            # fr
    "arbre mort": DEAD_SPECIES,      # fr
    "νεκρό": DEAD_SPECIES,           # el
    "νεκρο": DEAD_SPECIES,
    # ja -- Tokyo's metropolitan-road survey.  `枯木` is a standing dead tree,
    # the same fact the Dutch and German entries above record; `ヤシ科sp.` is
    # "Arecaceae sp.", a surveyor who identified the family and stopped.  Both
    # are single rows, and both would otherwise lose the one thing the survey
    # did establish.  Reached through `shared.species.japanese`, which hands an
    # unresolved value straight to `form_sentinel_for`.
    "枯木": DEAD_SPECIES,
    "ヤシ科sp.": PALM_SPECIES,
    # The habit sentinels, so a row that already carries one survives the
    # species hygiene in enforce_tree_schema unchanged.
    **{s.lower(): s for s in LEAF_HABIT_SENTINELS.values()},
}

# Every value the `species` key can hold that is not a scientific name.  The
# enrichment scripts and the frontend both key off this set, so a new sentinel
# is added here and picked up in both places.
SPECIES_SENTINELS: frozenset[str] = frozenset(
    {
        UNKNOWN_SPECIES, PALM_SPECIES, SHRUB_SPECIES, CACTUS_SPECIES, DEAD_SPECIES,
        *LEAF_HABIT_SENTINELS.values(),
    }
)


# What a sentinel looks like in the enrichment table.
#
# `species` is the join key into enrichment, so a sentinel with no row there
# resolves to NULL in any query that reads an enrichment column -- the
# dashboards showed a null species and a null common name for ~190k trees that
# do carry a value.  These rows fix that, and they are *authored*: the values
# below are the ones the frontend hardcodes in src/src/data/species.ts, not
# something an LLM produced.  That distinction is the whole point.  The row
# that motivated the purge was an LLM answer for "Unknown" (Orania timikae, a
# New Guinea palm, joined to 189,139 trees); these carry no taxonomy, no photo
# and no ecological claims -- only the label and the growth form the source
# actually recorded.
#
# purge_non_taxa() still removes every sentinel row it reads from the parquet
# before these are re-appended, so a drifted or model-written row cannot
# survive a run.
SENTINEL_ENRICHMENT: dict[str, dict[str, object]] = {
    UNKNOWN_SPECIES: {
        "common_names": ["Species not recorded"],
        "description": (
            "This tree is in the inventory, but its source did not record a species."
        ),
        "tree_form": "default",
    },
    PALM_SPECIES: {
        "common_names": ["Palm (species not recorded)"],
        "description": (
            "The source recorded this as a palm without identifying the species."
        ),
        "tree_form": "palm",
    },
    SHRUB_SPECIES: {
        "common_names": ["Shrub (species not recorded)"],
        "description": (
            "The source recorded this as a shrub without identifying the species."
        ),
        "tree_form": "shrub",
    },
    CACTUS_SPECIES: {
        "common_names": ["Cactus (species not recorded)"],
        "description": (
            "The source recorded this as a cactus without identifying the species."
        ),
        "tree_form": "columnar",
    },
    DEAD_SPECIES: {
        "common_names": ["Dead tree"],
        "description": (
            "The source recorded this tree as dead, without identifying the species."
        ),
        "tree_form": "default",
    },
    # The habit sentinels carry the habit and a generic colour for it -- the
    # one fact the prediction established -- so the map draws the form and
    # its season (bare in winter, autumn colour) rather than a grey dot.
    UNKNOWN_DECIDUOUS_SPECIES: {
        "common_names": ["Deciduous tree (species not identified)"],
        "description": (
            "Detected from aerial imagery. The model could not name the species, "
            "but every species it considered drops its leaves in winter."
        ),
        "tree_form": "broadleaf",
        "is_evergreen": False,
        "foliage_colors": ["#4a7c3a"],
        "fall_foliage_colors": ["#c8892a"],
        "trunk_color": "#7a6e62",
    },
    UNKNOWN_CONIFER_SPECIES: {
        "common_names": ["Conifer (species not identified)"],
        "description": (
            "Detected from aerial imagery. The model could not name the species, "
            "but every species it considered is an evergreen conifer."
        ),
        "tree_form": "conifer",
        "is_evergreen": True,
        "foliage_colors": ["#2f5a3e"],
    },
    UNKNOWN_EVERGREEN_SPECIES: {
        "common_names": ["Evergreen tree (species not identified)"],
        "description": (
            "Detected from aerial imagery. The model could not name the species, "
            "but every species it considered keeps its leaves all year."
        ),
        "tree_form": "broadleaf",
        "is_evergreen": True,
        "foliage_colors": ["#36583a"],
    },
}


# ---------------------------------------------------------------------------
# Species synonyms
# ---------------------------------------------------------------------------

# One accepted scientific name per taxon, keyed by the names the inventories
# publish instead of it.  `Platanus x acerifolia` and `Platanus x hispanica`
# are the same hybrid -- the London plane, P. occidentalis x P. orientalis --
# and Kew's Plants of the World Online lists the second as the accepted name
# with the first as a heterotypic synonym; the published data carried 158k
# trees under one and 53k under the other, with two enrichment rows, two LLM
# calls and two entries in every species rollup.  `sanitize_species` applies
# this map as its last step, so a tree row publishes the accepted name, and
# the enrichment pipeline reads the same map to fill each accepted row's
# `synonyms` and to publish an alias row under every synonym key, so a tree
# row still carrying the old name joins to the right taxon until its city is
# rebuilt (see `enrichment/_tree_shared.with_species_aliases`).
#
# Hardcoded rather than read from the enrichment parquet at ingest time,
# because every city job would then depend on that object being reachable,
# and a hand-edit in the admin form would silently change what eighteen
# ingests publish.  A reviewer who finds a duplicate adds the pair *here*;
# the admin form's synonyms field bridges the join in the meantime.
#
# Keys and values are written the way `sanitize_species` emits them -- ASCII
# hybrid mark, genus capitalised, binomial rank -- and a value is never a key,
# so one lookup is enough.  `test_ingest_shared.py` checks both.  Kew's
# checklist (WCVP, the names behind https://powo.science.kew.org) is the
# authority; add a pair only when it lists one name as a synonym of the other.  A name that is merely
# *misapplied* in the trade for a different species (`Ficus nitida` for
# F. microcarpa, `Jacaranda acutifolia` for J. mimosifolia) is not a synonym
# and is deliberately not here.
SPECIES_SYNONYMS: dict[str, str] = {
    # --- Batch 21 (Hong Kong, Daegu, Niterói and 11 others: Brazil, Chile, Colombia, Israel, Korea, Malaysia): WCVP accepted names ---
    "Citrus aurantiifolia": "Citrus x aurantiifolia",
    "Citrus latifolia": "Citrus x latifolia",
    "Citrus microcarpa": "Citrus x microcarpa",
    "Citrus x limonia": "Citrus x limon",
    # --- Batch 20: WCVP accepted names ---
    "Tabebuia avellanedae": "Handroanthus impetiginosus",
    "Quercus borealis": "Quercus rubra",
    "Chorisia speciosa": "Ceiba speciosa",
    "Eugenia paniculata": "Syzygium paniculatum",
    # --- Batch 19: WCVP accepted names ---
    "Populus x deltoides": "Populus deltoides",
    "Psidium littorale": "Psidium cattleyanum",
    "Pithecellobium saman": "Samanea saman",
    "Cassia surattensis": "Senna surattensis",
    "Tabebuia caraiba": "Tabebuia aurea",
    # --- Batch 16 (Port St. Lucie): WCVP accepted names ---
    "Roystonea elata": "Roystonea regia",
    "Veitchia merrillii": "Adonidia merrillii",
    "Veitchia montgomeryana": "Veitchia arecina",
    "Livistona decipiens": "Livistona decora",
    "Millettia pinnata": "Pongamia pinnata",
    "Tabebuia chrysantha": "Handroanthus chrysanthus",
    "Tabebuia argentea": "Tabebuia aurea",
    "Thevetia peruviana": "Cascabela thevetia",
    "Bulnesia arborea": "Plectrocarpa arborea",
    "Fortunella crassifolia": "Citrus japonica",
    # Batch 14 (Sioux Falls, Surrey, Latrobe City, Barrie, Langley Township, Maple Ridge): WCVP synonyms and hybrid marks.
    "Acer x truncatum": "Acer truncatum",  # Surrey
    # Batch 12 (Cockburn, Bendigo, Basingstoke, York, Hastings, Red Deer): WCVP synonyms and hybrid marks.
    "Erythrina sykesii": "Erythrina x sykesii",  # Cockburn
    # Batch 10 (Oakville, Rochester, Syracuse, Las Vegas, Brest, Groningen): WCVP synonyms and hybrid marks.
    "Brugmansia candida": "Brugmansia x candida",  # Brest
    "Betula verrucosa": "Betula pendula",  # Brest
    "Myrtus apiculata": "Luma apiculata",  # Brest
    # Nomenclatural and taxonomic synonyms (POWO lists the key under the value).
    # Batch 9 (Madison, Richmond, Spokane, Waterloo, Nantes, Santa Monica): WCVP synonyms and hybrid marks.
    "Tilia x dasystyla": "Tilia dasystyla",  # Nantes
    # Batch 8 (San Diego, Kitchener, Sydney, Louisville, Montpellier, Grenoble): WCVP synonyms and hybrid marks.
    "Hesperotropsis leylandii": "Cupressus x leylandii",  # Montpellier
    # Batch 7 (Bordeaux, Strasbourg, Eindhoven, Bern, Rennes, Antwerp): WCVP synonyms and hybrid marks.
    "Arbutus andrachnoides": "Arbutus x andrachnoides",  # Rennes
    "Aesculus neglecta": "Aesculus x neglecta",  # Bordeaux
    "Quercus macdanielii": "Quercus x macdanielii",  # Eindhoven
    "Tilia flavescens": "Tilia x flavescens",  # Eindhoven
    "Cedrela sinensis": "Toona sinensis",  # Eindhoven
    # Batch 6 (Hamilton, Utrecht, Toulouse, Geneva, Leipzig, Wellington): WCVP synonyms and hybrid marks.
    "Malus magdeburgensis": "Malus x magdeburgensis",  # Utrecht
    "Deutzia magnifica": "Deutzia x magnifica",  # Toulouse
    "Agonis juniperina": "Taxandria juniperina",  # Wellington
    "Amelanchier spicata": "Amelanchier x spicata",  # Geneva
    "Rosa centifolia": "Rosa x centifolia",  # Geneva
    # Batch 5 (Lisbon, Ghent, Canberra, Christchurch, Fingal): WCVP synonyms and hybrid marks.
    "Platanus x hybrida": "Platanus x hispanica",
    "Albizia lophantha": "Paraserianthes lophantha",
    "Plumbago capensis": "Plumbago auriculata",
    "Datura suaveolens": "Brugmansia suaveolens",
    "Populus euramericana": "Populus x canadensis",
    "Sophora sinensis": "Styphnolobium japonicum",
    "Ulmus carpinifolia": "Ulmus minor",
    "Rhamnus frangula": "Frangula alnus",
    "Tilia vulgaris": "Tilia x europaea",
    "Cupressus leylandii": "Cupressus x leylandii",
    "Osmanthus fortunei": "Osmanthus x fortunei",
    # Batch 4 (Lyon, Madrid, Hamburg, Cologne): hybrid marks and WCVP synonyms.
    "Acer x opalus": "Acer opalus",
    "X cupressocyparis x leylandii": "Cupressus x leylandii",
    "Quercus schochiana": "Quercus x schochiana",
    "Sorbus thuringiaca": "Sorbus x thuringiaca",
    "Quercus benderi": "Quercus x benderi",
    "Quercus kewensis": "Quercus x kewensis",
    "Platanus hybrida": "Platanus x hispanica",
    "Platanus x acerifolia": "Platanus x hispanica",
    "Sophora japonica": "Styphnolobium japonicum",
    "Tilia x vulgaris": "Tilia x europaea",
    "Eucalyptus ficifolia": "Corymbia ficifolia",
    "Eucalyptus citriodora": "Corymbia citriodora",
    "Eucalyptus maculata": "Corymbia maculata",
    "Tristania conferta": "Lophostemon confertus",
    "Tristania laurina": "Tristaniopsis laurina",
    # Hybrid mark: species_audit.py pairs Trees Atlanta's spelling with the
    # accepted species (Kew lists no hybrid).
    "Camellia x lutchuensis": "Camellia lutchuensis",
    "Arecastrum romanzoffianum": "Syagrus romanzoffiana",
    "Podocarpus gracilior": "Afrocarpus gracilior",
    "Rhus lancea": "Searsia lancea",
    "Libocedrus decurrens": "Calocedrus decurrens",
    "Thuja orientalis": "Platycladus orientalis",
    "Sterculia populnea": "Brachychiton populneus",
    "Cercidium floridum": "Parkinsonia florida",
    "Cercidium microphyllum": "Parkinsonia microphylla",
    "Acacia farnesiana": "Vachellia farnesiana",
    "Acacia karroo": "Vachellia karroo",
    "Yucca elephantipes": "Yucca gigantea",
    "Fraxinus oxycarpa": "Fraxinus angustifolia",
    # Genus transfers Kew does not follow: POWO keeps these in Cupressus, and
    # treats the Nootka cypress and the Leyland cypress the same way.
    "Hesperocyparis macrocarpa": "Cupressus macrocarpa",
    "Hesperocyparis arizonica": "Cupressus arizonica",
    "Hesperocyparis glabra": "Cupressus glabra",
    "Chamaecyparis nootkatensis": "Cupressus nootkatensis",
    "Xanthocyparis nootkatensis": "Cupressus nootkatensis",
    "Callitropsis nootkatensis": "Cupressus nootkatensis",
    "Cuprocyparis leylandii": "Cupressus x leylandii",
    "X cuprocyparis leylandii": "Cupressus x leylandii",
    "Cupressocyparis leylandii": "Cupressus x leylandii",
    "X cupressocyparis leylandii": "Cupressus x leylandii",
    # Orthographic variants.
    "Schinus terebinthifolius": "Schinus terebinthifolia",
    "Howea forsterana": "Howea forsteriana",
    "Raphiolepis indica": "Rhaphiolepis indica",
    # A hybrid published without its mark is the same taxon as with it.
    "Platanus hispanica": "Platanus x hispanica",
    "Platanus acerifolia": "Platanus x hispanica",
    "Prunus yedoensis": "Prunus x yedoensis",
    "Prunus subhirtella": "Prunus x subhirtella",
    "Populus canadensis": "Populus x canadensis",
    "Photinia fraseri": "Photinia x fraseri",
    "Ulmus hollandica": "Ulmus x hollandica",
    "Bauhinia blakeana": "Bauhinia x blakeana",
    # Published with the mark where the taxon has none, or without it where
    # the taxon is a nothospecies.  Every pair below is one POWO answered
    # in both directions -- it has no record of the key and lists the value
    # as accepted -- which is what settles which spelling is the mistake;
    # `species_audit.py` is the tool that asked.
    "Acer freemanii": "Acer x freemanii",
    "Acer x pseudosieboldianum": "Acer pseudosieboldianum",
    "Acer zoeschense": "Acer x zoeschense",
    "Aesculus arnoldiana": "Aesculus x arnoldiana",
    "Aesculus bushii": "Aesculus x bushii",
    "Aesculus carnea": "Aesculus x carnea",
    "Aesculus hybrida": "Aesculus x hybrida",
    "Aesculus mutabilis": "Aesculus x mutabilis",
    "Alnus spaethii": "Alnus x spaethii",
    "Amelanchier lamarckii": "Amelanchier x lamarckii",
    "Amelanchier x intermedia": "Amelanchier intermedia",
    "Catalpa erubescens": "Catalpa x erubescens",
    "Chaenomeles superba": "Chaenomeles x superba",
    "Citrus aurantium": "Citrus x aurantium",
    "Citrus limon": "Citrus x limon",
    "Cornus rutgersensis": "Cornus x rutgersensis",
    "Crataegus grignonensis": "Crataegus x grignonensis",
    "Crataegus lavalleei": "Crataegus x lavalleei",
    "Crataegus mordenensis": "Crataegus x mordenensis",
    "Forsythia intermedia": "Forsythia x intermedia",
    "Hamamelis intermedia": "Hamamelis x intermedia",
    "Ilex aquipernyi": "Ilex x aquipernyi",
    "Ilex meserveae": "Ilex x meserveae",
    "Juniperus pfitzeriana": "Juniperus x pfitzeriana",
    "Laburnum watereri": "Laburnum x watereri",
    "Larix marschlinsii": "Larix x marschlinsii",
    "Magnolia brooklynensis": "Magnolia x brooklynensis",
    "Magnolia loebneri": "Magnolia x loebneri",
    "Magnolia proctoriana": "Magnolia x proctoriana",
    "Magnolia soulangeana": "Magnolia x soulangeana",
    "Malus adstringens": "Malus x adstringens",
    "Malus atrosanguinea": "Malus x atrosanguinea",
    "Malus robusta": "Malus x robusta",
    "Malus x domestica": "Malus domestica",
    "Malus zumi": "Malus x zumi",
    "Musa paradisiaca": "Musa x paradisiaca",
    "Osmanthus burkwoodii": "Osmanthus x burkwoodii",
    "Pinus holfordiana": "Pinus x holfordiana",
    "Populus berolinensis": "Populus x berolinensis",
    "Populus canescens": "Populus x canescens",
    "Prunus blireana": "Prunus x blireana",
    "Prunus cistena": "Prunus x cistena",
    "Prunus gondouinii": "Prunus x gondouinii",
    "Prunus hillieri": "Prunus x hillieri",
    "Prunus nigrella": "Prunus x nigrella",
    "Prunus pennsylvanica": "Prunus pensylvanica",
    "Prunus schmittii": "Prunus x schmittii",
    "Pterocarya rehderiana": "Pterocarya x rehderiana",
    "Quercus bimundorum": "Quercus x bimundorum",
    "Quercus jackiana": "Quercus x jackiana",
    "Quercus libanerris": "Quercus x libanerris",
    "Quercus schuettei": "Quercus x schuettei",
    "Quercus turneri": "Quercus x turneri",
    "Quercus warei": "Quercus x warei",
    "Robinia ambigua": "Robinia x ambigua",
    "Robinia margaretta": "Robinia x margaretta",
    "Sorbus arnoldiana": "Sorbus x arnoldiana",
    "Sorbus domestica": "Cormus domestica",
    "Sorbus x hybrida": "Sorbus hybrida",
    "Syringa prestoniae": "Syringa x prestoniae",
    "Syringa x persica": "Syringa persica",
    "Taxus media": "Taxus x media",
    "Tilia euchlora": "Tilia x euchlora",
    "Tilia europaea": "Tilia x europaea",
    "Tilia flaccida": "Tilia x flaccida",
    "Tilia x mongolica": "Tilia mongolica",
    "Viburnum bodnantense": "Viburnum x bodnantense",
    "Viburnum x rhytidophyllum": "Viburnum rhytidophyllum",
    # Genus transfers Kew *does* follow, found when Tokyo's vernacular names
    # were resolved: the accepted name on the right is what `shared.species.japanese`
    # publishes, and the key is what an already-wired city published, so
    # without these two the same taxon would carry two enrichment rows.  POWO
    # returns a single unambiguous `synonym` reading for each.
    "Sapium sebiferum": "Triadica sebifera",
    "Callistemon citrinus": "Melaleuca citrina",
    # The same, found when Taipei's Chinese names were resolved: each key is
    # a spelling an already-wired city publishes, each value is the accepted
    # name `shared.species.chinese` publishes, and POWO returns a single unambiguous
    # `synonym` reading for each.  (`Cinnamomum camphora` is deliberately NOT
    # here: Kew sinks it into *Camphora officinarum*, but the published table
    # has carried it since San Francisco and Tokyo's and Taipei's camphors
    # join that row -- the "published table wins" rule.)
    "Michelia champaca": "Magnolia champaca",
    "Callistemon viminalis": "Melaleuca viminalis",
    "Tabebuia impetiginosa": "Handroanthus impetiginosus",
    "Tabebuia chrysotricha": "Handroanthus chrysotrichus",
    "Fortunella margarita": "Citrus japonica",
    "Fortunella japonica": "Citrus japonica",
    # Both spellings were published (San Francisco under Acca, Melbourne under
    # Feijoa) and POWO returns one unambiguous synonym reading, so the row
    # is reclaimed; the Japanese and Spanish tables publish the accepted one.
    "Acca sellowiana": "Feijoa sellowiana",
    # Hybrid-mark pairs from the 2026-09-11 species_audit.py run: the unmarked
    # spelling has no POWO record and the marked one is accepted.
    "Abelia grandiflora": "Abelia x grandiflora",
    "Eucryphia intermedia": "Eucryphia x intermedia",
    "Magnolia kewensis": "Magnolia x kewensis",
    # The same, from the first WCVP run (2026-11-07, v16).  `Salix fragilis` is
    # the crack willow (4,063 trees, most of them London, Helsinki and Denver),
    # which Kew treats as the hybrid.
    "Abies borisii-regis": "Abies x borisii-regis",
    "Aronia prunifolia": "Aronia x prunifolia",
    "Crataegus x persimilis": "Crataegus persimilis",
    "Populus acuminata": "Populus x acuminata",
    "Prunus eminens": "Prunus x eminens",
    "Prunus x cerasifera": "Prunus cerasifera",
    "Salix fragilis": "Salix x fragilis",
    # Philadelphia and Sacramento (Nov 2026): WCVP lists each key as a synonym
    # of its value.
    "Pinus thunbergiana": "Pinus thunbergii",
    "Aesculus octandra": "Aesculus flava",
    "Quercus prinus": "Quercus montana",
    "Quercus sargentii": "Quercus x sargentii",  # Brimbank
    "Ulmus x parvifolia": "Ulmus parvifolia",  # Upper Arlington: no hybrid
    # The hybrid mark, by WCVP (species_audit.py, Dec 2026 German batch).
    "Hibiscus x syriacus": "Hibiscus syriacus",  # Krefeld: no hybrid
    "Malus scheideckeri": "Malus x scheideckeri",  # Würzburg
    "Pinus schwerinii": "Pinus x schwerinii",  # Krefeld
    "Prunus syriaca": "Prunus x syriaca",  # Krefeld
    "Viburnum burkwoodii": "Viburnum x burkwoodii",  # Würzburg
}


# The same fold, for names that are not synonyms of anything: a binomial some
# inventory simply typed wrong.  `Liquidambar stryaciflua` is not a taxon and
# POWO has never heard of it -- it is 787 Denver trees whose species field
# transposed two letters -- so it cannot go in SPECIES_SYNONYMS, whose whole
# claim is that Kew lists the key under the value.
#
# It still has to fold, for exactly the reasons that map exists.  Left alone a
# misspelling is a second enrichment row for a taxon already in the table (276
# pairs were paid for twice), a second entry in every species rollup, and a
# second dot colour on the map.  `docs/SPECIES_ENRICHMENT.md` rules a misspelling out of
# `_NON_TAXON_REWRITES` because dropping `Crataegus monogna` to `Unknown`
# would lose a tree we can identify -- which is right, and is an argument for
# resolving it to the name it meant, not for leaving it fragmented.
#
# Every key was observed in a published city parquet and adjudicated against
# Kew by `species_audit.py` (POWO's API until late 2026, WCVP since): a key is
# a name Kew has no record of, and a value is one it lists as accepted.  That is what keeps a real taxon out of
# here -- `Acer saccharum` and `Acer saccharinum` are two edits apart and both
# accepted, so the pair is refused rather than merged, and so are
# `Celtis`/`Cercis occidentalis`, `Pinus`/`Prunus nigra` and
# `Malus`/`Taxus baccata`.  Add an entry only with that check behind it.
SPECIES_MISSPELLINGS: dict[str, str] = {
    # --- Pune's census (WCVP: no such name; each value looked up by hand) ---
    "Psidium gaujava": "Psidium guajava",
    "Holoptelia integrifolia": "Holoptelea integrifolia",
    "Vitex nigundo": "Vitex negundo",
    "Chrysaldocarpus lutescens": "Dypsis lutescens",
    "Syzygium samarangens": "Syzygium samarangense",
    "Crataeva tapia": "Crateva tapia",
    "Sreculia urens": "Sterculia urens",
    "Joanesia princeps": "Joannesia princeps",
    "Alangium salvifolium": "Alangium salviifolium",
    "Gardenia gummifea": "Gardenia gummifera",
    # --- Bengaluru's census (species_audit.py --parquet, WCVP: no such name) ---
    # The Ptychosperma, Citrus and last four are its own typos with no other
    # city's name to pair with, or with a synonym; each value was looked up in
    # WCVP by hand.
    "Artocarpus altitilis": "Artocarpus altilis",
    "Enterolobium contortisiliqum": "Enterolobium contortisiliquum",
    "Melaleuca bracteate": "Melaleuca bracteata",
    "Plumaria alba": "Plumeria alba",
    "Plumeri obtusa": "Plumeria obtusa",
    "Syzygium samarangese": "Syzygium samarangense",
    "Tabernaemontana divericata": "Tabernaemontana divaricata",
    "Techoma stans": "Tecoma stans",
    "Vitex negunda": "Vitex negundo",
    "Ptychosperma macarthuri": "Ptychosperma macarthurii",
    "Cirtus grandis": "Citrus maxima",
    "Duadanga grandiflora": "Duabanga grandiflora",
    "Erythina standleyana": "Erythrina standleyana",
    "Flacouratia inermis": "Flacourtia inermis",
    "Hydristele wendlandiana": "Hydriastele wendlandiana",
    "Neolomarckia": "Neolamarckia",
    "Phyllanthus polyphykkus": "Phyllanthus polyphyllus",
    # --- Kleve, Viersen, Xanten (species_audit.py --map --parquet, WCVP: no such name) ---
    "Calocedrus decurrenns": "Calocedrus decurrens",  # Kleve
    "Cercis siliqastrum": "Cercis siliquastrum",  # Kleve
    "Chamaecyparies lawsoniana": "Chamaecyparis lawsoniana",  # Kleve
    "Fraxinus exselsior": "Fraxinus excelsior",  # Kleve
    "Fraxsinus angustifolia": "Fraxinus angustifolia",  # Kleve
    "Fraxsinus excelsior": "Fraxinus excelsior",  # Kleve
    "Fraxsinus pennsyvanica": "Fraxinus pennsylvanica",  # Kleve
    "Corylus avelana": "Corylus avellana",  # Xanten
    "Crategus laevigata": "Crataegus laevigata",  # Xanten
    "Crategus phaenopyrum": "Crataegus phaenopyrum",  # Palo Alto
    "Taxus baccatus": "Taxus baccata",  # Xanten
    # --- Emmerich, Kevelaer, Issum, Schwalmtal, Bedburg-Hau, Münster ---
    "Anus spaethii": "Alnus x spaethii",  # Schwalmtal
    "Prunus sangentii": "Prunus sargentii",  # Issum
    "Catalpha": "Catalpa",  # Münster
    "Cladrastris": "Cladrastis",  # Münster
    "Prunus hillerii": "Prunus x hillieri",  # Emmerich
    # --- Batch 21 (Hong Kong, Daegu, Niterói and 11 others: Brazil, Chile, Colombia, Israel, Korea, Malaysia) ---
    "Acaranda brasiliana": "Jacaranda brasiliana",
    "Acer platanoide": "Acer platanoides",
    "Adinanthera pavonina": "Adenanthera pavonina",
    "Ailanthus altissim": "Ailanthus altissima",
    "Albizia lebeck": "Albizia lebbeck",
    "Amhestia nobilis": "Amherstia nobilis",
    "Anacardium ocidentale": "Anacardium occidentale",
    "Anarcadium occidentale": "Anacardium occidentale",
    "Androanthus albus": "Handroanthus albus",
    "Androanthus heptaphyllus": "Handroanthus heptaphyllus",
    "Androanthus impetiginosus": "Handroanthus impetiginosus",
    "Archontophoenix cunninghamia": "Archontophoenix cunninghamiana",
    "Ardisia eliptica": "Ardisia elliptica",
    "Attalea butyraceae": "Attalea butyracea",
    "Averhoa bilimbi": "Averrhoa bilimbi",
    "Azadiracta indica": "Azadirachta indica",
    "Bahuinia forficata": "Bauhinia forficata",
    "Bauhinia variegatta": "Bauhinia variegata",
    "Bauhinis forficata": "Bauhinia forficata",
    "Bismackia nobilis": "Bismarckia nobilis",
    "Bismarkia nobilis": "Bismarckia nobilis",
    "Bougainville": "Bougainvillea",
    "Bougainville glabra": "Bougainvillea glabra",
    "Bougainvillea spectablis": "Bougainvillea spectabilis",
    "Buxus sempervivens": "Buxus sempervirens",
    "Caesalphinia pulcherrima": "Caesalpinia pulcherrima",
    "Calliandra purdiaei": "Calliandra purdiei",
    "Cassia grande": "Cassia grandis",
    "Casuarina cunninghamia": "Casuarina cunninghamiana",
    "Casuarina equisitifolia": "Casuarina equisetifolia",
    "Catalpa bignoniodes": "Catalpa bignonioides",
    "Cedrea fissilis": "Cedrela fissilis",
    "Cesalpinia pulcherrima": "Caesalpinia pulcherrima",
    "Chrysalidocrpus leptocheilos": "Chrysalidocarpus leptocheilos",
    "Cocos nuciffera": "Cocos nucifera",
    "Cordiaeum variegatum": "Codiaeum variegatum",
    "Cratoxylum cochinchinese": "Cratoxylum cochinchinense",
    "Crescantia cujete": "Crescentia cujete",
    "Cybistax antisphilitica": "Cybistax antisyphilitica",
    "Cybistax antysiphilitica": "Cybistax antisyphilitica",
    "Cyca revoluta": "Cycas revoluta",
    "Dracaena fragans": "Dracaena fragrans",
    "Dracaena frangrans": "Dracaena fragrans",
    "Dracaena relexa": "Dracaena reflexa",
    "Dracena fragans": "Dracaena fragrans",
    "Dracena fragrans": "Dracaena fragrans",
    "Dracena reflexa": "Dracaena reflexa",
    "Eryobotrya japonica": "Eriobotrya japonica",
    "Eucaliptus": "Eucalyptus",
    "Eucalyptus polyanthemus": "Eucalyptus polyanthemos",
    "Eugenia uniflroa": "Eugenia uniflora",
    "Ficium decipiens": "Filicium decipiens",
    "Ficus bejamina": "Ficus benjamina",
    "Ficus benjaminia": "Ficus benjamina",
    "Ficus binnendijkii": "Ficus binnendykii",
    "Ficus eleastica": "Ficus elastica",
    "Ficus lyratha": "Ficus lyrata",
    "Flilicium decipiens": "Filicium decipiens",
    "Gamelina arborea": "Gmelina arborea",
    "Habdroanthus albus": "Handroanthus albus",
    "Handoranthus ochraceus": "Handroanthus ochraceus",
    "Handranthus heptaphyllus": "Handroanthus heptaphyllus",
    "Handroanthus albuns": "Handroanthus albus",
    "Handroanthus heptaphullys": "Handroanthus heptaphyllus",
    "Handroanthus heptaphylla": "Handroanthus heptaphyllus",
    "Handroanthus impetiginosa": "Handroanthus impetiginosus",
    "Handroanthus ochraceu": "Handroanthus ochraceus",
    "Handroantus": "Handroanthus",
    "Handroantus albus": "Handroanthus albus",
    "Handroantus heptaphyllus": "Handroanthus heptaphyllus",
    "Handroathus ochraceus": "Handroanthus ochraceus",
    "Handronanthus ochraceus": "Handroanthus ochraceus",
    "Handronathus ochraceus": "Handroanthus ochraceus",
    "Handtoanthus albus": "Handroanthus albus",
    "Hevea brasilensis": "Hevea brasiliensis",
    "Inga edules": "Inga edulis",
    "Jacaranda mimiosifolia": "Jacaranda mimosifolia",
    "Jacaranda mimosifoli": "Jacaranda mimosifolia",
    "Jacranda obtusifolia": "Jacaranda obtusifolia",
    "Kelia azedarach": "Melia azedarach",
    "Lafoensia glyptocapa": "Lafoensia glyptocarpa",
    "Lagerstoemia": "Lagerstroemia",
    "Lagerstroeria indica": "Lagerstroemia indica",
    "Largertroemia indica": "Lagerstroemia indica",
    "Libidia ferrea": "Libidibia ferrea",
    "Ligustro": "Ligustrum",
    "Livstona chinensis": "Livistona chinensis",
    "Malpirghia emarginata": "Malpighia emarginata",
    "Melaleuca brecteata": "Melaleuca bracteata",
    "Mimosa caesalpiniaefolia": "Mimosa caesalpiniifolia",
    "Nephelium lapacceum": "Nephelium lappaceum",
    "Neurolanea lobata": "Neurolaena lobata",
    "Pachira aquativa": "Pachira aquatica",
    "Parkinsonia acuelata": "Parkinsonia aculeata",
    "Pau brasilia": "Paubrasilia",
    "Paubrasiia echinata": "Paubrasilia echinata",
    "Paubrasilia echianta": "Paubrasilia echinata",
    "Paubrasilia echininata": "Paubrasilia echinata",
    "Paubrasilia enchinata": "Paubrasilia echinata",
    "Peltophorum africanus": "Peltophorum africanum",
    "Peltrophorum pterocarpum": "Peltophorum pterocarpum",
    "Peutophorum dubium": "Peltophorum dubium",
    "Philodendron bipinnatifidium": "Philodendron bipinnatifidum",
    "Phoenix roebelanii": "Phoenix roebelenii",
    "Phoenix roebeleni": "Phoenix roebelenii",
    "Piptaednia paniculata": "Piptadenia paniculata",
    "Plaquium gutta": "Palaquium gutta",
    "Podocarpus costlalis": "Podocarpus costalis",
    "Podocarpus saligna": "Podocarpus salignus",
    "Psidium cattheianum": "Psidium cattleyanum",
    "Ravenala madagascariensi": "Ravenala madagascariensis",
    "Revenala madagascariensis": "Ravenala madagascariensis",
    "Robinia hispidia": "Robinia hispida",
    "Sanpindus": "Sapindus",
    "Sapingus saponaria": "Sapindus saponaria",
    "Scefflera": "Schefflera",
    "Scheflera": "Schefflera",
    "Schinus mnolle": "Schinus molle",
    "Semarouba amara": "Simarouba amara",
    "Senna espectabilis": "Senna spectabilis",
    "Sparathosperma leucanthum": "Sparattosperma leucanthum",
    "Syagrus ramanzoffiana": "Syagrus romanzoffiana",
    "Syagrus romanzoffana": "Syagrus romanzoffiana",
    "Syagrus romanzoffian": "Syagrus romanzoffiana",
    "Syagrus sancon": "Syagrus sancona",
    "Syagruz romanzoffiana": "Syagrus romanzoffiana",
    "Sygrus romanzoffiana": "Syagrus romanzoffiana",
    "Sysygium malaccense": "Syzygium malaccense",
    "Syztgium jambos": "Syzygium jambos",
    "Syzygium cuminii": "Syzygium cumini",
    "Tabebuia roseo-alba": "Tabebuia roseoalba",
    "Tecoma scans": "Tecoma stans",
    "Teminalia mantaly": "Terminalia mantaly",
    "Termilia catappa": "Terminalia catappa",
    "Terminaia catappa": "Terminalia catappa",
    "Terminalia canappa": "Terminalia catappa",
    "Terminalia carappa": "Terminalia catappa",
    "Terminalia catapa": "Terminalia catappa",
    "Terminalia catppa": "Terminalia catappa",
    "Terminalia cattapa": "Terminalia catappa",
    "Terminallia catappa": "Terminalia catappa",
    "Terminilia catappa": "Terminalia catappa",
    "Terminlaia catappa": "Terminalia catappa",
    "Terninalia catappa": "Terminalia catappa",
    "Thitonia diversifolia": "Tithonia diversifolia",
    "Trema micrantha": "Trema micranthum",
    "Trema orientales": "Trema orientale",
    "Trema orientalis": "Trema orientale",
    "Trema tomentosa": "Trema tomentosum",
    "Treminalia catappa": "Terminalia catappa",
    "Tripalis americana": "Triplaris americana",
    "Tripilaris americana": "Triplaris americana",
    "Citrus aurantifolia": "Citrus x aurantiifolia",
    # --- Dortmund, Duisburg, Wesel, Norderstedt (species_audit.py --parquet, WCVP: no such name) ---
    "Fraxinus angustifolie": "Fraxinus angustifolia",  # Wesel
    "Zelkova serata": "Zelkova serrata",
    "Metasequoja glyptostroboides": "Metasequoia glyptostroboides",
    "Chamaecyperis pisifera": "Chamaecyparis pisifera",
    "Acer tatarium": "Acer tataricum",
    "Fagus syslvatica": "Fagus sylvatica",
    "Prunus lustianica": "Prunus lusitanica",
    # --- Batch 20 (Mountain View, Escondido, Fremont, Berkeley, Pasadena, Ventura, Ontario) ---
    "Fraxinus augustifola": "Fraxinus angustifolia",
    "Podpcarpis gracilior": "Afrocarpus gracilior",
    "Fraxinus angustifola": "Fraxinus angustifolia",
    "Lycianthus rantonnetii": "Lycianthes rantonnetii",
    "Salix bablylonica": "Salix babylonica",
    "Lycianthes rantonnei": "Lycianthes rantonnetii",
    "Citrus reticula": "Citrus reticulata",
    "Heptacodium miconioide": "Heptacodium miconioides",
    "Koelreteria paniculata": "Koelreuteria paniculata",
    "Crataegus phaenopyrus": "Crataegus phaenopyrum",
    "Melaleuca armilaris": "Melaleuca armillaris",
    "Tilia tomenosa": "Tilia tomentosa",
    "Prunus blieriana": "Prunus x blireana",
    "Liquidambar styracyflua": "Liquidambar styraciflua",
    "Syzygium austale": "Syzygium australe",
    "Rhapiolepis": "Rhaphiolepis",
    # --- Batch 19 (St. Louis Park, Loveland, Sarasota, Portland ME, San Mateo, Bozeman, Coral Springs) ---
    "Castenea dentata": "Castanea dentata",
    "Gleditsia triacantho": "Gleditsia triacanthos",
    "Ulmus davidana": "Ulmus davidiana",
    "Carpunus caroliniana": "Carpinus caroliniana",
    "Maackia amurense": "Maackia amurensis",
    "Prunus serrotina": "Prunus serotina",
    "Quercus gambelli": "Quercus gambelii",
    "Sherpherdia argentea": "Shepherdia argentea",
    "Ulmus davidiiana": "Ulmus davidiana",
    "Gingko bilboa": "Ginkgo biloba",
    "Swietenia mahogoni": "Swietenia mahagoni",
    "Elaeocarpus decipens": "Elaeocarpus decipiens",
    "Ailanthus atissima": "Ailanthus altissima",
    "Chameaecyparis thyoides": "Chamaecyparis thyoides",
    "Larix kaepheri": "Larix kaempferi",
    "Larix laricinia": "Larix laricina",
    "Liquidambar styracifua": "Liquidambar styraciflua",
    "Taxxus baccata": "Taxus baccata",
    "Zizyphus jujuba": "Ziziphus jujuba",
    "Gymnocladis dioicus": "Gymnocladus dioicus",
    "Beaucarnia recurvata": "Beaucarnea recurvata",
    "Eleocarpus decipiens": "Elaeocarpus decipiens",
    "Felicium decipiens": "Filicium decipiens",
    "Leucana leucocephala": "Leucaena leucocephala",
    "Ligustrum japanicum": "Ligustrum japonicum",
    "Livistona chinense": "Livistona chinensis",
    "Trachycarpus forunei": "Trachycarpus fortunei",
    "Bursera simarouba": "Bursera simaruba",
    "Colvillea racemose": "Colvillea racemosa",
    "Koelruetaria elegans": "Koelreuteria elegans",
    # --- Batch 18 (Oxnard, Evanston, Plano, Orland Park, Bend, Moorhead) ---
    "Acacia cyclopsis": "Acacia cyclops",
    "Ulmus thomasi": "Ulmus thomasii",
    "Cornus drumondii": "Cornus drummondii",
    "Fraxinus mandschurica": "Fraxinus mandshurica",
    "Prosopsis glandulosa": "Prosopis glandulosa",
    "Circidiphyllum japonicum": "Cercidiphyllum japonicum",
    "Magnolia x soulangea": "Magnolia x soulangeana",
    "Syringia": "Syringa",
    "Plantanus x hispanica": "Platanus x hispanica",
    "Shephardia argentea": "Shepherdia argentea",
    # --- Batch 16 (Bismarck, Springfield MO, Lansing, Port St. Lucie, Grand Junction, Boise) ---
    "Acer freemani": "Acer x freemanii",
    "Crataegus molis": "Crataegus mollis",
    "Halesia carolinana": "Halesia carolina",
    "Metasequoia glyptostrobiodes": "Metasequoia glyptostroboides",
    "Acoelorrhaphe wrightii": "Acoelorraphe wrightii",
    "Archontophoenix alexandre": "Archontophoenix alexandrae",
    "Calophyllum brasilense": "Calophyllum brasiliense",
    "Clusea rosea": "Clusia rosea",
    "Lagerstroemia speciose": "Lagerstroemia speciosa",
    "Livistona chinesis": "Livistona chinensis",
    "Myrcianthes fragans": "Myrcianthes fragrans",
    "Acer miyabi": "Acer miyabei",
    "Cladrastus kentukea": "Cladrastis kentukea",
    "Koelreutera paniculata": "Koelreuteria paniculata",
    "Larix larcinia": "Larix laricina",
    "Pinus flexilus": "Pinus flexilis",
    "Taxoidum distichum": "Taxodium distichum",
    "Tilia tcordata": "Tilia cordata",
    "Crataegus phaenophyrum": "Crataegus phaenopyrum",
    "Viburmum dentatum": "Viburnum dentatum",
    "Pinus uncinate": "Pinus uncinata",  # Fort St. John
    "Acacia menaloxylon": "Acacia melanoxylon",  # Bassendean
    "Allocausuarina littoralis": "Allocasuarina littoralis",  # Bassendean
    "Bouganvillia": "Bougainvillea",  # Bassendean
    "Callitris priessii": "Callitris preissii",  # Bassendean
    "Elaeocarpus reticulatis": "Elaeocarpus reticulatus",  # Bassendean
    "Fraxinus griffithi": "Fraxinus griffithii",  # Bassendean
    "Hakea petolaris": "Hakea petiolaris",  # Bassendean
    "Lagunaria pattersonii": "Lagunaria patersonia",  # Bassendean
    "Liquidambar styracciflua": "Liquidambar styraciflua",  # Bassendean
    "Persia americana": "Persea americana",  # Bassendean
    "Phoenix roebelini": "Phoenix roebelenii",  # Bassendean
    "Populus simonsii": "Populus simonii",  # Bassendean
    "Pyrus ussueriensis": "Pyrus ussuriensis",  # Bassendean
    "Sapium serbiferum": "Triadica sebifera",  # Bassendean
    "Metrosiderous excelsus": "Metrosideros excelsa",  # Bassendean
    "Phoenix roebellini": "Phoenix roebelenii",  # Bassendean
    "Eucalyptus pterocarpan": "Eucalyptus pterocarpa",  # Bassendean
    "Acacia floribuna": "Acacia floribunda",  # Colac Otway
    "Allocasuarina luehannii": "Allocasuarina luehmannii",  # Colac Otway
    "Banksia intergifolia": "Banksia integrifolia",  # Colac Otway
    "Cercis canadersis": "Cercis canadensis",  # Colac Otway
    "Eucalyptus mellidora": "Eucalyptus melliodora",  # Colac Otway
    "Eucalyptus nichollii": "Eucalyptus nicholii",  # Colac Otway
    "Fraxinus pennsyvanica": "Fraxinus pennsylvanica",  # Colac Otway
    "Jacaranda momosifolia": "Jacaranda mimosifolia",  # Colac Otway
    "Lophostermon confertus": "Lophostemon confertus",  # Colac Otway
    "Melaleuca lanceolota": "Melaleuca lanceolata",  # Colac Otway
    "Melaleuca stypheliodes": "Melaleuca styphelioides",  # Colac Otway
    "Olea ueropaea": "Olea europaea",  # Colac Otway
    "Photina glabra": "Photinia glabra",  # Colac Otway
    "Pittosporum eugeniodes": "Pittosporum eugenioides",  # Colac Otway
    "Plantanus orientalis": "Platanus orientalis",  # Colac Otway
    "Agonis juniperana": "Taxandria juniperina",  # Colac Otway
    "Agonis linearfolia": "Agonis linearifolia",  # Colac Otway
    "Eucalyptus botriodies": "Eucalyptus botryoides",  # Colac Otway
    "Protea specious": "Protea speciosa",  # Colac Otway
    "Sorbus american": "Sorbus americana",  # Prince George
    "Crataegus mordensis": "Crataegus x mordenensis",  # Prince George
    "Ziziphus mauritania": "Ziziphus mauritiana",  # Barcelona
    "Faxinus americana": "Fraxinus americana",  # Penticton
    "Fraxinus pennsylvania": "Fraxinus pennsylvanica",  # Penticton
    "Gleditsia tracanthos": "Gleditsia triacanthos",  # Penticton
    "Ostrya viriniana": "Ostrya virginiana",  # Penticton
    "Picea stichensis": "Picea sitchensis",  # Penticton
    "Populous tremula": "Populus tremula",  # Penticton
    "Quercus palestrus": "Quercus palustris",  # Penticton
    "Tilia cortada": "Tilia cordata",  # Penticton
    "Ostrya virginina": "Ostrya virginiana",  # Penticton
    "Picea stichenis": "Picea sitchensis",  # Penticton
    # Batch 14 (Sioux Falls, Surrey, Latrobe City, Barrie, Langley Township, Maple Ridge): each key absent from WCVP, each value accepted there.
    "Crataegus persimillis": "Crataegus persimilis",  # Surrey
    "Fraxinus exelsior": "Fraxinus excelsior",  # Surrey
    "Pinus tabulaeformis": "Pinus tabuliformis",  # Surrey
    "Ulmus pumilo": "Ulmus pumila",  # Surrey
    "Aesculus hippocasanum": "Aesculus hippocastanum",  # Langley Township
    "Cladastis kentukea": "Cladrastis kentukea",  # Langley Township
    "Pinus flexis": "Pinus flexilis",  # Langley Township
    "Ulmas davidiana": "Ulmus davidiana",  # Langley Township
    "Acer palmatun": "Acer palmatum",  # Latrobe City
    "Chamaecytisus prolifera": "Chamaecytisus proliferus",  # Latrobe City
    "Darcrycarpus darcrydioides": "Dacrycarpus dacrydioides",  # Latrobe City
    "Gleditisia": "Gleditsia",  # Barrie
    "Gleditisia triancanthos": "Gleditsia triacanthos",  # Barrie
    "Gymnocladus diocia": "Gymnocladus dioicus",  # Barrie
    "Quercus rubrum": "Quercus rubra",  # Barrie
    "Tilia flavenscens": "Tilia x flavescens",  # Barrie
    "Acer saccherinum": "Acer saccharinum",  # Barrie
    "Acer nigra": "Acer nigrum",  # Barrie
    "Amerlanchier": "Amelanchier",  # Barrie
    "Euonymous": "Euonymus",  # Barrie
    "Crataegus x mordenenis": "Crataegus x mordenensis",  # Barrie
    "Cladastis lutea": "Cladrastis kentukea",  # Barrie
    "Ulmus globra": "Ulmus glabra",  # Barrie
    "Saphora": "Sophora",  # Barrie
    "Cladrastis kentuckea": "Cladrastis kentukea",  # Sioux Falls
    "Prunus maacki": "Prunus maackii",  # Sioux Falls
    "Rhamns cathartica": "Rhamnus cathartica",  # Sioux Falls
    "Cartaegus ambigua": "Crataegus ambigua",  # Sioux Falls
    "Quercus muehlenvergii": "Quercus muehlenbergii",  # Sioux Falls
    # Batch 13 (Fareham, Launceston, Macedon Ranges, Fredericton, Medicine Hat, Greater Shepparton): each key absent from WCVP, each value accepted there.
    "Banksia spinosa": "Banksia spinulosa",  # Greater Shepparton
    "Grevillea rosemarinifolia": "Grevillea rosmarinifolia",  # Greater Shepparton
    "Koelreuteria paniculatum": "Koelreuteria paniculata",  # Greater Shepparton
    "Ligustrum japonicus": "Ligustrum japonicum",  # Greater Shepparton
    "Melaleuca salignus": "Melaleuca saligna",  # Greater Shepparton
    "Metasequoia glypotostroboides": "Metasequoia glyptostroboides",  # Greater Shepparton
    "Photinia x fraserii": "Photinia x fraseri",  # Greater Shepparton
    "Pistacia chilensis": "Pistacia chinensis",  # Greater Shepparton
    "Raphiolepis umbellata": "Rhaphiolepis umbellata",  # Greater Shepparton
    "Thuja plicatum": "Thuja plicata",  # Greater Shepparton
    "Westringea fruiticosa": "Westringia fruticosa",  # Greater Shepparton
    "Woolemia nobilis": "Wollemia nobilis",  # Greater Shepparton
    "Acer platinoides": "Acer platanoides",  # Fredericton
    "Fraxinus pennnsylvanica": "Fraxinus pennsylvanica",  # Fredericton
    "Phellodendron amurence": "Phellodendron amurense",  # Fredericton
    "Amalanchier": "Amelanchier",  # Fredericton
    "Gladitsia tricanthos": "Gleditsia triacanthos",  # Fredericton
    "Acer compestre": "Acer campestre",  # Fredericton
    "Celtis occcidentalis": "Celtis occidentalis",  # Fredericton
    "Fraxinus pannsylvanica": "Fraxinus pennsylvanica",  # Fredericton
    "Quercus imbracaria": "Quercus imbricaria",  # Fredericton
    "Acer patanoides": "Acer platanoides",  # Fredericton
    "Acer plantinoides": "Acer platanoides",  # Fredericton
    "Acer platanoidess": "Acer platanoides",  # Fredericton
    "Acer platnoides": "Acer platanoides",  # Fredericton
    "Acer sacchrinum": "Acer saccharinum",  # Fredericton
    "Acer sacchrum": "Acer saccharum",  # Fredericton
    "Acer sacharum": "Acer saccharum",  # Fredericton
    "Aesculus hippocastunum": "Aesculus hippocastanum",  # Fredericton
    "Amelanchier candensis": "Amelanchier canadensis",  # Fredericton
    "Larix larciana": "Larix laricina",  # Fredericton
    "Phellodendrun amurense": "Phellodendron amurense",  # Fredericton
    "Picea marianna": "Picea mariana",  # Fredericton
    "Pinus rsinosa": "Pinus resinosa",  # Fredericton
    "Prunus viginiana": "Prunus virginiana",  # Fredericton
    "Pyrus callerana": "Pyrus calleryana",  # Fredericton
    "Quercus palutris": "Quercus palustris",  # Fredericton
    "Acuba japonica": "Aucuba japonica",  # Macedon Ranges
    "Ceonothus papillosus": "Ceanothus papillosus",  # Macedon Ranges
    "Cotoneaster dameri": "Cotoneaster dammeri",  # Macedon Ranges
    "Crataegus coccineoides": "Crataegus coccinioides",  # Macedon Ranges
    "Euonomys japonicus": "Euonymus japonicus",  # Macedon Ranges
    "Angophera costata": "Angophora costata",  # Launceston
    "Eucalyptus viminalus": "Eucalyptus viminalis",  # Launceston
    "Virgillia": "Virgilia",  # Launceston
    "Thuaj occidentalis": "Thuja occidentalis",  # Launceston
    "Prunus blireiana": "Prunus x blireana",  # Launceston
    "Acer psuedoplatanus": "Acer pseudoplatanus",  # Fareham
    "Rhus typhrina": "Rhus typhina",  # Fareham
    "Trachycarpus fortunii": "Trachycarpus fortunei",  # Fareham
    "Betula papyrifica": "Betula papyrifera",  # Medicine Hat
    # Batch 12 (Cockburn, Bendigo, Basingstoke, York, Hastings, Red Deer): each key absent from WCVP, each value accepted there.
    "Eucalyptus albans": "Eucalyptus albens",  # Bendigo
    "Eucalyptus baxterii": "Eucalyptus baxteri",  # Bendigo
    "Eucalyptus lansdowniana": "Eucalyptus lansdowneana",  # Bendigo
    "Eucalytpus leucoxylon": "Eucalyptus leucoxylon",  # Bendigo
    "Geijera parvifolia": "Geijera parviflora",  # Bendigo
    "Genista monsplessulana": "Genista monspessulana",  # Bendigo
    "Maculara pomifera": "Maclura pomifera",  # Bendigo
    "Myoprum platycarpum": "Myoporum platycarpum",  # Bendigo
    "Euonomys japonica": "Euonymus japonicus",  # Bendigo
    "Exocarpus cupressiformis": "Exocarpos cupressiformis",  # Bendigo
    "Acacia spectablis": "Acacia spectabilis",  # Bendigo
    "Bouganvillea": "Bougainvillea",  # Bendigo
    "Ceonothus": "Ceanothus",  # Bendigo
    "Vibernum": "Viburnum",  # Bendigo
    "Vibernum tinus": "Viburnum tinus",  # Bendigo
    "Vibernum macrocephalum": "Viburnum macrocephalum",  # Bendigo
    # Batch 12 (Cockburn, Bendigo, Basingstoke, York, Hastings, Red Deer): each key absent from WCVP, each value accepted there.
    "Acer daviddii": "Acer davidii",  # Hastings
    "Alnus jorrulensis": "Alnus jorullensis",  # Hastings
    "Carya cordiformus": "Carya cordiformis",  # Hastings
    "Chamaecyparis pisefera": "Chamaecyparis pisifera",  # Hastings
    "Cornus capilata": "Cornus capitata",  # Hastings
    "Fraxinus augustifolia": "Fraxinus angustifolia",  # Hastings
    "Griselinea littoralis": "Griselinia littoralis",  # Hastings
    "Leptospernum": "Leptospermum",  # Hastings
    "Pinus pinastre": "Pinus pinaster",  # Hastings
    "Pittosporum eugenoides": "Pittosporum eugenioides",  # Hastings
    "Pterocarpa stenoptera": "Pterocarya stenoptera",  # Hastings
    "Quercus bicolour": "Quercus bicolor",  # Hastings
    "Quercus leucotricophora": "Quercus leucotrichophora",  # Hastings
    "Quercus lusitanicus": "Quercus lusitanica",  # Hastings
    "Quercus salicfolia": "Quercus salicifolia",  # Hastings
    "Robinia psuedoacacia": "Robinia pseudoacacia",  # Hastings
    "Shinus terebinthifolia": "Schinus terebinthifolia",  # Hastings
    "Vergillia": "Virgilia",  # Hastings
    "Acer platanoids": "Acer platanoides",  # Red Deer
    "Alnus viridus": "Alnus alnobetula",  # Red Deer
    "Brachychiton acerifolia": "Brachychiton acerifolius",  # Cockburn
    "Citharexylem spinosum": "Citharexylum spinosum",  # Cockburn
    "Cupaniopsis anacardiodes": "Cupaniopsis anacardioides",  # Cockburn
    "Eucalyptus forrestianna": "Eucalyptus forrestiana",  # Cockburn
    "Eucalyptus lanepoolei": "Eucalyptus lane-poolei",  # Cockburn
    "Eucalyptus vitrix": "Eucalyptus victrix",  # Cockburn
    "Melaleuca nesophylla": "Melaleuca nesophila",  # Cockburn
    "Metrosiderous excelsa": "Metrosideros excelsa",  # Cockburn
    "Tristanopsis laurina": "Tristaniopsis laurina",  # Cockburn
    "Crateagus monogyna": "Crataegus monogyna",  # York
    "Quercus robor": "Quercus robur",  # York
    "Acer saccarhinum": "Acer saccharinum",  # York
    "Acer japanicum": "Acer japonicum",  # York
    "Auraucaria araucana": "Araucaria araucana",  # York
    "Jugans regia": "Juglans regia",  # York
    "Metasequoia glyptosroboides": "Metasequoia glyptostroboides",  # York
    "Northofagus": "Nothofagus",  # York
    "Acer saccerhinum": "Acer saccharinum",  # York
    "Faxinus oxycarpa": "Fraxinus angustifolia",  # York
    "Cornus mass": "Cornus mas",  # Basingstoke
    "Gleditisia tricanthos": "Gleditsia triacanthos",  # Basingstoke
    # Batch 11 (Riverside, Oakland, Edinburgh, Belfast, Guelph, Providence): each key absent from WCVP, each value accepted there.
    "Acer pensylvanium": "Acer pensylvanicum",  # Edinburgh
    "Magnifera indica": "Mangifera indica",  # Oakland
    "Philladelphus coronarius": "Philadelphus coronarius",  # Oakland
    # Batch 11 (Riverside, Oakland, Edinburgh, Belfast, Guelph, Providence): each key absent from WCVP, each value accepted there.
    "Tilla cordata": "Tilia cordata",  # Belfast
    "Tilla mongolica": "Tilia mongolica",  # Belfast
    "Tilla platyphyllos": "Tilia platyphyllos",  # Belfast
    "Tilla x euchlora": "Tilia x euchlora",  # Belfast
    "Tilla x europaea": "Tilia x europaea",  # Belfast
    "Tilla americana": "Tilia americana",  # Salem MA
    "Ultmus americana": "Ulmus americana",  # Salem MA
    "Castanea dentate": "Castanea dentata",  # Salem MA
    "Tilla": "Tilia",  # Belfast
    "Davidia involcrata": "Davidia involucrata",  # Belfast
    "Ilex acqufolium": "Ilex aquifolium",  # Belfast
    "Nothofagus dombeyii": "Nothofagus dombeyi",  # Belfast
    "Populus x canesces": "Populus x canescens",  # Belfast
    "Abies nornandiana": "Abies nordmanniana",  # Belfast
    "Crataegus crus-gali": "Crataegus crus-galli",  # Providence
    "Koelrenteria paniculata": "Koelreuteria paniculata",  # Providence
    "Liquidambar syraciflua": "Liquidambar styraciflua",  # Providence
    "Pinus artistata": "Pinus aristata",  # Providence
    "Acacia retiniodes": "Acacia retinodes",  # Riverside
    "Phoenix loureirii": "Phoenix loureiroi",  # Riverside
    "Sambucus caerulea": "Sambucus cerulea",  # Riverside
    "Cupresssus guadalupensis": "Cupressus guadalupensis",  # Riverside
    "Rhamus cathartica": "Rhamnus cathartica",  # Guelph
    # Batch 10 (Oakville, Rochester, Syracuse, Las Vegas, Brest, Groningen): each key absent from WCVP, each value accepted there.
    "Acer plantanoides": "Acer platanoides",  # Oakville
    "Aesculus hippocastinum": "Aesculus hippocastanum",  # Oakville
    "Caltalpa speciosa": "Catalpa speciosa",  # Oakville
    "Carya cordaformis": "Carya cordiformis",  # Oakville
    "Gladitsia triacanthos": "Gleditsia triacanthos",  # Oakville
    "Juglens cineria": "Juglans cinerea",  # Oakville
    "Picea pungns": "Picea pungens",  # Oakville
    "Populous tremuloides": "Populus tremuloides",  # Oakville
    "Salix babylonia": "Salix babylonica",  # Oakville
    "Salix discolour": "Salix discolor",  # Oakville
    "Ulmus amaricana": "Ulmus americana",  # Oakville
    "Halesia tetrapetera": "Halesia carolina",  # Syracuse
    "Ailanthus altissimus": "Ailanthus altissima",  # Las Vegas
    "Casuarinia cunninghamiana": "Casuarina cunninghamiana",  # Las Vegas
    "Eriobotyra japonica": "Eriobotrya japonica",  # Las Vegas
    "Quercus muhlenbergii": "Quercus muehlenbergii",  # Las Vegas
    "Ulmus amaericana": "Ulmus americana",  # Las Vegas
    "Albizzia julibrissin": "Albizia julibrissin",  # Brest
    "Araucaria heterophylia": "Araucaria heterophylla",  # Brest
    "Arbustus unedo": "Arbutus unedo",  # Brest
    "Bettula utilis": "Betula utilis",  # Brest
    "Bouginvillea": "Bougainvillea",  # Brest
    "Buckinghamia celtissima": "Buckinghamia celsissima",  # Brest
    "Caliandra": "Calliandra",  # Brest
    "Caliandra surinamensis": "Calliandra surinamensis",  # Brest
    "Camelia reticulata": "Camellia reticulata",  # Brest
    "Camelia sasanqua": "Camellia sasanqua",  # Brest
    "Catalpa bignioides": "Catalpa bignonioides",  # Brest
    "Cerstrum nocturum": "Cestrum nocturnum",  # Brest
    "Dodonea viscosa": "Dodonaea viscosa",  # Brest
    "Draceana draco": "Dracaena draco",  # Brest
    "Drymis winteri": "Drimys winteri",  # Brest
    "Durancta erecta": "Duranta erecta",  # Brest
    "Enkianthus perrulatus": "Enkianthus perulatus",  # Brest
    "Eucalyptus dalrimpleana": "Eucalyptus dalrympleana",  # Brest
    "Euomynus lucidus": "Euonymus lucidus",  # Brest
    "Hoeria angustifolia": "Hoheria angustifolia",  # Brest
    "Jubaea chiliensis": "Jubaea chilensis",  # Brest
    "Lagerstomia indica": "Lagerstroemia indica",  # Brest
    "Lagerstromia indiia": "Lagerstroemia indica",  # Brest
    "Lagestroemia": "Lagerstroemia",  # Brest
    "Linodendron tulipifera": "Liriodendron tulipifera",  # Brest
    "Livistonia chinensis": "Livistona chinensis",  # Brest
    "Magnolia campbelli": "Magnolia campbellii",  # Brest
    "Malus bacatta": "Malus baccata",  # Brest
    "Mangolia": "Magnolia",  # Brest
    "Metasequoia glybtostroiboides": "Metasequoia glyptostroboides",  # Brest
    "Metasequoia glyptostroboiies": "Metasequoia glyptostroboides",  # Brest
    "Parotia persica": "Parrotia persica",  # Brest
    "Phoenix canarienris": "Phoenix canariensis",  # Brest
    "Phoenix roebellinii": "Phoenix roebelenii",  # Brest
    "Pinus engelmanni": "Pinus engelmannii",  # Brest
    "Populus yuana": "Populus wuana",  # Brest
    "Prunus cerassus": "Prunus cerasus",  # Brest
    "Prunus incisus": "Prunus incisa",  # Brest
    "Pyrus pirifolia": "Pyrus pyrifolia",  # Brest
    "Qercus suber": "Quercus suber",  # Brest
    "Quercus casteneifolia": "Quercus castaneifolia",  # Brest
    "Quercus petraena": "Quercus petraea",  # Brest
    "Quercus sessifolia": "Quercus sessilifolia",  # Brest
    "Shinus molle": "Schinus molle",  # Brest
    "Siadopitys verticillata": "Sciadopitys verticillata",  # Brest
    "Sorbus cachmiriana": "Sorbus cashmiriana",  # Brest
    "Stewartia pseudocamilia": "Stewartia pseudocamellia",  # Brest
    "Styrax obasia": "Styrax obassia",  # Brest
    "Syagrus romanzoffina": "Syagrus romanzoffiana",  # Brest
    "Syagrus rosmanzoffiana": "Syagrus romanzoffiana",  # Brest
    "Syagrus rozmanzoffiana": "Syagrus romanzoffiana",  # Brest
    "Tetracentron sinensis": "Tetracentron sinense",  # Brest
    "Tracycarpus fortunei": "Trachycarpus fortunei",  # Brest
    "Umbellaria californica": "Umbellularia californica",  # Brest
    "Malus floribonda": "Malus x floribunda",  # Brest
    "Abies balsemea": "Abies balsamea",  # Groningen
    "Alnus glutinose": "Alnus glutinosa",  # Groningen
    "Magnolia tripetata": "Magnolia tripetala",  # Groningen
    "Pterostyrax corymbosa": "Pterostyrax corymbosus",  # Groningen
    "Rhus typina": "Rhus typhina",  # Groningen
    "Robinia x magaretta": "Robinia x margaretta",  # Groningen
    # Batch 9 (Madison, Richmond, Spokane, Waterloo, Nantes, Santa Monica): each key absent from WCVP, each value accepted there.
    "Prunus serotinia": "Prunus serotina",  # Richmond
    "Tillia x euchlora": "Tilia x euchlora",  # Richmond
    "Euonymus alata": "Euonymus alatus",  # Richmond
    "Quercus nuttalli": "Quercus texana",  # Richmond
    "Agatis robusta": "Agathis robusta",  # Nantes
    "Cornus nuttalii": "Cornus nuttallii",  # Nantes
    "Eretia acuminata": "Ehretia acuminata",  # Nantes
    "Eucomia ulmoides": "Eucommia ulmoides",  # Nantes
    "Jubea chilensis": "Jubaea chilensis",  # Nantes
    "Liquidambar acalyna": "Liquidambar acalycina",  # Nantes
    "Magnolia campbelii": "Magnolia campbellii",  # Nantes
    "Magnolia delavayii": "Magnolia delavayi",  # Nantes
    "Mallotus japonicum": "Mallotus japonicus",  # Nantes
    "Musa accuminata": "Musa acuminata",  # Nantes
    "Myrica pennsylvanica": "Myrica pensylvanica",  # Nantes
    "Osmanthus fragans": "Osmanthus fragrans",  # Nantes
    "Picrasma quassoides": "Picrasma quassioides",  # Nantes
    "Pinus yunnannensis": "Pinus yunnanensis",  # Nantes
    "Prunus jamasukara": "Prunus jamasakura",  # Nantes
    "Prunus x yedoense": "Prunus x yedoensis",  # Nantes
    "Pteroceltis tatarinowi": "Pteroceltis tatarinowii",  # Nantes
    "Quercus cambyi": "Quercus canbyi",  # Nantes
    "Quercus chrysolepsis": "Quercus chrysolepis",  # Nantes
    "Quercus pillyreoides": "Quercus phillyreoides",  # Nantes
    "Quercus schumardii": "Quercus shumardii",  # Nantes
    "Quercus x libannerri": "Quercus x libanerris",  # Nantes
    "Quercus x ludoniciana": "Quercus x ludoviciana",  # Nantes
    "Salix vinimalis": "Salix viminalis",  # Nantes
    "Tilia kuisiana": "Tilia kiusiana",  # Nantes
    "Auranticarpa rhombifolium": "Auranticarpa rhombifolia",  # Santa Monica
    "Amelancheir laevis": "Amelanchier laevis",  # Waterloo
    "Betula alleghaneinsis": "Betula alleghaniensis",  # Waterloo
    "Gymnodladus dioicus": "Gymnocladus dioicus",  # Waterloo
    "Rhamnus carthartica": "Rhamnus cathartica",  # Waterloo
    "Ptelea trifolia": "Ptelea trifoliata",  # Madison
    # Batch 8 (San Diego, Kitchener, Sydney, Louisville, Montpellier, Grenoble): each key absent from WCVP, each value accepted there.
    "Rosa lucieae": "Rosa luciae",  # Montpellier
    "Platanus x acerfolia": "Platanus x hispanica",  # Kitchener
    "Koelreuteria paniculate": "Koelreuteria paniculata",  # Louisville
    "Oxydendrum arboretum": "Oxydendrum arboreum",  # Louisville
    "Acacia podalyrifolia": "Acacia podalyriifolia",  # Sydney
    "Alectryon excelsum": "Alectryon excelsus",  # Sydney
    "Bizmarckia nobilis": "Bismarckia nobilis",  # Sydney
    "Ceiba speciose": "Ceiba speciosa",  # Sydney
    "Elaeocarpus eumundii": "Elaeocarpus eumundi",  # Sydney
    "Euphorbia pulcherima": "Euphorbia pulcherrima",  # Sydney
    "Koelreutaria bipinnata": "Koelreuteria bipinnata",  # Sydney
    "Tilia tomensa": "Tilia tomentosa",  # Grenoble
    "Taxodium distychum": "Taxodium distichum",  # Grenoble
    "Aulnus cordata": "Alnus cordata",  # Grenoble
    "Gleditsia triacanthose": "Gleditsia triacanthos",  # Grenoble
    "Prunus x yeodensis": "Prunus x yedoensis",  # Grenoble
    "Celtis siliquastrum": "Cercis siliquastrum",  # Grenoble
    "Pterocarya stenoptea": "Pterocarya stenoptera",  # Grenoble
    "Celtis autralias": "Celtis australis",  # Grenoble
    "Celtis autralid": "Celtis australis",  # Grenoble
    "Celtis occidentaliq": "Celtis occidentalis",  # Grenoble
    "Dyospiros kaki": "Diospyros kaki",  # Grenoble
    "Punus avium": "Prunus avium",  # Grenoble
    "Pinus serrulata": "Prunus serrulata",  # Grenoble
    "Pinus calleryana": "Pyrus calleryana",  # Grenoble
    "Cinnamomum burmannii": "Cinnamomum burmanni",  # San Diego
    "Dimocarpus longon": "Dimocarpus longan",  # San Diego
    "Grevillea banskii": "Grevillea banksii",  # San Diego
    "Lirodendron tulipifera": "Liriodendron tulipifera",  # San Diego
    "Paulowinia kawakamii": "Paulownia kawakamii",  # San Diego
    # Batch 7 (Bordeaux, Strasbourg, Eindhoven, Bern, Rennes, Antwerp): each key absent from WCVP, each value accepted there.
    "Carya illinoinessis": "Carya illinoinensis",  # Strasbourg
    "Chionanthus retesus": "Chionanthus retusus",  # Strasbourg
    "Laburnum x waterei": "Laburnum x watereri",  # Strasbourg
    "Prunus institia": "Prunus insititia",  # Strasbourg
    "Prunus x yedonensis": "Prunus x yedoensis",  # Strasbourg
    "Sassafras albudum": "Sassafras albidum",  # Strasbourg
    "Thuya": "Thuja",  # Strasbourg
    "Thuya plicata": "Thuja plicata",  # Strasbourg
    "Thuya orientalis": "Platycladus orientalis",  # Strasbourg
    "Pistacia sinensis": "Pistacia chinensis",  # Strasbourg
    "Prunus x hillierii": "Prunus x hillieri",  # Strasbourg
    "Prunus x schmitii": "Prunus x schmittii",  # Strasbourg
    "Cupressocyparis x leylandii": "Cupressus x leylandii",  # Strasbourg
    "Populus x euroamericana": "Populus x canadensis",  # Strasbourg
    "Acer maximowiiczianum": "Acer maximowiczianum",  # Antwerp
    "Magnolia tripelata": "Magnolia tripetala",  # Antwerp
    "Picea engelmanni": "Picea engelmannii",  # Antwerp
    "Quercus x rosaceae": "Quercus x rosacea",  # Antwerp
    "Salix exiga": "Salix exigua",  # Antwerp
    "Toxicodendron verniciflua": "Toxicodendron vernicifluum",  # Antwerp
    "Acer campestris": "Acer campestre",  # Rennes
    "Aesculus hippcastanum": "Aesculus hippocastanum",  # Rennes
    "Aesculus hyppocastanum": "Aesculus hippocastanum",  # Rennes
    "Calocedrus deccurens": "Calocedrus decurrens",  # Rennes
    "Crataegus riypidophylla": "Crataegus rhipidophylla",  # Rennes
    "Crataegus x lavalleri": "Crataegus x lavalleei",  # Rennes
    "Decaisnea fragesii": "Decaisnea fargesii",  # Rennes
    "Ehretia dicknonii": "Ehretia dicksonii",  # Rennes
    "Heptacodium miconoides": "Heptacodium miconioides",  # Rennes
    "Liriodendron chinensis": "Liriodendron chinense",  # Rennes
    "Quercus castanaefolia": "Quercus castaneifolia",  # Rennes
    "Quercus dendata": "Quercus dentata",  # Rennes
    "Rhus thyphina": "Rhus typhina",  # Rennes
    "Salix acerifolia": "Salix acutifolia",  # Rennes
    "Salix hookerianum": "Salix hookeriana",  # Rennes
    "Salix rosemarinifolia": "Salix rosmarinifolia",  # Rennes
    "Saxegothea conspicua": "Saxegothaea conspicua",  # Rennes
    "Tilia dasystila": "Tilia dasystyla",  # Rennes
    "Ulmus laevi": "Ulmus laevis",  # Rennes
    "Ulmus x holandia": "Ulmus x hollandica",  # Rennes
    "Alnus gutinosa": "Alnus glutinosa",  # Bordeaux
    "Arbustus x andrachnoides": "Arbutus x andrachnoides",  # Bordeaux
    "Brachychiton populneum": "Brachychiton populneus",  # Bordeaux
    "Quercus muelhenbergii": "Quercus muehlenbergii",  # Bordeaux
    "Prunus subhertilla": "Prunus x subhirtella",  # Eindhoven
    "Pinus griffitii": "Pinus wallichiana",  # Eindhoven
    # Batch 6 (Hamilton, Utrecht, Toulouse, Geneva, Leipzig, Wellington): each key absent from WCVP, each value accepted there.
    "Asimini triloba": "Asimina triloba",  # Utrecht
    "Carya illioinensis": "Carya illinoinensis",  # Utrecht
    "Coryllus avelana": "Corylus avellana",  # Utrecht
    "Diospyros virginiaca": "Diospyros virginiana",  # Utrecht
    "Qeurcus palustris": "Quercus palustris",  # Utrecht
    "Quecus robur": "Quercus robur",  # Utrecht
    "Quercus palustrus": "Quercus palustris",  # Utrecht
    "Tillia cordata": "Tilia cordata",  # Utrecht
    "Abies numindica": "Abies numidica",  # Toulouse
    "Cercidyphyllum japonicum": "Cercidiphyllum japonicum",  # Toulouse
    "Cercidyphyllum magnificum": "Cercidiphyllum magnificum",  # Toulouse
    "Cladastris": "Cladrastis",  # Toulouse
    "Cotoneaster franchettii": "Cotoneaster franchetii",  # Toulouse
    "Cryptomeria japonicum": "Cryptomeria japonica",  # Toulouse
    "Euonymus japonicum": "Euonymus japonicus",  # Toulouse
    "Ilex aquilifolium": "Ilex aquifolium",  # Toulouse
    "Lagestroemia indica": "Lagerstroemia indica",  # Toulouse
    "Metasequoia glybtostroboides": "Metasequoia glyptostroboides",  # Toulouse
    "Quercus pyrenaicum": "Quercus pyrenaica",  # Toulouse
    "Alectyron excelsus": "Alectryon excelsus",  # Wellington
    "Camelia japonica": "Camellia japonica",  # Wellington
    "Eucalyptus cineria": "Eucalyptus cinerea",  # Wellington
    "Eucalyptus leucoxlyon": "Eucalyptus leucoxylon",  # Wellington
    "Paraserianthes lophanthia": "Paraserianthes lophantha",  # Wellington
    "Pinus thumbergii": "Pinus thunbergii",  # Wellington
    "Prumnopytis taxifolia": "Prumnopitys taxifolia",  # Wellington
    "Quercus cannarienis": "Quercus canariensis",  # Wellington
    "Prumnopytis ferruginea": "Prumnopitys ferruginea",  # Wellington
    "Tilia europea": "Tilia x europaea",  # Wellington
    "Cuppressus": "Cupressus",  # Leipzig
    "Robinia pseudoaccacia": "Robinia pseudoacacia",  # Leipzig
    "Carya laclniosa": "Carya laciniosa",  # Hamilton
    "Euonymus atropurpurea": "Euonymus atropurpureus",  # Hamilton
    "Fagus sylvatic": "Fagus sylvatica",  # Hamilton
    "Fraxlnus nigra": "Fraxinus nigra",  # Hamilton
    "Juglans clnerea": "Juglans cinerea",  # Hamilton
    "Larix lariclna": "Larix laricina",  # Hamilton
    "Pinus rigtda": "Pinus rigida",  # Hamilton
    "Prunus vlrginiana": "Prunus virginiana",  # Hamilton
    "Quercus cocclnea": "Quercus coccinea",  # Hamilton
    "Robinia pseudoacacla": "Robinia pseudoacacia",  # Hamilton
    "Thuja occldentalis": "Thuja occidentalis",  # Hamilton
    "Chamaecyparis nootkatensts": "Cupressus nootkatensis",  # Hamilton
    "Lmus": "Ulmus",  # Hamilton
    # Batch 5 (Lisbon, Ghent, Bristol, Canberra, Christchurch, Fingal): each key absent from WCVP, each value accepted there.
    "Schinnus terebinthifolius": "Schinus terebinthifolia",
    "Lochroma cyaneum": "Iochroma cyaneum",
    "Prunus amigdalus": "Prunus amygdalus",
    "Chamaecyparissus obtusa": "Chamaecyparis obtusa",
    "Jasminum officinalis": "Jasminum officinale",
    "Aloysia citriodora": "Aloysia citrodora",
    "Ulmus leavis": "Ulmus laevis",
    "Quercus pallustris": "Quercus palustris",
    "Prunus gondouinnii": "Prunus x gondouinii",
    "Quercus binundorum": "Quercus x bimundorum",
    "Celtis autralis": "Celtis australis",
    "Cedrus libanii": "Cedrus libani",
    "Betula utilus": "Betula utilis",
    "Castanea dentana": "Castanea dentata",
    "Cercius canadensis": "Cercis canadensis",
    "Juniperus virginiata": "Juniperus virginiana",
    "Prunus domestic": "Prunus domestica",
    "Qeurcus coccinea": "Quercus coccinea",
    "Crataegus crus-gallii": "Crataegus crus-galli",
    "Eucalyptus gunii": "Eucalyptus gunnii",
    "Tetradium danielli": "Tetradium daniellii",
    "Thujopsis dolobrata": "Thujopsis dolabrata",
    "Liquidamber acalycina": "Liquidambar acalycina",
    "Picea brewerana": "Picea breweriana",
    "Stuartia pseudocamellia": "Stewartia pseudocamellia",
    "Melaleuca linarifolia": "Melaleuca linariifolia",
    "Eucalyptus agrophilia": "Eucalyptus argophloia",
    "Eucalyptus acaciformis": "Eucalyptus acaciiformis",
    "Callistemon citrinis": "Melaleuca citrina",
    "Calothamnus quadrifolis": "Melaleuca quadrifida",
    "X cuppressocyparis leylandii": "Cupressus x leylandii",
    "Pseudopanax crassifolium": "Pseudopanax crassifolius",
    "Crataegus laevigatus": "Crataegus laevigata",
    "Sophora microhylla": "Sophora microphylla",
    "Copromsa": "Coprosma",
    "Lagerstromeria indica": "Lagerstroemia indica",
    "Juglans hindisii": "Juglans hindsii",
    "Melaleuca quarosa": "Melaleuca squarrosa",
    "Pterocarya x rehderana": "Pterocarya x rehderiana",
    "Taiwania cyptomerioides": "Taiwania cryptomerioides",
    "Abies nephrolepsis": "Abies nephrolepis",
    "Brachychiton gregori": "Brachychiton gregorii",
    "Fitzroya cupressioides": "Fitzroya cupressoides",
    "Liquidambar formosa": "Liquidambar formosana",
    "Plantanus": "Platanus",
    "Rhaphiolepsis indica": "Rhaphiolepis indica",
    "Rhododendron araboreum": "Rhododendron arboreum",
    "Styrax hemsleyana": "Styrax hemsleyanus",
    "Corylus colorna": "Corylus colurna",
    "Amelanchier lamarchii": "Amelanchier x lamarckii",
    "Robinia pseudocacia": "Robinia pseudoacacia",
    "Abies nordmanianna": "Abies nordmanniana",
    "Pyracantha coccinia": "Pyracantha coccinea",
    "Amelanchier alniflora": "Amelanchier alnifolia",
    # Batch 4 (Lyon, Madrid, Hamburg, Cologne, Frankfurt): each key absent from WCVP, each value accepted there.
    "Cercis silliquastrum": "Cercis siliquastrum",
    "Abies vejari": "Abies vejarii",
    "Quercus phillyraeoides": "Quercus phillyreoides",
    "Zelkova schneiderana": "Zelkova schneideriana",
    "Quercus ryzophylla": "Quercus rysophylla",
    "Acer pennsylvanicum": "Acer pensylvanicum",
    "Quercus wizlizenii": "Quercus wislizeni",
    "Hibiscus synosyriacus": "Hibiscus sinosyriacus",
    "Evodia daniellii": "Tetradium daniellii",
    "Evodia hupehensis": "Tetradium daniellii",
    "Malus pumilla": "Malus domestica",
    "Crataegus ripidophylla": "Crataegus rhipidophylla",
    "Acer freemannii": "Acer x freemanii",
    "Salix elaeagnos": "Salix eleagnos",
    "Ilex altaclarensis": "Ilex x altaclerensis",
    "Cladastris lutea": "Cladrastis kentukea",
    "Crataegus lavallei": "Crataegus x lavalleei",
    "Tilia platiphyllos": "Tilia platyphyllos",
    "Pyrus calleriana": "Pyrus calleryana",
    "Amelanchier lamarkii": "Amelanchier x lamarckii",
    "Acer speudoplatanus": "Acer pseudoplatanus",
    "Acer shirasawanun": "Acer shirasawanum",
    "Calocedro decurrens": "Calocedrus decurrens",
    "Caria illinoinensis": "Carya illinoinensis",
    "Cefalotaxus fortunei": "Cephalotaxus fortunei",
    "Cunningamia lanceolata": "Cunninghamia lanceolata",
    "Elaegnus angustifolia": "Elaeagnus angustifolia",
    "Magnolia acumunata": "Magnolia acuminata",
    "Magnolia lilliflora": "Magnolia liliiflora",
    "Pistacia chinenesis": "Pistacia chinensis",
    "Quercus libanii": "Quercus libani",
    "Sciadopitis verticillata": "Sciadopitys verticillata",
    "Stewartia pseudocamelia": "Stewartia pseudocamellia",
    "Fontanesia phillyreodes": "Fontanesia philliraeoides",
    "Pyrus betulaefolia": "Pyrus betulifolia",
    "Quercus castaenifolia": "Quercus castaneifolia",
    "Carpinus betula": "Carpinus betulus",
    "Cottoneaster glaucophyllus": "Cotoneaster glaucophyllus",
    "Eucalyptus virdis": "Eucalyptus viridis",
    "Eucalyptus landsdowneana": "Eucalyptus lansdowneana",
    "Corymbia callophylla": "Corymbia calophylla",
    "Eucalyptus siedroxylon": "Eucalyptus sideroxylon",
    "Casurina cunninghamiana": "Casuarina cunninghamiana",
    "Melia azadarach": "Melia azedarach",
    "Quercus engelmanii": "Quercus engelmannii",
    "Malaleuca quinquenervia": "Melaleuca quinquenervia",
    "Phoenix dadtyifera": "Phoenix dactylifera",
    "Pinus jeffreyii": "Pinus jeffreyi",
    "Casurina": "Casuarina",
    "Garrya eleptica": "Garrya elliptica",
    "Largerstromia indica": "Lagerstroemia indica",
    "Zelkova seratta": "Zelkova serrata",
    "Ceratonia silqua": "Ceratonia siliqua",
    "Pistachio vera": "Pistacia vera",
    "Vitex luscens": "Vitex lucens",
    "Eucalyptus blakleyi": "Eucalyptus blakelyi",
    "Fraxinus angustigolia": "Fraxinus angustifolia",
    "Lagerstromia indica": "Lagerstroemia indica",
    "Liquidambar straciflua": "Liquidambar styraciflua",
    "Acacia podalyriaefolia": "Acacia podalyriifolia",
    "Acacia retinoides": "Acacia retinodes",
    "Araucaria bidwilli": "Araucaria bidwillii",
    "Archontopheonix cunninghamiana": "Archontophoenix cunninghamiana",
    "Buxus semperivirens": "Buxus sempervirens",
    "Camellia sasangua": "Camellia sasanqua",
    "Castaneopis": "Castanopsis",
    "Catalpa bignonoides": "Catalpa bignonioides",
    "Citrus xlimon": "Citrus x limon",
    "Cupressus torolusa": "Cupressus torulosa",
    "Eucalyptus micorcorys": "Eucalyptus microcorys",
    "Fraxinus excelsoir": "Fraxinus excelsior",
    "Hibiscus syriascus": "Hibiscus syriacus",
    "Jacaranda mimosaefolia": "Jacaranda mimosifolia",
    "Jacarandra mimosifolia": "Jacaranda mimosifolia",
    "Lauris nobilis": "Laurus nobilis",
    "Leptospermum obavatum": "Leptospermum obovatum",
    "Ligustrum sinensis": "Ligustrum sinense",
    "Liquidamber formosana": "Liquidambar formosana",
    "Melaleuca rugulosus": "Melaleuca rugulosa",
    "Melia azederach": "Melia azedarach",
    "Olea europa": "Olea europaea",
    "Pinus halapensis": "Pinus halepensis",
    "Populus x candadenis": "Populus x canadensis",
    "Prunus armenaica": "Prunus armeniaca",
    "Pyrus calleryanna": "Pyrus calleryana",
    "Quercus petrea": "Quercus petraea",
    "Ulmus xhollandica": "Ulmus x hollandica",
    "Virgillia oroboides": "Virgilia oroboides",
    "Acer beurgerianum": "Acer buergerianum",
    "Koelreutaria paniculata": "Koelreuteria paniculata",
    "Melalueca uncinata": "Melaleuca uncinata",
    "Abies balsamaea": "Abies balsamea",
    "Acacia mearsnii": "Acacia mearnsii",
    "Acer buergeranum": "Acer buergerianum",
    "Acer monspessolanum": "Acer monspessulanum",
    "Acer platenoides": "Acer platanoides",
    "Acer tartaricum": "Acer tataricum",
    "Acer tatricum": "Acer tataricum",
    "Acer x freeman": "Acer x freemanii",
    "Acer x freemani": "Acer x freemanii",
    "Acer x freemannii": "Acer x freemanii",
    "Acer x fremannii": "Acer x freemanii",
    "Aeilanthus altissima": "Ailanthus altissima",
    "Alibizia julibrissin": "Albizia julibrissin",
    "Allianthus altissima": "Ailanthus altissima",
    "Amelachier ovalis": "Amelanchier ovalis",
    "Amelanchier laeviss": "Amelanchier laevis",
    "Betula dahurica": "Betula davurica",
    "Betula papirifera": "Betula papyrifera",
    "Brachychiton acerifolium": "Brachychiton acerifolius",
    "Brachychiton pupulneum": "Brachychiton populneus",
    "Brachychiton rupestre": "Brachychiton rupestris",
    "Brahea aramata": "Brahea armata",
    "Buddleia alternifolia": "Buddleja alternifolia",
    "Buddleia davidii": "Buddleja davidii",
    "Butya capitata": "Butia capitata",
    "Calliandra tweedii": "Calliandra tweediei",
    "Calodendron capense": "Calodendrum capense",
    "Caragana arboresense": "Caragana arborescens",
    "Carpinus betulas": "Carpinus betulus",
    "Carpinus caroliana": "Carpinus caroliniana",
    "Carpinus turczaninowii": "Carpinus turczaninovii",
    "Carya illinoensis": "Carya illinoinensis",
    "Carya illinoiensis": "Carya illinoinensis",
    "Catalpa xerubescens": "Catalpa x erubescens",
    "Cedrus deodora": "Cedrus deodara",
    "Cephalotaxus harringtonii": "Cephalotaxus harringtonia",
    "Cercidiphyllym japonicum": "Cercidiphyllum japonicum",
    "Cercidiphylum japonicum": "Cercidiphyllum japonicum",
    "Ceridiphyllum japonicum": "Cercidiphyllum japonicum",
    "Chionanthus retusa": "Chionanthus retusus",
    "Chiranthodendron pentadactyl": "Chiranthodendron pentadactylon",
    "Clerodendron bungei": "Clerodendrum bungei",
    "Clerodendron trichotomum": "Clerodendrum trichotomum",
    "Cocus nucifera": "Cocos nucifera",
    "Corylus avellena": "Corylus avellana",
    "Corylus columa": "Corylus colurna",
    "Corynocarpus laevigata": "Corynocarpus laevigatus",
    "Crataegas monogyna": "Crataegus monogyna",
    "Crataegus crusgalli": "Crataegus crus-galli",
    "Crataegus leavigata": "Crataegus laevigata",
    "Crataegus phaenopyru": "Crataegus phaenopyrum",
    "Crataegus x lavallei": "Crataegus x lavalleei",
    "Crataegus x mordensis": "Crataegus x mordenensis",
    "Diospyros virginia": "Diospyros virginiana",
    "Elaeagnus augustifolia": "Elaeagnus angustifolia",
    "Eleagnus angustifolia": "Elaeagnus angustifolia",
    "Eleagnus pungent": "Elaeagnus pungens",
    "Eriobotrya japonicum": "Eriobotrya japonica",
    "Eucalyptus lehmanni": "Eucalyptus lehmannii",
    "Eucalyptus macranda": "Eucalyptus macrandra",
    "Eucalyptus viminallis": "Eucalyptus viminalis",
    "Euonymous europaeeus": "Euonymus europaeus",
    "Euonymus altus": "Euonymus alatus",
    "Euonymus japonica": "Euonymus japonicus",
    "Fontanesia phillyreoides": "Fontanesia philliraeoides",
    "Fraxinus anthoxyloides": "Fraxinus xanthoxyloides",
    "Fraxinus ianuginosa": "Fraxinus lanuginosa",
    "Fraxinus pennsylvancia": "Fraxinus pennsylvanica",
    "Fraxinus pennsylvanicum": "Fraxinus pennsylvanica",
    "Gingko biloba": "Ginkgo biloba",
    "Gymnocladus dioica": "Gymnocladus dioicus",
    "Hibiscus syriaca": "Hibiscus syriacus",
    "Ilanthus altissima": "Ailanthus altissima",
    "Juglans mandschurica": "Juglans mandshurica",
    "Koelruiteria paniculata": "Koelreuteria paniculata",
    "Lagunaria patersonii": "Lagunaria patersonia",
    "Lagunaria petersonii": "Lagunaria patersonia",
    "Larix siberica": "Larix sibirica",
    "Leptospermum scoparia": "Leptospermum scoparium",
    "Ligustrum vulgaris": "Ligustrum vulgare",
    "Lilirodendron tulipifera": "Liriodendron tulipifera",
    "Liquidambar stryaciflua": "Liquidambar styraciflua",
    "Liriodrendron tulipifera": "Liriodendron tulipifera",
    "Livistrona australis": "Livistona australis",
    "Maackia amerunsis": "Maackia amurensis",
    "Maakia amurensis": "Maackia amurensis",
    "Magnolia denudate": "Magnolia denudata",
    "Magnolia liliflora": "Magnolia liliiflora",
    "Magnolia x soulangiana": "Magnolia x soulangeana",
    "Magnolia x soulngeana": "Magnolia x soulangeana",
    "Magnolia x thompsoniana": "Magnolia x thomsoniana",
    "Malus syvestris": "Malus sylvestris",
    "Melaleuca styphelliodes": "Melaleuca styphelioides",
    "Melia azerdarach": "Melia azedarach",
    "Metasequoia glyplostroboides": "Metasequoia glyptostroboides",
    "Metrosideros excelsus": "Metrosideros excelsa",
    "Nyssa aqauatica": "Nyssa aquatica",
    "Olea europea": "Olea europaea",
    "Ostria carpinifolia": "Ostrya carpinifolia",
    "Ostyria virginiana": "Ostrya virginiana",
    "Patanus racemosa": "Platanus racemosa",
    "Petula pendula": "Betula pendula",
    "Phellodendron amurensis": "Phellodendron amurense",
    "Philadelphus lewissii": "Philadelphus lewisii",
    "Phoenix dactilifera": "Phoenix dactylifera",
    "Picea englemannii": "Picea engelmannii",
    "Picea koyamai": "Picea koyamae",
    "Picea omorica": "Picea omorika",
    "Picea punges": "Picea pungens",
    "Pinus jeffereyi": "Pinus jeffreyi",
    "Pinus sylverstris": "Pinus sylvestris",
    "Pinus wallichina": "Pinus wallichiana",
    "Pistachia chinensis": "Pistacia chinensis",
    "Pittosporum phillyraeoides": "Pittosporum phillyreoides",
    "Populus balamifera": "Populus balsamifera",
    "Populus tremulodies": "Populus tremuloides",
    "Prunus americain": "Prunus americana",
    "Prunus fructicosa": "Prunus fruticosa",
    "Prunus ilicifoia": "Prunus ilicifolia",
    "Prunus maakii": "Prunus maackii",
    "Prunus salicinia": "Prunus salicina",
    "Prunus x blireiana": "Prunus x blireana",
    "Prunus x yodoensis": "Prunus x yedoensis",
    "Pseudostuga menziesii": "Pseudotsuga menziesii",
    "Psidium guajaba": "Psidium guajava",
    "Pterocaria fraxinifolia": "Pterocarya fraxinifolia",
    "Pterocarya stepnotera": "Pterocarya stenoptera",
    "Pterostyrax hispida": "Pterostyrax hispidus",
    "Pyrus usseriensis": "Pyrus ussuriensis",
    "Pyrus ussurensis": "Pyrus ussuriensis",
    "Quercus biicolor": "Quercus bicolor",
    "Quercus gambeii": "Quercus gambelii",
    "Quercus gambellii": "Quercus gambelii",
    "Quercus keloggii": "Quercus kelloggii",
    "Quercus rhysophylla": "Quercus rysophylla",
    "Quercus shumardi": "Quercus shumardii",
    "Quercus wislizenii": "Quercus wislizeni",
    "Quercus x comptonae": "Quercus x comptoniae",
    "Quercus x macdanielli": "Quercus x macdanielii",
    "Rhamnus catharticus": "Rhamnus cathartica",
    "Rhapiolepis indica": "Rhaphiolepis indica",
    "Robina pseudoacacia": "Robinia pseudoacacia",
    "Salix amygdalioides": "Salix amygdaloides",
    "Salix pentendra": "Salix pentandra",
    "Schinus polygamus": "Schinus polygama",
    "Schinus terebinthefolia": "Schinus terebinthifolia",
    "Sequoiadendron gigantum": "Sequoiadendron giganteum",
    "Seudotsuga menziesii": "Pseudotsuga menziesii",
    "Sorbas aucaparia": "Sorbus aucuparia",
    "Sorbus aucaparia": "Sorbus aucuparia",
    "Sorbus auccuparia": "Sorbus aucuparia",
    "Styphnolobium japonica": "Styphnolobium japonicum",
    "Styrax japonicas": "Styrax japonicus",
    "Syagrus romanzoffianum": "Syagrus romanzoffiana",
    "Syringa recticulata": "Syringa reticulata",
    "Syringa reticulate": "Syringa reticulata",
    "Taxodium disticum": "Taxodium distichum",
    "Thuya occidentalis": "Thuja occidentalis",
    "Tilia oliverii": "Tilia oliveri",
    "Tilia x europea": "Tilia x europaea",
    "Trachycarpus fortuneii": "Trachycarpus fortunei",
    "Trachycarpus fortuneis": "Trachycarpus fortunei",
    "Tsuga candensis": "Tsuga canadensis",
    # Betula utilis var. jacquemontii with the genus lost: the epithet "utilis"
    # took the genus slot. No tree carries it any more, but it looks like a
    # binomial, so purge_unreachable_keys would keep its row for ever.
    "Utilis jacquemontii": "Betula jacquemontii",
    "Wisteria sinesis": "Wisteria sinensis",
    "Xylosma congestum": "Xylosma congesta",
    "Zanthoxylum piperetum": "Zanthoxylum piperitum",
    "Zelcova carpinifolia": "Zelkova carpinifolia",
    "Zelkove serrata": "Zelkova serrata",
    # 2026-09-11 species_audit.py run: 80 pairs over 2,351 trees, each key a
    # name POWO has no record of and each value an accepted name one or two
    # edits away with no other candidate.
    "Acer buegerianum": "Acer buergerianum",
    "Acer cappadocium": "Acer cappadocicum",
    "Acer macrophylla": "Acer macrophyllum",
    "Acer macrophylum": "Acer macrophyllum",
    "Acer saccharam": "Acer saccharum",
    "Asminia triloba": "Asimina triloba",
    "Betula papyrifa": "Betula papyrifera",
    "Buxus semppervirens": "Buxus sempervirens",
    "Cartaegus laevigata": "Crataegus laevigata",
    "Celtis occidenatlis": "Celtis occidentalis",
    "Cercidiphyllum japonica": "Cercidiphyllum japonicum",
    "Cercidiphyllum japonicus": "Cercidiphyllum japonicum",
    "Cercidipyllum japonicum": "Cercidiphyllum japonicum",
    "Cercis canandensis": "Cercis canadensis",
    "Chamacyparis lawsoniana": "Chamaecyparis lawsoniana",
    "Chamacyparis obtusa": "Chamaecyparis obtusa",
    "Chamacyparis pisifera": "Chamaecyparis pisifera",
    "Cladastris kentukea": "Cladrastis kentukea",
    "Continus coggygria": "Cotinus coggygria",
    "Cornus kouss": "Cornus kousa",
    "Cornus nutallii": "Cornus nuttallii",
    "Cornus nuttalli": "Cornus nuttallii",
    "Cryptomeria japnica": "Cryptomeria japonica",
    "Cryptomeria japonicus": "Cryptomeria japonica",
    "Davidia involucrate": "Davidia involucrata",
    "Eunoymus europaeus": "Euonymus europaeus",
    "Fagus gradifolia": "Fagus grandifolia",
    "Fraxinus pennsylvatica": "Fraxinus pennsylvanica",
    "Gleditisia triacanthos": "Gleditsia triacanthos",
    "Gleditsia triancanthos": "Gleditsia triacanthos",
    "Gleditsia tricanthos": "Gleditsia triacanthos",
    "Juglans cinera": "Juglans cinerea",
    "Koelreuteria panniculata": "Koelreuteria paniculata",
    "Lagerstroemia inedica": "Lagerstroemia indica",
    "Lagerstroemimia indica": "Lagerstroemia indica",
    "Lagunaria pattersonia": "Lagunaria patersonia",
    "Larix larinica": "Larix laricina",
    "Larix occidenatlis": "Larix occidentalis",
    "Liguidambar styraciflua": "Liquidambar styraciflua",
    "Liquidamber styraciflua": "Liquidambar styraciflua",
    # San Francisco's portal: two Brisbane box records with another entry's
    # tail spliced on ("...ersica", "...ting Site"). Both are planted trees.
    "Lophostemon confertusersica": "Lophostemon confertus",
    "Lophostemon confertusting": "Lophostemon confertus",
    "Magnolia accuminata": "Magnolia acuminata",
    "Metasequoia glyptostroboid": "Metasequoia glyptostroboides",
    "Metasequoia glytostroboides": "Metasequoia glyptostroboides",
    "Nothofuagus antarctica": "Nothofagus antarctica",
    "Notholithocarpus densiflora": "Notholithocarpus densiflorus",
    "Ostrya virginianna": "Ostrya virginiana",
    "Oxydendron arboreum": "Oxydendrum arboreum",
    "Parrotia persicaum": "Parrotia persica",
    "Paulownia tomemtosa": "Paulownia tomentosa",
    "Paulownia tormentosa": "Paulownia tomentosa",
    "Picea sitkensis": "Picea sitchensis",
    "Pinus heldreichiin": "Pinus heldreichii",
    "Pistacia chinesis": "Pistacia chinensis",
    "Prunus campanulate": "Prunus campanulata",
    "Prunus camparulata": "Prunus campanulata",
    "Prunus ceresifera": "Prunus cerasifera",
    "Prunus virginianna": "Prunus virginiana",
    "Pyrus pyrofolla": "Pyrus pyrifolia",
    "Quercis muehlenbergii": "Quercus muehlenbergii",
    "Quercus accutissima": "Quercus acutissima",
    "Quercus glaucar": "Quercus glauca",
    "Quercus myrsinaefolia": "Quercus myrsinifolia",
    "Quercus myrsinfolia": "Quercus myrsinifolia",
    "Quercus phyllyreoides": "Quercus phillyreoides",
    "Salix babilonica": "Salix babylonica",
    "Salixa alba": "Salix alba",
    "Scadiopitys verticillata": "Sciadopitys verticillata",
    "Sequiadendron giganteum": "Sequoiadendron giganteum",
    "Sequoia semppervirens": "Sequoia sempervirens",
    "Stewartia pseudo-camellia": "Stewartia pseudocamellia",
    "Styrax japonica": "Styrax japonicus",
    "Styrax japonicum": "Styrax japonicus",
    "Syringa reticlata": "Syringa reticulata",
    "Thuja occidenatlis": "Thuja occidentalis",
    "Tilia tomemtosa": "Tilia tomentosa",
    "Tilia tormentosa": "Tilia tomentosa",
    "Ulmus american": "Ulmus americana",
    "Vitex angus-castus": "Vitex agnus-castus",
    "Zelcova serrata": "Zelkova serrata",
    "Zolkova serrata": "Zelkova serrata",
    # Stoughton, WI (2026-10-30), whose epithet domain carries these typos.
    # POWO sat behind a Cloudflare challenge that day, so each pair was put to
    # GBIF's backbone instead (`/v1/species/match?strict=true`): the key has
    # no exact match, the value is an exact accepted name.  `Ginkgo bicolor`
    # is the epithet column's slip in a monotypic genus.  Re-checked against
    # WCVP v16 (2026-06-04) on 2026-11-07: every key unknown, every value
    # accepted.
    "Acer platiniodes": "Acer platanoides",
    "Acer rubra": "Acer rubrum",
    "Aesculus hippacastanum": "Aesculus hippocastanum",
    "Aesculus hippacasttanum": "Aesculus hippocastanum",
    "Ginkgo bicolor": "Ginkgo biloba",
    "Malas": "Malus",
    "Malcura pomifera": "Maclura pomifera",
    "Metasequoia glyptostoboide": "Metasequoia glyptostroboides",
    "Platanus acerifolla": "Platanus x hispanica",
    "Prunus cerifera": "Prunus cerasifera",
    "Quercus meuhlengergil": "Quercus muehlenbergii",
    "Quercus robar": "Quercus robur",
    "Quercus robir": "Quercus robur",  # Wikipedia's list of individual trees
    "Syriga reticulata": "Syringa reticulata",
    # Northern Virginia (2026-11-06): Falls Church's inventory and Alexandria's
    # notable trees, read for the Fairfax imagery bundle.  POWO still answered
    # 403, so the same GBIF check as Stoughton's.  `Rhus copallinum` also
    # misses an exact match but is a spelling variant of a real name, not a
    # typo, and is left for Kew; `Halesia caroliniana` is mapped below.
    "Chamaecyparis lawsonia": "Chamaecyparis lawsoniana",
    "Fraxinus veluntina": "Fraxinus velutina",
    "Ginko biloba": "Ginkgo biloba",
    "Magnolia gradiflora": "Magnolia grandiflora",
    "Plantanus occidentalis": "Platanus occidentalis",
    "Quercus x willendowiana": "Quercus x willdenowiana",
    "Vitus vulpina": "Vitis vulpina",
    # The first `species_audit.py` run against WCVP v16 (2026-06-04), on
    # 2026-11-07: the backlog that built up while POWO's API refused the audit.
    # A target Kew records twice (`Juniperus chinensis` L. and a later
    # homonym) counts as accepted when one of its records is.
    "Abies pinsabo": "Abies pinsapo",
    "Acer buergeranium": "Acer buergerianum",
    "Acer cappadonicum": "Acer cappadocicum",
    "Acer cissifolia": "Acer cissifolium",
    "Acer hycarnum": "Acer hyrcanum",
    "Acer japonica": "Acer japonicum",
    "Aesculus x hybrid": "Aesculus x hybrida",
    "Almus inceana": "Alnus incana",
    "Alnus acumnata": "Alnus acuminata",
    "Aloysia citriadora": "Aloysia citrodora",
    "Amelachier": "Amelanchier",
    "Amelachier canadensis": "Amelanchier canadensis",
    "Amelacnhier": "Amelanchier",
    "Angohpora": "Angophora",
    "Buddleia": "Buddleja",
    "Cassia fistulosa": "Cassia fistula",
    "Celtis sinesis": "Celtis sinensis",
    "Chamacyparis": "Chamaecyparis",
    "Chameacyparis": "Chamaecyparis",
    "Chionantbus retusus": "Chionanthus retusus",
    "Cornus contreversa": "Cornus controversa",
    "Cotoneaster multiflora": "Cotoneaster multiflorus",
    "Craetagus crus-galli": "Crataegus crus-galli",
    "Crataegus x lavellei": "Crataegus x lavalleei",
    "Crateagus": "Crataegus",
    "Crytomeria japonica": "Cryptomeria japonica",
    "Cupresses": "Cupressus",
    "Cytharexylum subflavencens": "Citharexylum subflavescens",
    "Davidia involuncrata": "Davidia involucrata",
    "Descaisnea fargesii": "Decaisnea fargesii",
    "Eryobotria japonica": "Eriobotrya japonica",
    "Euonomys": "Euonymus",
    "Fraxinus pensylvanica": "Fraxinus pennsylvanica",
    "Gymnocladus diocus": "Gymnocladus dioicus",
    "Hamamalis": "Hamamelis",
    "Hhippophae rhamnoides": "Hippophae rhamnoides",
    "Lagerstroemia subcosata": "Lagerstroemia subcostata",
    "Liquidamber": "Liquidambar",
    "Melaleuca leucadendron": "Melaleuca leucadendra",
    "Paraserianthes lophanta": "Paraserianthes lophantha",
    "Phoenix loureiri": "Phoenix loureiroi",
    "Physocarbus opulifolius": "Physocarpus opulifolius",
    "Pistacie chinensis": "Pistacia chinensis",
    "Prunus ceracifera": "Prunus cerasifera",
    "Prunus mackii": "Prunus maackii",
    "Prunus serralata": "Prunus serrulata",
    "Pseudostuga": "Pseudotsuga",
    "Pseudotsuga menziezii": "Pseudotsuga menziesii",
    "Quercus x kewrnsis": "Quercus x kewensis",
    "Ruglans regia": "Juglans regia",
    "Sambuscus": "Sambucus",
    "Sambuscus nigra": "Sambucus nigra",
    "Symphoricapos albus": "Symphoricarpos albus",
    "Tilia plathyphyllos": "Tilia platyphyllos",
    "Trochodendron araliodes": "Trochodendron aralioides",
    "Uniperus chinensis": "Juniperus chinensis",
    "Xylosma spiculiferum": "Xylosma spiculifera",
    "Zanthozylum piperitum": "Zanthoxylum piperitum",
    # By hand: the 40 `Halesia caroliniana` (Falls Church 35, Boston 5) are the
    # Carolina silverbell.  Kew has no such name, and lists `H. carolina` as accepted
    # with `H. tetraptera` under it; three edits is past what the audit folds.
    "Halesia caroliniana": "Halesia carolina",
    # Audited with tools/species_audit.py --parquet when Atlanta (Trees Atlanta)
    # and Naples were wired (2026-11).
    "Asimina biloba": "Asimina triloba",
    "Chimonanthus virginicus": "Chionanthus virginicus",
    "Euonymus americana": "Euonymus americanus",
    "Ginkgo triloba": "Ginkgo biloba",
    "Liriodendron tulipfera": "Liriodendron tulipifera",
    "Magnolia virginiaina": "Magnolia virginiana",
    "Oxydendrum arborea": "Oxydendrum arboreum",
    "Quercus illicifolia": "Quercus ilicifolia",
    "Ulmus americanus": "Ulmus americana",
    "Vaccinium arborea": "Vaccinium arboreum",
    "Cananaga odorata": "Cananga odorata",
    "Aleurites moluccana": "Aleurites moluccanus",
    "Psidium cattleianum": "Psidium cattleyanum",
    # By hand, beyond the audit's two-edit reach: Naples and New Orleans.  Each
    # key is absent from Kew's WCVP and each value accepted there.
    "Querus virginaina": "Quercus virginiana",
    "Sereona repens": "Serenoa repens",
    "Calophyllum brasiliensis": "Calophyllum brasiliense",
    "Terminalia muellerii": "Terminalia muelleri",
    "Latania verscheffeltii": "Latania verschaffeltii",
    # Columbus, Vienna, Eugene, Zürich, Nottingham, Basel (Nov 2026): keys
    # absent from WCVP, values accepted there (tools/species_audit.py --parquet).
    "Zelkova serrulata": "Zelkova serrata",
    "Tamarix tetranda": "Tamarix tetrandra",
    "Ziziphus jujube": "Ziziphus jujuba",
    "Cladrastris kentukea": "Cladrastis kentukea",
    "Hammamellis": "Hamamelis",
    "Nothofagus antartica": "Nothofagus antarctica",
    "Umbellulaira californica": "Umbellularia californica",
    "Rhamnus pershiana": "Frangula purshiana",
    "Salix babyloncia": "Salix babylonica",
    "Tilia platyphylos": "Tilia platyphyllos",
    "Cotinus coggyria": "Cotinus coggygria",
    "Tilia tormantosa": "Tilia tomentosa",
    "Robinia pseudoacasia": "Robinia pseudoacacia",
    "Pseudotsuga menziessi": "Pseudotsuga menziesii",
    "Styphnoiobium japonica": "Styphnolobium japonicum",
    "Ilex x altaclarensis": "Ilex x altaclerensis",
    "Cotoneaster x wateri": "Cotoneaster x watereri",
    "Chionantus retusus": "Chionanthus retusus",
    "Clerodendrum trichotomun": "Clerodendrum trichotomum",
    "Cupressus sempervierens": "Cupressus sempervirens",
    "Eucommina ulmoides": "Eucommia ulmoides",
    "Quercus macrantheram": "Quercus macranthera",
    # Seattle, Portland, Philadelphia, Pittsburgh, San Jose, Sacramento (Nov
    # 2026): keys absent from WCVP, values accepted there
    # (tools/species_audit.py --parquet, plus a few paired by hand).
    "Syringia reticulata": "Syringa reticulata",
    "Acer pensyvanicum": "Acer pensylvanicum",
    "Kalopanax semtemlobus": "Kalopanax septemlobus",
    "Acer henryii": "Acer henryi",
    "Magnolia soulangiana": "Magnolia x soulangeana",
    "Cedrella sinensis": "Toona sinensis",
    "Aesculus california": "Aesculus californica",
    "Ligustrum japonica": "Ligustrum japonicum",
    "Podocarpus macrophylla": "Podocarpus macrophyllus",
    "Quercus castaneafolia": "Quercus castaneifolia",
    "Quercus muehlenbergi": "Quercus muehlenbergii",
    "Trachycarpus fortune": "Trachycarpus fortunei",
    "Metasequoia glyptostroboi": "Metasequoia glyptostroboides",
    "Acer x fremanii": "Acer x freemanii",
    "Robinia x ambiqua": "Robinia x ambigua",
    "Syzgium australe": "Syzygium australe",
    "Brachea edulis": "Brahea edulis",
    "Eleagnus pungens": "Elaeagnus pungens",
    "Prunus martimia": "Prunus maritima",
    "Rhus copallina": "Rhus copallinum",
    "Trachylospermum jasminoides": "Trachelospermum jasminoides",
    "Ulmus parviflora": "Ulmus parvifolia",
    "Rhodendron": "Rhododendron",
    "Carpinus japonicus": "Carpinus japonica",
    "Parrotia persia": "Parrotia persica",
    "Quercus paulstris": "Quercus palustris",
    "Quercus hypoluecoides": "Quercus hypoleucoides",
    "Prunus x yedeoensis": "Prunus x yedoensis",
    "Sciadopitys virticillata": "Sciadopitys verticillata",
    "Koelrueteria paniculata": "Koelreuteria paniculata",
    "Quecus bicolor": "Quercus bicolor",
    "Cornus x rutgerensis": "Cornus x rutgersensis",
    "Philadelpus": "Philadelphus",
    "Abies nordmannia": "Abies nordmanniana",
    "Eunonymus fortunei": "Euonymus fortunei",
    "Thujopsia dolabrata": "Thujopsis dolabrata",
    "Luma apiculate": "Luma apiculata",
    "Osmanthus delavay": "Osmanthus delavayi",
    "Prunus cerrasifera": "Prunus cerasifera",
    "Ceris canadensis": "Cercis canadensis",
    "Sequoia sempervire": "Sequoia sempervirens",
    "Camelia": "Camellia",
    "Daphniphyllum himalaense": "Daphniphyllum himalense",
    "Lyonothamnus floribunda": "Lyonothamnus floribundus",
    "Prunus x domestica": "Prunus domestica",
    "Malus floribunda": "Malus x floribunda",
    "Fraxinus execelsior": "Fraxinus excelsior",  # Salem
    "Prunus x blieriana": "Prunus x blireana",  # Salem
    "Acer monspressulanum": "Acer monspessulanum",  # Unley/Burnside
    "Eucalyptus dolichoryncha": "Eucalyptus dolichorhyncha",  # Unley/Burnside
    "Eucalyptus foresttiana": "Eucalyptus forrestiana",  # Unley/Burnside
    "Brahea edulus": "Brahea edulis",  # Unley/Burnside
    "Hibiscus tilliaceus": "Hibiscus tiliaceus",  # Unley/Burnside
    "Syzygium leuhmannii": "Syzygium luehmannii",  # Unley/Burnside
    "Prunus xblireana": "Prunus x blireana",  # Unley/Burnside
    "Photinia xfraseri": "Photinia x fraseri",  # Unley/Burnside
    "Populus xcanadensis": "Populus x canadensis",  # Unley/Burnside
    "Magnolia xsoulangeana": "Magnolia x soulangeana",  # Unley/Burnside
    "Arbutus xandrachnoides": "Arbutus x andrachnoides",  # Unley/Burnside
    "Gleditisia triocanthos": "Gleditsia triacanthos",  # York Region
    "Gleditsia triocanthos": "Gleditsia triacanthos",  # York Region
    "Populus gradidentata": "Populus grandidentata",  # York Region
    "Poulus tremuloides": "Populus tremuloides",  # York Region
    "Crataegus crusgali": "Crataegus crus-galli",  # York Region
    "Strelitzia nicolae": "Strelitzia nicolai",  # Albury
    "Aesculus hippocatanum": "Aesculus hippocastanum",  # St. Albert
    "Allocasuarina leuhmannii": "Allocasuarina luehmannii",  # Brimbank
    "Angohpora costata": "Angophora costata",  # Brimbank
    "Angohpora hispida": "Angophora hispida",  # Brimbank
    "Arcontophoenix": "Archontophoenix",  # Brimbank
    "Callitris preisii": "Callitris preissii",  # Brimbank
    "Chamaecyparis psifera": "Chamaecyparis pisifera",  # Brimbank
    "Eucalyptus scoparium": "Eucalyptus scoparia",  # Brimbank
    "Euonymous japonicus": "Euonymus japonicus",  # Brimbank
    "Garrya eliptica": "Garrya elliptica",  # Brimbank
    "Mella azedarach": "Melia azedarach",  # Brimbank
    "Ravanea rivularis": "Ravenea rivularis",  # Brimbank
    "Syzygium paniculata": "Syzygium paniculatum",  # Brimbank
    "Lycium fercissimum": "Lycium ferocissimum",  # Brimbank
    "Acacia cultiformis": "Acacia cultriformis",  # Manningham
    "Acacia decurens": "Acacia decurrens",  # Manningham
    "Acer xfreemanii": "Acer x freemanii",  # Manningham
    "Allocasuarina verticulata": "Allocasuarina verticillata",  # Manningham
    "Alnus jorulensis": "Alnus jorullensis",  # Manningham
    "Araucaria heterophyla": "Araucaria heterophylla",  # Manningham
    "Corymbia gummiferum": "Corymbia gummifera",  # Manningham
    "Eucalyptus cinera": "Eucalyptus cinerea",  # Manningham
    "Eucalyptus cladocalix": "Eucalyptus cladocalyx",  # Manningham
    "Eucalyptus conferuminata": "Eucalyptus conferruminata",  # Manningham
    "Eucalyptus gonyocalyx": "Eucalyptus goniocalyx",  # Manningham
    "Eucalyptus nicholli": "Eucalyptus nicholii",  # Manningham
    "Eucalyptus salibrus": "Eucalyptus salubris",  # Manningham
    "Eucalyptus salmanophloia": "Eucalyptus salmonophloia",  # Manningham
    "Ficus rubignosa": "Ficus rubiginosa",  # Manningham
    "Gleditsia triacanthus": "Gleditsia triacanthos",  # Manningham
    "Grevillia": "Grevillea",  # Manningham
    "Grevillia hookeriana": "Grevillea hookeriana",  # Manningham
    "Hymanosporum flavum": "Hymenosporum flavum",  # Manningham
    "Koelruteria paniculata": "Koelreuteria paniculata",  # Manningham
    "Liriodendrum tulipifera": "Liriodendron tulipifera",  # Manningham
    "Malus ionensis": "Malus ioensis",  # Manningham
    "Melaleuca hypercifolia": "Melaleuca hypericifolia",  # Manningham
    "Melaleuca quinquinervia": "Melaleuca quinquenervia",  # Manningham
    "Melaleuca stypheloides": "Melaleuca styphelioides",  # Manningham
    "Qurecus coccinea": "Quercus coccinea",  # Manningham
    "Symcareia glomulifera": "Syncarpia glomulifera",  # Manningham
    "Syringia vulgaris": "Syringa vulgaris",  # Manningham
    "Syzigium": "Syzygium",  # Manningham
    "Acer x freemanni": "Acer x freemanii",  # Whitby
    "Acer freemanni": "Acer x freemanii",  # Whitby
    "Assimina triloba": "Asimina triloba",  # Whitby
    "Gleditsa triacanthos": "Gleditsia triacanthos",  # Whitby
    "Tilia american": "Tilia americana",  # Whitby
    "Plantus occidentalis": "Platanus occidentalis",  # Whitby
    # Dutch registers, December 2026 (tools/species_audit.py).
    "Acer griceum": "Acer griseum",
    "Acer pseodoplatanus": "Acer pseudoplatanus",
    "Albizia jullibrissin": "Albizia julibrissin",
    "Betula aleghaniensis": "Betula alleghaniensis",
    "Euonymus europaea": "Euonymus europaeus",
    "Hamamelis virginia": "Hamamelis virginiana",
    "Heptcotium miconioides": "Heptacodium miconioides",
    "Liquidambar stryraciflua": "Liquidambar styraciflua",
    "Liriodendron tulipiferum": "Liriodendron tulipifera",
    "Magnolia tripetale": "Magnolia tripetala",
    "Malus sylvetris": "Malus sylvestris",
    "Prunus cericifera": "Prunus cerasifera",
    "Pseudotsuga mensziesii": "Pseudotsuga menziesii",
    "Rhus typhyna": "Rhus typhina",
    "Sequoiadendron gigantemum": "Sequoiadendron giganteum",
    "Sorbus decorus": "Sorbus decora",
    # Thirty-two more Dutch registers, December 2026.
    "Abies nordmaniana": "Abies nordmanniana",
    "Acer campester": "Acer campestre",
    "Acer pseudoplanus": "Acer pseudoplatanus",
    "Acer pseudoplatatnus": "Acer pseudoplatanus",
    "Acer trunctutatum": "Acer truncatum",
    "Acer x zoeschens": "Acer x zoeschense",
    "Aesculus plava": "Aesculus flava",
    "Albus glutinosa": "Alnus glutinosa",
    "Amalanchier laevis": "Amelanchier laevis",
    "Auracaria hetrophylla": "Araucaria heterophylla",
    "Betula albochinensis": "Betula albosinensis",
    "Betula albonisensis": "Betula albosinensis",
    "Betula albonisinens": "Betula albosinensis",
    "Betula emanii": "Betula ermanii",
    "Betula ermani": "Betula ermanii",
    "Betula pandula": "Betula pendula",
    "Betula papyrifolia": "Betula papyrifera",
    "Buddleya davidii": "Buddleja davidii",
    "Camelli japonica": "Camellia japonica",
    "Capinus": "Carpinus",
    "Carpinus betuls": "Carpinus betulus",
    "Carya illinoinenses": "Carya illinoinensis",
    "Carya illionensis": "Carya illinoinensis",
    "Carya lacinosa": "Carya laciniosa",
    "Celtris australis": "Celtis australis",
    "Cersis canadensis": "Cercis canadensis",
    "Chaemacyparis nootkatensis": "Cupressus nootkatensis",
    "Chamaecyparus": "Chamaecyparis",
    "Clandrastis kentukea": "Cladrastis kentukea",
    "Clerodendron trichotenum": "Clerodendrum trichotomum",
    "Coryllus colurna": "Corylus colurna",
    "Corylus colurnoides": "Corylus x colurnoides",
    "Corylus colurnua": "Corylus colurna",
    "Crataegus lavalleii": "Crataegus x lavalleei",
    "Crataegus monogynar": "Crataegus monogyna",
    "Crataegus x lavalleii": "Crataegus x lavalleei",
    "Crateagus prunifolia": "Crataegus persimilis",
    "Cuppresus sempervirens": "Cupressus sempervirens",
    "Cytalpa": "Catalpa",
    "Davidia involuctrata": "Davidia involucrata",
    "Eleagnus": "Elaeagnus",
    "Euonimus europaeus": "Euonymus europaeus",
    "Euonymus europeus": "Euonymus europaeus",
    "Fagus sylvanica": "Fagus sylvatica",
    "Ficus carcia": "Ficus carica",
    "Fraxinus angustifoila": "Fraxinus angustifolia",
    "Gleditia triacanthos": "Gleditsia triacanthos",
    "Hamamilis": "Hamamelis",
    "Hedlundia thuringiaca": "Sorbus x thuringiaca",
    "Heptacodium micnoioides": "Heptacodium miconioides",
    "Heptacodium miconiodes": "Heptacodium miconioides",
    "Heptocodium miconioides": "Heptacodium miconioides",
    "Hybiscus syriacus": "Hibiscus syriacus",
    "Ilex aquifolia": "Ilex aquifolium",
    "Ilex x koehniana": "Ilex x koehneana",
    "Juniperes": "Juniperus",
    "Laburnum anagyriodes": "Laburnum anagyroides",
    "Laburnum watererii": "Laburnum x watereri",
    "Liqudamber styraciflua": "Liquidambar styraciflua",
    "Liquidambar styraciflia": "Liquidambar styraciflua",
    "Liridendron tulipiferum": "Liriodendron tulipifera",
    "Liriodendon tulipifera": "Liriodendron tulipifera",
    "Magnolia grandiforum": "Magnolia grandiflora",
    "Magnolia loubneri": "Magnolia x loebneri",
    "Magnolia macrohylla": "Magnolia macrophylla",
    "Mallus": "Malus",
    "Malus purpurea": "Malus x purpurea",
    "Malus soulardii": "Malus x soulardii",
    "Malus triolobata": "Malus trilobata",
    "Malus x atrosanguineum": "Malus x atrosanguinea",
    "Malys": "Malus",
    "Mespilis germanica": "Mespilus germanica",
    "Metasequoia glyptostroboades": "Metasequoia glyptostroboides",
    "Metasequoia glyptostroboedes": "Metasequoia glyptostroboides",
    "Metasequoia glyptostroboide": "Metasequoia glyptostroboides",
    "Metasequoia glyptostroboodes": "Metasequoia glyptostroboides",
    "Nothofagus antarctia": "Nothofagus antarctica",
    "Nyssa sylcatica": "Nyssa sylvatica",
    "Parottia persica": "Parrotia persica",
    "Pauwlonia tomentosa": "Paulownia tomentosa",
    "Pirus": "Pyrus",
    "Platanus orientaluis": "Platanus orientalis",
    "Polulus tremula": "Populus tremula",
    "Populus canascens": "Populus x canescens",
    "Populus euroamericana": "Populus x canadensis",
    "Populus generosa": "Populus x generosa",
    "Populus interamericana": "Populus x generosa",
    "Populus jackii": "Populus x jackii",
    "Populus tremela": "Populus tremula",
    "Populus trichcarpa": "Populus trichocarpa",
    "Popupus simonii": "Populus simonii",
    "Prunus cerisifera": "Prunus cerasifera",
    "Prunus effusa": "Prunus x gondouinii",
    "Prunus eminensis": "Prunus x eminens",
    "Prunus gondouini": "Prunus x gondouinii",
    "Prunus serulata": "Prunus serrulata",
    "Prunus spinoza": "Prunus spinosa",
    "Prunus subhirtelle": "Prunus x subhirtella",
    "Prunus subhirtilla": "Prunus x subhirtella",
    "Prunus x gondounii": "Prunus x gondouinii",
    "Prunus x smittii": "Prunus x schmittii",
    "Pryrus": "Pyrus",
    "Pseudolariks amabilis": "Pseudolarix amabilis",
    "Ptelea trifolifiata": "Ptelea trifoliata",
    "Pterocarya fraxinafolia": "Pterocarya fraxinifolia",
    "Pyrus calleryna": "Pyrus calleryana",
    "Pyrus caucacica": "Pyrus communis",
    "Pyrus salicifolius": "Pyrus salicifolia",
    "Quercus hickelii": "Quercus x hickelii",
    "Quercus patraea": "Quercus petraea",
    "Quercus rubur": "Quercus robur",
    "Querucs x warei": "Quercus x warei",
    "Robinia margarette": "Robinia x margaretta",
    "Salix actifolia": "Salix acutifolia",
    "Salix capraea": "Salix caprea",
    "Salix pendulina": "Salix x pendulina",
    "Sambuchus nigra": "Sambucus nigra",
    "Seringa vulgaris": "Syringa vulgaris",
    "Tetradium danielii": "Tetradium daniellii",
    "Tetradium danielle": "Tetradium daniellii",
    "Thuja occidendalis": "Thuja occidentalis",
    "Tilia america": "Tilia americana",
    "Tilia plataphyllos": "Tilia platyphyllos",
    "Tilia varsaviensis": "Tilia x varsaviensis",
    "Toona sinenis": "Toona sinensis",
    "Ulmua": "Ulmus",
    "Ziziphus ziziphus": "Ziziphus jujuba",
    "Metasequoia glyptostoboides": "Metasequoia glyptostroboides",  # Westerville
    "Sassafrass albidum": "Sassafras albidum",  # Westerville
    "Quercus velutinia": "Quercus velutina",  # Upper Arlington
    "Thuja occidentalus": "Thuja occidentalis",  # Upper Arlington
    "Gletitsia triacanthos": "Gleditsia triacanthos",  # Upper Arlington
    "Juniperus chinesis": "Juniperus chinensis",  # Upper Arlington
    "Malus pumilia": "Malus pumila",  # Upper Arlington
    "Taxodium ascenderis": "Taxodium ascendens",  # Upper Arlington
    "Pyrus x bretscherderii": "Pyrus x bretschneideri",  # Upper Arlington
    "Euonymous europaeus": "Euonymus europaeus",  # Upper Arlington
    "Acer platanoide": "Acer platanoides",  # Rostock
    "Araucaria auraucana": "Araucaria araucana",  # Rostock
    "Liqidambar styraciflua": "Liquidambar styraciflua",  # Rostock
    "Malus domenstica": "Malus domestica",  # Rostock
    "Crataegus laevigiata": "Crataegus laevigata",  # Würzburg
    "Laburnum x watererii": "Laburnum x watereri",  # Würzburg
    "Cotinus cogygria": "Cotinus coggygria",  # Krefeld
    "Davidia involukrata": "Davidia involucrata",  # Krefeld
    "Gymnocladus dioecus": "Gymnocladus dioicus",  # Moers
    "Quercus macranthea": "Quercus macranthera",  # Moers
    "Sequoiadenron giganteum": "Sequoiadendron giganteum",  # Moers
}


def synonyms_of(accepted: str) -> list[str]:
    """Every name SPECIES_SYNONYMS folds into *accepted*, sorted.

    Deliberately not the misspellings: this fills the `synonyms` column, and
    a typo is not a synonym.  `misspellings_of` is the parallel lookup for the
    alias rows, which do need both.
    """
    return sorted(k for k, v in SPECIES_SYNONYMS.items() if v == accepted)


def misspellings_of(accepted: str) -> list[str]:
    """Every name SPECIES_MISSPELLINGS folds into *accepted*, sorted."""
    return sorted(k for k, v in SPECIES_MISSPELLINGS.items() if v == accepted)


def form_sentinel_for(value: str | None) -> str | None:
    """Return the growth-form sentinel *value* names, or ``None``.

    Called only for values `sanitize_species` has already rejected as taxa, to
    decide whether they merge into ``UNKNOWN_SPECIES`` or keep their form.

    Examples:
        "Palm"    -> "Palm"
        "arbusto" -> "Shrub"
        "Vacant"  -> None   (says nothing about a plant)
    """
    if value is None:
        return None
    return _FORM_SENTINEL_ALIASES.get(value.strip().lower())


def _is_epithet_token(token: str) -> bool:
    """True for a token shaped like a specific epithet.

    Letters, optionally joined by ONE internal hyphen.  The botanical code
    permits a hyphen in an epithet compounded from two words that could stand
    apart, and several of those are common street trees: `Crataegus crus-galli`
    (cockspur hawthorn), `Vaccinium vitis-idaea`, `Coix lacryma-jobi`.  A bare
    `str.isalpha()` rejected all of them, so each collapsed onto its genus and
    silently merged with every other species in it.

    One hyphen, not any number, and letters on both sides: that admits the real
    names and still refuses nursery cultivar codes, which is what the caller
    needs to keep out ("JFS-Caddo2" fails on the digit, "Emer-II-x" on the
    second hyphen).
    """
    if not token:
        return False
    parts = token.split("-")
    return len(parts) <= 2 and all(p.isalpha() for p in parts)


def sanitize_species(value: str | None) -> str | None:
    """Reduce a raw species string to an accepted Latin binomial, or ``None``.

    `_sanitize_taxon` decides whether the value names a taxon and truncates it
    to species rank; this then folds the result onto one accepted name through
    SPECIES_SYNONYMS and SPECIES_MISSPELLINGS, so `Platanus x acerifolia` and
    `Platanus x hispanica` publish as one key, and so do `Acer platenoides`
    and `Acer platanoides`.  The cultivar a value carried is not part of the
    result -- `extract_cultivar` keeps it on the tree row instead.

    The two maps are separate because they make different claims -- POWO lists
    a synonym under its accepted name and has never heard of a typo -- but
    they resolve identically here, and neither may contain a key the other
    does.

    Examples:
        "Platanus x acerifolia 'Bloodgood'" -> "Platanus x hispanica"
        "Sophora japonica"                  -> "Styphnolobium japonicum"
        "Prunus yedoensis"                  -> "Prunus x yedoensis"
        "Acer platenoides"                  -> "Acer platanoides"
        "Acer platanoides"                  -> "Acer platanoides"
        "Pin oak"                           -> None
    """
    taxon = _sanitize_taxon(value)
    if taxon is None:
        return None
    if taxon in SPECIES_SYNONYMS:
        return SPECIES_SYNONYMS[taxon]
    return SPECIES_MISSPELLINGS.get(taxon, taxon)


def _sanitize_taxon(value: str | None) -> str | None:
    """Reduce a raw species string to a Latin binomial, or ``None``.

    The shape rules only; `sanitize_species` applies the synonym map on top.

    ``normalize_species`` fixes *casing*; this decides whether the value is a
    scientific name at all.  Sources disagree wildly on what they put in a
    species field -- OSM contributors free-type ("Serviceberry or dogwood?",
    "Pin oak", "Malus 'spring snow' high brnch"), and municipal inventories
    use placeholders for empty sites ("Vacant", "Onbekend").  Everything that
    is not a binomial is dropped to ``None`` rather than kept, because the
    `species` key is the join key into the enrichment table: junk there is
    both a permanent LLM cost and a wrong label on the map.

    Returns the genus, optionally followed by a hybrid mark and an epithet.
    Cultivars, rank qualifiers and trailing notes are truncated away.

    Examples:
        "Acer platanoides"              -> "Acer platanoides"
        "Citrus × limon"                -> "Citrus × limon"   (mark preserved)
        "Platanus x hispanica"          -> "Platanus x hispanica"
        "X amelasorbus jackii"          -> "X amelasorbus jackii"
        "Fagus spp"                     -> "Fagus"
        "Malus 'spring snow' high brnch"-> "Malus"
        "Acer unidentified"             -> "Acer"
        "Parkinsonia x"                 -> "Parkinsonia"  (dangling mark)
        "Callistemon king"              -> "Callistemon"  (cultivar name)
        "Pin oak"                       -> None  (common name)
        "Oak"                           -> None  (common name, no genus)
        "Japonica"                      -> None  (epithet, genus lost)
        "X ambigua"                     -> None  (hybrid epithet, genus lost)
        "Kastanie"                      -> None  (de: chestnut)
        "Platanaceae"                   -> None  (a family, not a species)
        "Serviceberry or dogwood?"      -> None
        "Amel. laevis 'spring flurry'"  -> None  (abbreviated genus)
        "Vacant"                        -> None
        "Palm"                          -> None  (a form, not a taxon; see
                                                  form_sentinel_for)
    """
    s = normalize_species(value)
    if s is None:
        return None
    s = _strip_diacritics(s)
    s = _PARENTHETICAL.sub("", s).strip()
    if not s:
        return None

    if s.lower() in _SPECIES_PLACEHOLDERS:
        return None
    # "Palm" / "Shrub" / "Cactus" are genus-shaped and would otherwise survive
    # as invented genera; enforce_tree_schema maps them to a form sentinel.
    # Checked before _NON_TAXON_REWRITES so a value that names a growth form
    # keeps it rather than merging into UNKNOWN_SPECIES.
    if s.lower() in _FORM_SENTINEL_ALIASES:
        return None
    if s.lower() in _NON_TAXON_REWRITES:
        return _NON_TAXON_REWRITES[s.lower()]
    # Free-typed uncertainty spanning the whole value ("Serviceberry or
    # dogwood?").  Checked before the cultivar truncation below, because the
    # alternatives are named on either side of it.
    if " or " in s.lower():
        return None

    # Truncate at a cultivar quote, dropping the cultivar and any trailing note.
    cut = [s.find(q) for q in _QUOTE_CHARS if s.find(q) != -1]
    if cut:
        s = s[: min(cut)].strip()
        if not s:
            return None
        # The lookups above ran against the value *with* its cultivar still
        # attached, so a bare epithet carrying one slipped past them -- New
        # Westminster publishes `biloba 'Autumn Gold'`, which is a Ginkgo that
        # lost its genus, and reading it as the genus `Biloba` invents one.
        # Ask again now the cultivar is off.
        if s.lower() in _SPECIES_PLACEHOLDERS or s.lower() in _FORM_SENTINEL_ALIASES:
            return None
        if s.lower() in _NON_TAXON_REWRITES:
            return _NON_TAXON_REWRITES[s.lower()]

    # Free-typed uncertainty and any numeric content are never taxa -- but ask
    # only of what is left after the cultivar came off.  A nursery cultivar code
    # routinely carries a digit ("Acer saccharum 'JFS-Caddo2'"), and rejecting
    # the whole value for it threw away a perfectly good binomial that was
    # sitting right there: whether a real name survived came down to whether
    # its cultivar happened to be spelled with a number.
    if "?" in s or "/" in s or any(ch.isdigit() for ch in s):
        return None

    tokens = s.split()
    if not tokens:
        return None

    prefix = ""
    # A leading hybrid mark denotes a nothogenus ("X amelasorbus jackii"), and
    # a nothogenus name is still genus + epithet.  With one token after the
    # mark the genus is the thing that went missing -- "X ambigua" is some
    # city's `Genus × ambigua` with the genus dropped upstream, and reading it
    # as a nothogenus would invent one.  Two real nothogenus names are lost
    # this way ("× Chitalpa", "× Cupressocyparis"), but both also appear in the
    # data spelled without the mark, where they resolve normally.
    if tokens[0].lower() in _HYBRID_MARKS:
        # Leading, so it is the first word and takes normalize_species' capital.
        prefix = CANONICAL_HYBRID_MARK.upper()
        tokens = tokens[1:]
        if len(tokens) < 2:
            return None

    genus = tokens[0]
    # An abbreviated or one/two-letter genus cannot be resolved to a real name.
    if genus.endswith(".") or len(genus) < 3 or not genus.isalpha():
        return None
    if genus.lower() in _SPECIES_PLACEHOLDERS:
        return None
    # The whole-value lookups above miss a non-taxon that arrives with a rank
    # qualifier or a trailing note -- "Juniper spp.", "Private Tree",
    # "Koto no ito", "Remove Dead Top plicata".  What the value names is
    # decided by its first word, so ask again with just the genus.  No real
    # genus is a key in that map, by construction: an entry belongs there only
    # when it names no genus at all, or names one in another language.
    if genus.lower() in _NON_TAXON_REWRITES:
        return _NON_TAXON_REWRITES[genus.lower()]
    # "-aceae" is a family, a rank the species key does not carry.  Keeping it
    # would hand the enrichment LLM a family to describe as if it were a tree.
    if genus.lower().endswith("aceae"):
        return None

    # A placeholder standing where the epithet should be truncates to the
    # genus -- the rule the single-token loop below already applies, asked of
    # the whole remainder so that a *phrase* is caught too.  New Westminster
    # publishes "Magnolia to be determined", which token-by-token reads "to"
    # as the epithet and publishes the taxon `Magnolia to`.
    remainder = " ".join(tokens[1:]).rstrip(".").lower()
    if remainder and remainder in _SPECIES_PLACEHOLDERS:
        tokens = tokens[:1]

    hybrid = ""
    epithet = ""
    for tok in tokens[1:]:
        low = tok.rstrip(".").lower()
        if tok.lower() in _HYBRID_MARKS and not epithet:
            hybrid = CANONICAL_HYBRID_MARK
            continue
        if low in _RANK_QUALIFIERS or low in _SPECIES_PLACEHOLDERS or tok.endswith("."):
            break
        if not _is_epithet_token(tok):
            break
        epithet = tok
        break

    # "Pin oak" / "Red maple": a Latin epithet is never an English tree noun.
    if epithet and not hybrid and epithet.lower() in _COMMON_NAME_NOUNS:
        return None

    # "Parkinsonia x" is a genus with a dangling mark, not a hybrid.
    if not epithet:
        hybrid = ""

    parts = [p for p in (prefix, genus, hybrid, epithet) if p]
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Data source labels
# ---------------------------------------------------------------------------

# Every tree row carries the dataset it came from.  These values are the
# picklist: they must stay byte-identical to the per-city `{code}_source` enums
# declared in each city's tree model, and each one is the sole source label of
# exactly one raw datasource.  That one-to-one mapping is not cosmetic — a
# city's raw sources declare `complete where city = 'X' and {code}_source = 'Y'`,
# and it is the disjoint source partition that lets Trilogy UNION a city's
# municipal and community rows into one Parquet.  A city whose only source
# claimed `complete where city = 'X'` would leave no room for community rows,
# which is exactly how the first cut of this feature silently dropped every one.
#
# The enums are per-city rather than one global enum because Trilogy proves a
# Parquet complete by checking its sources cover every value of the partitioning
# enum; a 30-value global enum is never covered by one city's two sources.
#
# Keyed by city code so `community_source_for` can derive the community label
# and so tests can assert the two lists agree.
# Generated from the city manifests (raw/{code}/city.toml) by tools/sync_cities.py.
MUNICIPAL_DATA_SOURCES: dict[str, tuple[str, ...]] = city_registry.MUNICIPAL_DATA_SOURCES


def community_source_for(city_code: str) -> str:
    """The `data_source` label for approved community trees in *city_code*."""
    return f"COMMUNITY_{city_code}"


COMMUNITY_DATA_SOURCES: dict[str, str] = {
    code: community_source_for(code) for code in MUNICIPAL_DATA_SOURCES
}

# Cities with a supplemental OpenStreetMap source, keyed to its label.  All
# seventeen are wired; the map stays keyed rather than derived from the city
# list because a city is briefly in one and not the other while it is being
# added.  A city belongs here once it has an `osm-{code}` [[cloud.job]]
# publishing its staging parquet and its tree model declares the `OSM_{code}`
# enum value and the staging datasource — `test_osm_city_is_fully_wired` and
# `test_every_osm_city_has_an_extract_job` check each half, because a
# half-wired city emits zero OSM rows rather than an error.  OSM rows overlap
# the municipal inventory by construction, so each wired city groups the
# overlapping rows under one cluster id and publishes only the survivor — see
# tree_dedup.preql, which every city imports.
# Generated from the city manifests (raw/{code}/city.toml) by tools/sync_cities.py.
OSM_DATA_SOURCES: dict[str, str] = city_registry.OSM_DATA_SOURCES


def satellite_source_for(city_code: str) -> str:
    """The `data_source` label for reviewed aerial-imagery detections in *city_code*."""
    return f"SATELLITE_{city_code}"


# Cities with a reviewed aerial-imagery partition: model detections on NAIP
# tiles that a person accepted in the reviewer's satellite page
# (reviewer/satellite.ts) and that the reviewer published to
# `satellite/published_trees.ndjson` in the public bucket, which
# `satellite_tree_info.py` reads the way `community_tree_info.py` reads the
# community export.  Opt-in per city (`satellite = true` in its manifest;
# generated into shared/city_registry.py): a city belongs here once imagery
# has been run over it and its tree model declares the `SATELLITE_{code}` enum value, the partition, and the
# freshness column -- `test_satellite_city_is_fully_wired` checks each half,
# because a half-wired city publishes zero satellite rows rather than an
# error.  The rows overlap every other partition by construction (the model
# sees the trees the inventory already has), so the shared cluster merge
# classes them as a fourth source below municipal and community and above
# OSM; see tree_dedup.preql.
SATELLITE_DATA_SOURCES: dict[str, str] = city_registry.SATELLITE_DATA_SOURCES

def predicted_source_for(city_code: str) -> str:
    """The `data_source` label for unreviewed bulk imagery predictions in *city_code*."""
    return f"PREDICTED_{city_code}"


# Cities that publish bulk predictions: model detections published WITHOUT a
# person looking at each one, staged by world tile by the imagery side
# (`z11_{x}_{y}_predicted_staging.parquet`) and given to the city whose
# territory holds them by the tile (tile_trees.py, docs/WORLD_TILES.md).
# The weakest class there is: a prediction is dropped where any tree a city's
# sources have (OSM included) shares a dedup cell with it, never merges with
# another prediction, and publishes alone or not at all.  A person confirming one in the
# reviewer publishes a `SATELLITE_{code}` row, which then owns the cluster.
# Opt-in per city: `predicted = true` in its manifest.
PREDICTED_DATA_SOURCES: dict[str, str] = city_registry.PREDICTED_DATA_SOURCES

# A prediction run covers the ground it was pointed at, not a city: it is
# staged by world tile, and each tile gives a prediction to the city whose
# territory holds it (docs/WORLD_TILES.md, shared/tile_build.py).


def notable_source_for(city_code: str) -> str:
    """The `data_source` label for a register of notable trees in *city_code*."""
    return f"NOTABLE_{city_code}"


# Cities with a notable-tree register: a list of a city's remarkable trees,
# with a name or a reason they matter, published apart from its inventory
# (Milan's alberi monumentali, Tree Boston's Big Old Trees).  A sixth source
# class: each row is linked by its ingest to the inventory tree it is
# (shared/notable.py) and lends that tree its name and significance, or
# publishes as a tree of its own when nothing matches.  It never takes part in
# the grid match; see tree_dedup.preql.  `test_notable_city_is_fully_wired`
# checks the model half.
NOTABLE_DATA_SOURCES: dict[str, str] = {
    "ITMIL": notable_source_for("ITMIL"),
    "USBOS": notable_source_for("USBOS"),
    "AUBAL": notable_source_for("AUBAL"),
    "LULUX": notable_source_for("LULUX"),
}

# Each label once: a county's inventory label is also every town's carved out of
# it (each reads its share under its own code; tests/test_data_sources.py).
DATA_SOURCES: tuple[str, ...] = tuple(dict.fromkeys(
    label
    for code in MUNICIPAL_DATA_SOURCES
    for label in (
        *MUNICIPAL_DATA_SOURCES[code],
        COMMUNITY_DATA_SOURCES[code],
        *((OSM_DATA_SOURCES[code],) if code in OSM_DATA_SOURCES else ()),
        *((SATELLITE_DATA_SOURCES[code],) if code in SATELLITE_DATA_SOURCES else ()),
        *((PREDICTED_DATA_SOURCES[code],) if code in PREDICTED_DATA_SOURCES else ()),
        *((NOTABLE_DATA_SOURCES[code],) if code in NOTABLE_DATA_SOURCES else ()),
    )
))


# ---------------------------------------------------------------------------
# Canonical tree output schema
# ---------------------------------------------------------------------------

# Arrow types every city's tree ingest must emit, mirroring the property
# declarations in tree_common.preql.  Trilogy passes these types through to the
# materialised parquet unchanged, so a column left to inference silently
# changes the parquet's physical type: an all-null pa.null() plant_date lands
# as INT32 (breaking year()), and a whole-number dbh read from CSV lands as
# BIGINT instead of DOUBLE.  Enforce rather than infer.
TREE_COLUMN_TYPES: dict[str, pa.DataType] = {
    "tree_id": pa.string(),
    "city": pa.string(),
    "data_source": pa.string(),
    "species": pa.string(),
    "cultivar": pa.string(),
    "tree_name": pa.string(),
    "plant_date": pa.date32(),
    "latitude": pa.float64(),
    "longitude": pa.float64(),
    "diameter_at_breast_height": pa.float64(),
    "crown_width_m": pa.float64(),
    "height_m": pa.float64(),
    "submission_photo_url": pa.string(),
    # How many stems the diameter stands for; see shared/diameters.py.  Null
    # where the source does not say, which is nearly everywhere.
    "stem_count": pa.int32(),
}

# Columns without a `?` prefix in the preql datasources — absence is a bug.
REQUIRED_TREE_COLUMNS = ("tree_id", "city", "data_source", "species")

# A proper name is a tree's own: one value repeated on more trees than this in
# one ingest is a common name or a placeholder ("Oak", "Street tree"), and is
# published as no name.  See enforce_tree_schema's `proper_names`.
TREE_NAME_MAX_REPEATS = 3

# The largest diameter an ingest will publish, in inches; see the guard in
# enforce_tree_schema for why it exists and why it is 5 m.
DBH_MAX_INCHES = 200.0

# The widest crown an ingest will publish, in metres; see the guard in
# enforce_tree_schema for why it exists and why it is 40 m.
CROWN_WIDTH_MAX_M = 40.0

# The tallest recorded height an ingest will publish, in metres; see the guard
# in enforce_tree_schema.  The LIDAR lookup's own ceiling (canopy.py).
RECORDED_HEIGHT_MAX_M = 60.0

# The earliest planting year an ingest will publish; see the guard in
# enforce_tree_schema for why it is the 16th century.
PLANT_DATE_MIN_YEAR = 1500


@dataclass(frozen=True)
class _SpeciesOutcome:
    """What `enforce_tree_schema` makes of one raw species string."""

    not_a_tree: bool
    species: str  # the taxon, a growth-form sentinel, or UNKNOWN_SPECIES
    cultivar: str | None  # read off the raw string, only when a taxon survived
    taxon: bool
    rewritten: bool
    formed: bool
    dropped: bool


def _species_outcome(value: str | None) -> _SpeciesOutcome:
    not_a_tree = is_not_a_tree(value)
    keep = sanitize_species(value)
    if keep is not None:
        return _SpeciesOutcome(not_a_tree, keep, extract_cultivar(value), True, keep != value, False, False)
    # Not a taxon.  Keep the growth form if the source named one -- "Palm"
    # says less than a binomial but far more than "Unknown", and it is what
    # the map icon is chosen from.
    sentinel = form_sentinel_for(value)
    if sentinel is not None:
        return _SpeciesOutcome(not_a_tree, sentinel, None, False, False, True, False)
    return _SpeciesOutcome(not_a_tree, UNKNOWN_SPECIES, None, False, False, False, value is not None)


def _species_codes(column: pa.ChunkedArray) -> tuple[pa.Array, list[_SpeciesOutcome]]:
    """Each row's index into the outcomes, one outcome per distinct value."""
    import pyarrow.compute as pc

    if pa.types.is_null(column.type):
        column = column.cast(pa.string())
    index: dict[object, int] = {}
    outcomes: list[_SpeciesOutcome] = []
    codes = []
    for chunk in column.chunks:
        encoded = pc.dictionary_encode(chunk, null_encoding="encode")
        positions = []
        for value in encoded.dictionary.to_pylist():
            if value not in index:
                index[value] = len(outcomes)
                outcomes.append(_species_outcome(value))
            positions.append(index[value])
        codes.append(pc.take(pa.array(positions, pa.int32()), encoded.indices))
    return (pa.concat_arrays(codes) if codes else pa.array([], pa.int32())), outcomes


def enforce_tree_schema(
    table: pa.Table,
    *,
    columns: dict[str, str] | None = None,
    city: str = "",
    data_source: str | None = None,
    seen_ids: set[str] | None = None,
    summary: dict[str, int] | None = None,
    proper_names: bool = False,
    dbh_floor: DbhFloorPolicy | None = None,
    as_of: date | None = None,
) -> pa.Table:
    """Cast the tree ingest columns to their canonical Arrow types.

    Every city script calls this immediately before ``emit`` so all cities'
    parquets share identical column types.

    A script that streams its city in pages -- New York, whose 1.1M rows
    peaked at 674 MiB as one table -- calls this once per page and passes the
    same ``seen_ids`` set and ``summary`` dict each time: the set carries the
    ``tree_id`` grain check across pages (a repeat in page three of an id from
    page one is still a repeat), and the dict accumulates the species-cleanup
    counts so ``report_species_cleanup`` can print the one summary line the
    refresh log expects, instead of one per page.

    Parameters
    ----------
    table:    The Arrow table about to be emitted.
    columns:  Maps a canonical name to the actual column name in *table*, for
              scripts that emit source-native names — e.g. SF passes
              ``{"tree_id": "treeid", "diameter_at_breast_height": "dbh"}``.
              Canonical names not listed are looked up as-is.
    city:     Optional city name used in error messages.
    data_source: The ``data_source`` enum value every row of this ingest
              carries (e.g. ``"SF_OPENDATA"``).  Appended as a constant column,
              which is what lets Trilogy union a city's municipal and community
              sources as disjoint partitions.  Scripts that emit a per-row
              ``data_source`` column (only the community ingest does) omit it.
    proper_names: Whether this source's ``tree_name`` is a tree's own name
              ("The Senator").  ``tree_name`` means exactly that, and is null
              on nearly every tree; a source's common-name column is not one
              (common names come from the enrichment table).  Every ingest
              that predates the change wrote its common name there, so
              without this flag the column is published as null, whatever the
              script emitted.  With it, a value repeated on more than
              ``TREE_NAME_MAX_REPEATS`` rows is still nulled, with a count in
              the log: a name is unique to its tree.  (A paged ingest checks
              repeats within a page.)
    dbh_floor: Optional documented diameter-floor policy for this source. An
              exact floor value on a sufficiently old planting becomes null,
              letting downstream predictions use age. No policy means no
              age-based rejection of small measured diameters. Units are inches
              after the city's conversion; the same rule supports every city.
    as_of:    Reference date for planting-date validation and the floor policy;
              defaults to today. Streaming callers may pin it across pages.
    Raises if ``tree_id`` repeats or is null.  ``tree_id`` is the declared
    ``grain`` of every city datasource and neither failure errors anywhere: a
    repeat fans out the joins Trilogy builds on that grain, so the Parquet comes
    back with more rows than the portal published, and a null drops its row
    entirely, because the generated join is a plain ``=`` and ``NULL = NULL`` is
    never true.  Washington DC shipped 63,527 of the first and 8,280 of the
    second for months; Boston was quietly losing 43 rows a rebuild.

    ``cultivar`` is filled from the species string where the source did not
    supply it as its own column: the quoted selection in ``Malus sargentii
    'Tina'`` is kept on the tree row while ``species`` is reduced to the
    taxon.  An ingest whose portal publishes a cultivar field maps it through
    ``columns`` and its non-null values win over the parsed ones.

    Extra columns (``borough``, …) pass through untouched.
    Casts are *safe*: a lossy conversion raises rather than silently
    truncating values.
    """
    import pyarrow.compute as pc

    as_of = as_of or date.today()
    prefix = f"{city} ingest" if city else "Ingest"
    overrides = columns or {}
    if data_source is not None:
        if data_source not in DATA_SOURCES:
            raise ValueError(
                f"{prefix}: data_source {data_source!r} is not a known source "
                f"label; add it to MUNICIPAL_DATA_SOURCES here and to that "
                f"city's `{{code}}_source` enum in its tree model together"
            )
        if "data_source" in table.schema.names:
            table = table.drop_columns(["data_source"])
        table = table.append_column(
            "data_source",
            pa.array([data_source] * table.num_rows, type=pa.string()),
        )
    unknown = set(overrides) - set(TREE_COLUMN_TYPES)
    if unknown:
        raise ValueError(
            f"{prefix}: enforce_tree_schema got unknown canonical column(s) "
            f"{sorted(unknown)}; expected any of {sorted(TREE_COLUMN_TYPES)}"
        )

    resolved = {c: overrides.get(c, c) for c in TREE_COLUMN_TYPES}
    names = set(table.schema.names)

    for canonical in REQUIRED_TREE_COLUMNS:
        actual = resolved[canonical]
        if actual not in names:
            raise ValueError(
                f"{prefix}: required column '{actual}' ({canonical}) is missing "
                f"from the emitted table"
            )

    # Species hygiene, applied for every city at the one chokepoint rather than
    # per source.  The raw value is the join key into the enrichment table, so
    # a non-taxon there is both a permanent LLM cost and a wrong map label; see
    # sanitize_species.  Sources vary in how much junk they carry -- OSM's
    # free-typed tags and the municipal "Vacant"/"Onbekend" placeholders are the
    # two big ones -- but none of them are exempt from the binomial contract.
    species_col = resolved["species"]
    if species_col in names:
        sidx = table.schema.get_field_index(species_col)
        # Every rule below is a pure function of the raw string, and an
        # inventory repeats a few hundred names across a million rows (New
        # York: 332), so each distinct value is judged once and the answers
        # mapped back by index.  Per row in Python it was most of a big
        # city's ingest time.
        codes, verdicts = _species_codes(table.column(sidx))
        # An empty planting site or a stump is not a tree; there is nothing
        # to place on the map and nothing to count.  Drop the row rather than
        # publish it as an unidentified tree.
        keep_rows = pc.invert(pc.take(pa.array([o.not_a_tree for o in verdicts], pa.bool_()), codes))
        not_a_tree = len(codes) - pc.sum(keep_rows).as_py() if len(codes) else 0
        if not_a_tree:
            table = table.filter(keep_rows)
            codes = codes.filter(keep_rows)
        # The cultivar comes off the raw string before the taxon rules see
        # it, and only stays when a taxon survived: a selection is a choice
        # *within* a taxon, so one attached to "Vacant" says nothing.  A
        # source with its own cultivar column keeps what it wrote.
        cultivar_col = resolved["cultivar"]
        cleaned = pc.take(pa.array([o.species for o in verdicts], pa.string()), codes)
        extracted = pc.take(pa.array([o.cultivar for o in verdicts], pa.string()), codes)
        if cultivar_col in table.schema.names:
            supplied = table.column(table.schema.get_field_index(cultivar_col)).to_pylist()
            cultivar_array = pa.array(
                [
                    (given.strip() if isinstance(given, str) and given.strip() else None) or own
                    if taxon
                    else None
                    for given, own, taxon in zip(
                        supplied,
                        extracted.to_pylist(),
                        pc.take(pa.array([o.taxon for o in verdicts], pa.bool_()), codes).to_pylist(),
                    )
                ],
                type=pa.string(),
            )
        else:
            cultivar_array = extracted
        tally = pc.value_counts(codes) if len(codes) else []
        dropped = rewritten = formed = 0
        for entry in tally:
            outcome, n = verdicts[entry["values"].as_py()], entry["counts"].as_py()
            rewritten += n * outcome.rewritten
            formed += n * outcome.formed
            dropped += n * outcome.dropped
        cultivared = len(cultivar_array) - cultivar_array.null_count
        table = table.set_column(sidx, species_col, cleaned)
        if cultivar_col in table.schema.names:
            table = table.set_column(
                table.schema.get_field_index(cultivar_col), cultivar_col, cultivar_array
            )
        else:
            table = table.append_column(cultivar_col, cultivar_array)
        # Never silent: a run that reshapes a tenth of its species column
        # should say so in the refresh log.
        counts = {
            "not_a_tree": not_a_tree,
            "dropped": dropped,
            "rewritten": rewritten,
            "formed": formed,
            "cultivared": cultivared,
        }
        if summary is not None:
            for key, n in counts.items():
                summary[key] = summary.get(key, 0) + n
        else:
            report_species_cleanup(counts, city=city)

    table = _proper_tree_names(
        table, resolved["tree_name"], proper_names=proper_names, city=city, summary=summary
    )

    for canonical, target in TREE_COLUMN_TYPES.items():
        actual = resolved[canonical]
        if actual not in names:
            continue
        idx = table.schema.get_field_index(actual)
        current = table.schema.field(idx).type
        if current.equals(target):
            continue
        try:
            cast = pc.cast(table.column(idx), target)
        except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as e:
            raise ValueError(
                f"{prefix}: column '{actual}' ({canonical}) has type {current}, "
                f"which cannot be safely cast to the canonical {target}: {e}"
            ) from e
        table = table.set_column(idx, actual, cast)

    # A stem no tree has.  Burlington ON published a linden with a DBH of
    # 192,913,385 inches (a coordinate or an id in the wrong column), and a
    # handful of cities carry values in the hundreds that are centimetres or
    # millimetres typed into an inches field.  Nothing downstream can use them
    # -- a crown model clamps, a histogram stretches, an average lies -- so
    # they become null here, with a count in the log.  Zero and negative are
    # placeholders, not stems, and go the same way.  200 in is 5 m: larger
    # than any street tree, smaller than the record-holding sequoias that
    # are not in a city inventory.
    dbh_column = resolved["diameter_at_breast_height"]
    if dbh_column in table.schema.names:
        dbh_idx = table.schema.get_field_index(dbh_column)
        dbh = table.column(dbh_idx)
        implausible = pc.fill_null(
            pc.or_(pc.less_equal(dbh, 0), pc.greater(dbh, DBH_MAX_INCHES)), False
        )
        n_implausible = pc.sum(pc.cast(implausible, pa.int64())).as_py() or 0
        if n_implausible:
            table = table.set_column(
                dbh_idx,
                dbh_column,
                pc.if_else(implausible, pa.scalar(None, type=pa.float64()), dbh),
            )
            if summary is not None:
                summary["implausible_dbh"] = summary.get("implausible_dbh", 0) + n_implausible
            else:
                report_implausible_dbh(n_implausible, city=city)

        # A stem wider than its species grows: a dropped decimal point or a
        # source's placeholder, under the 5 m ceiling.  See
        # GENUS_DBH_MAX_INCHES.  Runs after species hygiene, on the published
        # scientific name.
        if species_col in names:
            table, n_over = clear_over_species_ceiling(
                table, dbh_column=dbh_column, species_column=species_col,
            )
            if n_over:
                if summary is not None:
                    summary["over_species_dbh"] = summary.get("over_species_dbh", 0) + n_over
                else:
                    report_over_species_dbh(n_over, city=city)

    # A crown no street tree has.  Tokyo's Tama survey records 130 m, OSM
    # carries centimetres in a metres tag, and zero is an unmeasured tree.
    # 40 m is wider than any inventoried street or park tree (Tokyo's own
    # widest real crown is 35 m) and narrower than the handful of record
    # banyans and oaks no city survey holds.
    crown_column = resolved["crown_width_m"]
    if crown_column in table.schema.names:
        crown_idx = table.schema.get_field_index(crown_column)
        crown = table.column(crown_idx)
        implausible = pc.fill_null(
            pc.or_(pc.less_equal(crown, 0), pc.greater(crown, CROWN_WIDTH_MAX_M)), False
        )
        n_implausible = pc.sum(pc.cast(implausible, pa.int64())).as_py() or 0
        if n_implausible:
            table = table.set_column(
                crown_idx,
                crown_column,
                pc.if_else(implausible, pa.scalar(None, type=pa.float64()), crown),
            )
            if summary is not None:
                summary["implausible_crown_width"] = (
                    summary.get("implausible_crown_width", 0) + n_implausible
                )
            else:
                report_implausible_crown_width(n_implausible, city=city)

    # A height no inventoried tree has.  The inventories that record one carry
    # a few keyed in the wrong unit or with a digit too many (Sydney 812 m,
    # Naples 438 ft, Medicine Hat 115 m, the NPS cherries 260 ft), and record
    # an unmeasured tree as 0 (Latrobe: 4,030 rows) or -1.  60 m is the LIDAR
    # lookup's ceiling: taller than any street or park tree these cities hold.
    height_column = resolved["height_m"]
    if height_column in table.schema.names:
        height_idx = table.schema.get_field_index(height_column)
        height = table.column(height_idx)
        implausible = pc.fill_null(
            pc.or_(pc.less_equal(height, 0), pc.greater(height, RECORDED_HEIGHT_MAX_M)), False
        )
        n_implausible = pc.sum(pc.cast(implausible, pa.int64())).as_py() or 0
        if n_implausible:
            table = table.set_column(
                height_idx,
                height_column,
                pc.if_else(implausible, pa.scalar(None, type=pa.float64()), height),
            )
            if summary is not None:
                summary["implausible_recorded_height"] = (
                    summary.get("implausible_recorded_height", 0) + n_implausible
                )
            else:
                report_implausible_recorded_height(n_implausible, city=city)

    # A date no planting has.  A planting date is a record of a planting, and
    # the inventories carry a few that are not: three-digit years in New York
    # (`202-12-25`, a dropped digit), the years 1, 8 and 15 in Amsterdam and
    # Berlin, `1000-01-01` on fifteen Amsterdam saplings, and dates in the
    # future (New York 2108, Washington 2157, and a planting *scheduled* for
    # next month in Ottawa).  An age model reads every one of them as an age,
    # so they become null here, with a count.  The floor is 1500: Berlin and
    # Paris carry a few dozen 17th- to 19th-century dates on trees of 100-220
    # cm, which are at least estimates of something, and nothing under a
    # metre was planted before the 16th century.  A portal's *stamped default*
    # -- Edmonton's 1990-06-01, Melbourne's 1900-01-01 -- is a real-looking
    # date on a large share of a city, and is that city's ingest's to null.
    date_column = resolved["plant_date"]
    if date_column in table.schema.names:
        date_idx = table.schema.get_field_index(date_column)
        planted = table.column(date_idx)
        not_a_planting = pc.fill_null(
            pc.or_(
                pc.less(pc.year(planted), PLANT_DATE_MIN_YEAR),
                pc.greater(planted, pa.scalar(as_of, type=pa.date32())),
            ),
            False,
        )
        n_not_a_planting = pc.sum(pc.cast(not_a_planting, pa.int64())).as_py() or 0
        if n_not_a_planting:
            table = table.set_column(
                date_idx,
                date_column,
                pc.if_else(not_a_planting, pa.scalar(None, type=pa.date32()), planted),
            )
            if summary is not None:
                summary["implausible_plant_date"] = (
                    summary.get("implausible_plant_date", 0) + n_not_a_planting
                )
            else:
                report_implausible_plant_date(n_not_a_planting, city=city)

    # Run after date hygiene so an invalid old date cannot invalidate a DBH.
    if dbh_floor is not None:
        table, n_floor = clear_aged_dbh_floor(
            table, dbh_floor, dbh_column=dbh_column, date_column=date_column, as_of=as_of,
        )
        if n_floor:
            if summary is not None:
                summary["aged_dbh_floor"] = summary.get("aged_dbh_floor", 0) + n_floor
            else:
                report_aged_dbh_floor(n_floor, city=city)

    # A count no tree's stems have: zero, a negative ("not recorded"), or a
    # hedge's or coppice's past STEM_COUNT_MAX.  shared.diameters.stem_count
    # already reads a source's field this way; this holds every ingest to it.
    stems_column = resolved["stem_count"]
    if stems_column in table.schema.names:
        stems_idx = table.schema.get_field_index(stems_column)
        stems = table.column(stems_idx)
        implausible = pc.fill_null(
            pc.or_(pc.less(stems, 1), pc.greater(stems, STEM_COUNT_MAX)), False
        )
        if pc.any(implausible).as_py():
            table = table.set_column(
                stems_idx, stems_column,
                pc.if_else(implausible, pa.scalar(None, type=pa.int32()), stems),
            )

    # Backfill the optional columns this source has no value for, as typed
    # nulls.  Every ingest then emits the identical column set, so a preql
    # datasource can map `submission_photo_url: ?submission_photo_url` uniformly across cities that do
    # and don't have photos without the SELECT failing on a missing column.
    for canonical, target in TREE_COLUMN_TYPES.items():
        actual = resolved[canonical]
        if actual in table.schema.names:
            continue
        table = table.append_column(
            actual, pa.nulls(table.num_rows, type=target)
        )

    _check_tree_id_grain(table, resolved["tree_id"], prefix=prefix, seen=seen_ids)

    return table


def _proper_tree_names(
    table: pa.Table,
    column: str,
    *,
    proper_names: bool,
    city: str = "",
    summary: dict[str, int] | None = None,
) -> pa.Table:
    """``tree_name`` as a tree's own name, or null; see enforce_tree_schema."""
    if column not in table.schema.names:
        return table
    idx = table.schema.get_field_index(column)
    if not proper_names:
        return table.set_column(idx, column, pa.nulls(table.num_rows, type=pa.string()))
    values = [
        " ".join(v.split()) or None if isinstance(v, str) else None
        for v in table.column(idx).to_pylist()
    ]
    counts: dict[str, int] = {}
    for v in values:
        if v is not None:
            counts[v] = counts.get(v, 0) + 1
    repeated = {v for v, n in counts.items() if n > TREE_NAME_MAX_REPEATS}
    n_repeated = sum(counts[v] for v in repeated)
    if n_repeated:
        values = [None if v in repeated else v for v in values]
        if summary is not None:
            summary["repeated_tree_name"] = summary.get("repeated_tree_name", 0) + n_repeated
        else:
            report_repeated_tree_names(n_repeated, city=city)
    return table.set_column(idx, column, pa.array(values, type=pa.string()))


def report_repeated_tree_names(count: int, *, city: str = "") -> None:
    """One line for the names ``enforce_tree_schema`` nulled as repeats."""
    if not count:
        return
    prefix = f"{city} ingest" if city else "Ingest"
    print(
        f"{prefix}: {count} tree name(s) were shared by more than "
        f"{TREE_NAME_MAX_REPEATS} trees, so are not a tree's own name, and were "
        f"published as null",
        file=sys.stderr,
    )


def report_implausible_crown_width(count: int, *, city: str = "") -> None:
    """One line for the crown widths ``enforce_tree_schema`` nulled."""
    if not count:
        return
    prefix = f"{city} ingest" if city else "Ingest"
    print(
        f"{prefix}: {count} crown width(s) were zero, negative or over "
        f"{CROWN_WIDTH_MAX_M:.0f} m and were published as null",
        file=sys.stderr,
    )


def report_implausible_recorded_height(count: int, *, city: str = "") -> None:
    """One line for the recorded heights ``enforce_tree_schema`` nulled."""
    if not count:
        return
    prefix = f"{city} ingest" if city else "Ingest"
    print(
        f"{prefix}: {count} recorded height(s) were zero, negative or over "
        f"{RECORDED_HEIGHT_MAX_M:.0f} m and were published as null",
        file=sys.stderr,
    )


def report_implausible_dbh(count: int, *, city: str = "") -> None:
    """One line for the diameters ``enforce_tree_schema`` nulled."""
    if not count:
        return
    prefix = f"{city} ingest" if city else "Ingest"
    print(
        f"{prefix}: {count} diameter(s) were zero, negative or over "
        f"{DBH_MAX_INCHES:.0f} in and were published as null",
        file=sys.stderr,
    )


def report_over_species_dbh(count: int, *, city: str = "") -> None:
    """One line for the diameters wider than their species' trunk ceiling."""
    if not count:
        return
    prefix = f"{city} ingest" if city else "Ingest"
    print(
        f"{prefix}: {count} diameter(s) were wider than their species' widest "
        f"recorded trunk and were published as null",
        file=sys.stderr,
    )


def report_aged_dbh_floor(count: int, *, city: str = "") -> None:
    """One summary for measurements rejected by a source's DBH floor policy."""
    if count:
        prefix = f"{city} ingest" if city else "Ingest"
        print(
            f"{prefix}: {count} diameter(s) matched the source's DBH floor on older "
            "plantings and were published as null for age-based prediction",
            file=sys.stderr,
        )


def report_implausible_plant_date(count: int, *, city: str = "") -> None:
    """One line for the planting dates ``enforce_tree_schema`` nulled."""
    if not count:
        return
    prefix = f"{city} ingest" if city else "Ingest"
    print(
        f"{prefix}: {count} planting date(s) were before {PLANT_DATE_MIN_YEAR} or in "
        f"the future and were published as null",
        file=sys.stderr,
    )


def report_species_cleanup(counts: dict[str, int], *, city: str = "") -> None:
    """Print the species-cleanup summary for one ingest.

    ``enforce_tree_schema`` calls this itself unless it was given a
    ``summary`` dict to accumulate into, in which case the streaming script
    calls it once at the end.  A run that reshapes a tenth of its species
    column should say so in the refresh log, exactly once.
    """
    prefix = f"{city} ingest" if city else "Ingest"
    if counts.get("not_a_tree"):
        print(
            f"{prefix}: dropped {counts['not_a_tree']} row(s) whose species field "
            f"records an empty site or stump rather than a tree",
            file=sys.stderr,
        )
    report_implausible_dbh(counts.get("implausible_dbh", 0), city=city)
    report_over_species_dbh(counts.get("over_species_dbh", 0), city=city)
    report_aged_dbh_floor(counts.get("aged_dbh_floor", 0), city=city)
    report_implausible_crown_width(counts.get("implausible_crown_width", 0), city=city)
    report_implausible_recorded_height(counts.get("implausible_recorded_height", 0), city=city)
    report_implausible_plant_date(counts.get("implausible_plant_date", 0), city=city)
    report_repeated_tree_names(counts.get("repeated_tree_name", 0), city=city)
    if any(counts.get(k) for k in ("dropped", "rewritten", "formed", "cultivared")):
        print(
            f"{prefix}: species cleanup -- {counts.get('dropped', 0)} value(s) were not "
            f"scientific names and became {UNKNOWN_SPECIES!r}, "
            f"{counts.get('rewritten', 0)} normalised to species rank, "
            f"{counts.get('formed', 0)} kept as a growth-form sentinel, "
            f"{counts.get('cultivared', 0)} carry a cultivar on the tree row",
            file=sys.stderr,
        )


def _check_tree_id_grain(
    table: pa.Table, column: str, *, prefix: str, seen: set[str] | None = None
) -> None:
    """Refuse a repeated ``tree_id``.

    A grain violation, and Trilogy has no way to notice one -- see the note on
    ``enforce_tree_schema``.

    Every city's published Parquet was measured before this became fatal
    (2026-09-04, `count(*)` vs `count(DISTINCT tree_id)` over each object in
    GCS): seventeen of eighteen were already clean, and the eighteenth was
    Washington DC, fixed in the same change that made this raise.  So no
    currently-wired city's refresh starts failing because of it -- but a portal
    that begins publishing a duplicate id will now stop that city rather than
    inflate its counts, which is the trade this repo makes everywhere else.
    """
    if column not in table.schema.names:
        return
    ids = table.column(column).to_pylist()
    # A streaming ingest passes one set across its pages, so a repeat of a
    # page-one id in page three is still caught.
    if seen is None:
        seen = set()
    repeats: set[str] = set()
    nulls = 0
    for value in ids:
        if value is None or value == "":
            nulls += 1
        elif value in seen:
            repeats.add(value)
        else:
            seen.add(value)
    if not repeats and not nulls:
        return

    problems = []
    if repeats:
        sample = ", ".join(sorted(repeats)[:5])
        problems.append(
            f"{len(repeats)} value(s) repeat (e.g. {sample}), so joins on that "
            f"grain will fan out"
        )
    if nulls:
        problems.append(
            f"{nulls} row(s) have no value, and Trilogy joins the grain with a "
            f"plain `=`, so those rows are dropped from the Parquet silently"
        )
    raise ValueError(
        f"{prefix}: '{column}' is the declared grain but " + "; ".join(problems)
        + ". If the source has no unique per-tree column, look for a GlobalID "
        "or equivalent before falling back to a positional one (see "
        "uswas/washingtondc_tree_info.py); if the source simply leaves some "
        "rows unidentified, drop them in the ingest with a logged count rather "
        "than letting the join do it quietly (see usbos/boston_tree_info.py)"
    )


# ---------------------------------------------------------------------------
# Coordinate validation & bounding-box filtering
# ---------------------------------------------------------------------------

# Generous bounding boxes per city code — wide enough for metro-area trees,
# tight enough to catch wrong-hemisphere / wrong-continent geocoding errors.
# Format: (lat_min, lat_max, lon_min, lon_max)
# Generated from the city manifests (raw/{code}/city.toml) by tools/sync_cities.py.
CITY_BOUNDS: dict[str, tuple[float, float, float, float]] = city_registry.CITY_BOUNDS


# ---------------------------------------------------------------------------
# Cross-source dedup: grid cell per city
# ---------------------------------------------------------------------------

# The grid cell, in metres, that raw/tree_dedup.preql matches rows across
# sources with.  Two points within HALF a cell always share a cell in one of
# the four staggered grids, so 10 m is a 5 m guarantee (possible matches out to
# a ~14 m diagonal) and 20 m is a 10 m guarantee (~28 m).
#
# CALIBRATED PER CITY, never copied.  Distance alone cannot separate a
# re-mapped inventory tree from the next tree in a planted row; what does is
# pair structure, measured by `uv run tools/osm_dedup_validation.py --city CODE`:
# the mutual-nearest-neighbour rate in the 5-10 m band.  Below ~50% that band
# is mostly planting-row neighbours and the cell stays at 10 m; only a band
# that is *clearly* duplicate-dominated (the script's bar is 60%) earns 20 m.
# The errors are not symmetric -- a missed duplicate double-renders one dot,
# a false match hides a real tree -- so an ambiguous band is left alone, which
# is why London (51.5%) and New York (53.3%) sit at 10 m.
#
# `dedup_cells.py` turns these into degrees at each city's latitude, so the
# model never carries a hand-computed constant that can drift from the
# calibration written next to it.  A new city needs an entry here (start at
# 10, then measure); `test_dedup_cells.py` checks the table covers every city.
#
# **The three Canadian Socrata cities are the first sized below 10 m**, on a
# measurement the earlier cities did not have.  The band test asks whether a
# 5 m-wide ring is duplicate-dominated, which is a proxy -- and it flatters the
# bigger cell, because a cell names a *guarantee* while the staggered grid
# reaches to the diagonal, ~1.41x further.  `osm_dedup_validation.py` now also
# prints, per cell size, how many of the rows it flags are mutual nearest
# neighbours (real duplicates) and how many are not (real trees the map would
# hide), with the marginal trade between consecutive sizes.  A step up in size
# is worth taking only while it removes more duplicates than it hides trees.
#
# On that measure all three came in under the 10 m the bands alone suggested,
# and so do the three published cities spot-checked afterwards -- Tempe, the
# reference calibration, among them.  The cities wired before the marginal
# table existed are sized on the bands and are worth re-checking against it;
# deliberately not done here, because re-cutting a published city's cell
# changes which of its rows survive the prune, which is a rebuild of every one
# of them.  The measurements, the cost and the runbook are in
# `docs/DEDUP_CELL_RECALIBRATION.md` at the repo root.
# Generated from the city manifests (raw/{code}/city.toml) by tools/sync_cities.py.
DEDUP_CELL_METRES: dict[str, int] = city_registry.DEDUP_CELL_METRES


# ---------------------------------------------------------------------------
# Territories: which city an unattributed tree belongs to
# ---------------------------------------------------------------------------
#
# CITY_BOUNDS above is a *sanity* box: a municipal inventory attributes its
# own trees, so all its box has to do is catch a wrong-hemisphere coordinate,
# and it is drawn generously (Denver's reaches the mountain parks).  Two
# generous boxes overlap where cities are neighbours, and for a source that
# does NOT attribute its trees -- OpenStreetMap, whose extract is "every tree
# node in the box", and a community submission, which names a city the way
# the submitter chose -- an overlap is a tree published twice: 23,078 OSM rows
# were in the rollup under two cities (Montreal and Longueuil, Mississauga
# and Toronto, Vancouver and New Westminster, Burlington and Ajax) because
# each city's box took the whole of the other's riverfront.
#
# CITY_TERRITORY is the explicit answer: one or more rectangles per city, and
# no rectangle of one city intersects a rectangle of another
# (`tests/test_city_territory.py` checks every pair).  Membership is
# half-open, `lat_min <= lat < lat_max`, so a point on a shared edge belongs
# to exactly one city.  Where a real boundary is diagonal (Etobicoke Creek,
# the St Lawrence) the territory is a staircase of latitude bands, drawn to
# follow the municipal inventories: a few hundred municipal trees sit on the
# far side of each staircase, which is why municipal ingests keep using the
# envelope and only OSM and community rows are assigned by territory.
#
# A new city with no neighbour gets its envelope as its one rectangle;
# `new_city.py` writes that.  A city that gains a neighbour has to carve both,
# then run `tools/sync_osm_territory.py` so both models read their staged OSM
# extract through the new territory (see territory_where).
#
# Rectangles stop working where towns interlock street by street, and a
# rectangle around a city alone on the map publishes its suburbs' OSM trees
# as its own.  Such a city has its real boundary in `boundaries/{code}.json` (shared/boundary.py)
# and is that polygon: its entry here is the polygon's envelope, kept so the
# Overpass extract and every cheap pre-check still have a box, and membership
# is the polygon inside it.  A polygon town is carved out of whichever
# rectangle city its envelope sits in, with nothing to declare: the file is
# the registration (`carved_out_of`).  Boston is a polygon itself, so it and
# Cambridge, Somerville, Brookline, Belmont and Watertown simply meet; ground
# in none of them (Saugus, Revere, Waltham...) is no city's until that
# town has a boundary file of its own.
# A polygon is exact where a staircase is not, so a polygon town's own
# inventory is clipped to it too (`validate_coordinates`), and so is the
# inventory of the city it was carved from: a border tree two neighbours both
# record publishes once, from the town it stands in.

Box = tuple[float, float, float, float]

# Generated from the city manifests (raw/{code}/city.toml) by tools/sync_cities.py.
CITY_TERRITORY: dict[str, tuple[Box, ...]] = city_registry.CITY_TERRITORY


def city_territory(city_code: str) -> tuple[Box, ...]:
    """The rectangles that make up a city, for assigning an unattributed tree."""
    return CITY_TERRITORY[city_code]


def _envelope(polygon_town: str) -> Box:
    """A polygon town's one rectangle: its boundary's box rounded outward to
    4 dp (`test_a_polygon_towns_rectangle_is_its_boundarys_envelope`).  Asked
    in place of `city_boundary(...).box`, which on a worker is a download."""
    (box,) = CITY_TERRITORY[polygon_town]
    return box


@lru_cache(maxsize=None)
def carved_out_of(city_code: str) -> tuple[str, ...]:
    """The polygon towns whose ground is taken out of *city_code*'s rectangles.

    Derived, not declared: every city with a boundary file whose envelope
    reaches into one of this city's boxes.  A polygon town carves nothing
    itself -- its neighbours are polygons of the same tessellation, which
    already meet without overlapping.  The envelope is the town's own
    CITY_TERRITORY box, so this reads no polygon.
    """
    if has_boundary(city_code):
        return ()
    return tuple(
        other
        for other in boundary_codes()
        if other in CITY_TERRITORY
        and any(boxes_intersect(box, _envelope(other)) for box in CITY_TERRITORY[city_code])
    )


@lru_cache(maxsize=None)
def territory_family(city_code: str) -> tuple[str, ...]:
    """*city_code* and every city it interlocks with, sorted.

    Two cities interlock when one is a polygon town carved out of the other's
    rectangles, or when both are polygons whose envelopes overlap (Boston and
    Brookline); a family is everything reachable that way.

    A row that names one member may stand in another: Cambridge's approvals
    were recorded as Boston's while Boston's model published the metro, and a
    submission still names whichever centre the phone was nearest.  The
    shared ingests re-home such a row within its family (`territory_city`),
    and the per-city freshness probes move a family together.
    """
    family = {city_code}
    frontier = [city_code]
    while frontier:
        code = frontier.pop()
        for other in _interlocked_with(code):
            if other not in family:
                family.add(other)
                frontier.append(other)
    return tuple(sorted(family))


# Cached per city: `territory_family` walks these links for every member of every
# family, which without it repeats the same comparison ~200 times a city.
@lru_cache(maxsize=None)
def _interlocked_with(city_code: str) -> frozenset[str]:
    neighbours = set(carved_out_of(city_code))
    neighbours.update(code for code in CITY_TERRITORY if city_code in carved_out_of(code))
    if has_boundary(city_code):
        neighbours.update(
            other
            for other in boundary_codes()
            if other != city_code and other in CITY_TERRITORY
            and boxes_intersect(_envelope(city_code), _envelope(other))
        )
    return frozenset(neighbours)


def _in_own_ground(city_code: str, latitude: float, longitude: float) -> bool:
    if not any(
        lat_min <= latitude < lat_max and lon_min <= longitude < lon_max
        for lat_min, lat_max, lon_min, lon_max in CITY_TERRITORY[city_code]
    ):
        return False
    boundary = city_boundary(city_code)
    return boundary is None or boundary.contains(latitude, longitude)


def in_city_territory(city_code: str, latitude, longitude) -> bool:
    """Whether a point falls in the city's territory.

    Half-open on every rectangle edge; inside the polygon for a city with a
    boundary file; and for a rectangle city, outside every polygon town
    carved out of it.
    """
    if latitude is None or longitude is None:
        return False
    if not _in_own_ground(city_code, latitude, longitude):
        return False
    return not any(city_boundary(other).contains(latitude, longitude) for other in carved_out_of(city_code))


def territory_city(named_city: str, latitude, longitude) -> str | None:
    """The city a row belongs to, given the city it names: that city when the
    point is in its territory, else the member of its family the point is in,
    else None (the row is outside every city that could publish it)."""
    if named_city not in CITY_TERRITORY:
        return None
    if in_city_territory(named_city, latitude, longitude):
        return named_city
    for code in territory_family(named_city):
        if code != named_city and in_city_territory(code, latitude, longitude):
            return code
    return None


def city_territory_where(city_code: str) -> str:
    """`territory_where` for a city by code: its rectangles only.

    A polygon town's rectangle is its boundary's envelope.  The polygon itself
    is applied where the rows are made, in Python: the OSM extract keeps only
    the nodes `in_city_territory` (shared/osm.py), and so does every ingest.
    No model carries the polygon (it would ship every town's corners in the
    cloud bundle), so a staged extract cut before a boundary changed holds
    the old line until it is re-extracted; force its `osm-{code}` or `osm-{country}` job
    after changing a boundary file, as for any territory change."""
    return territory_where(CITY_TERRITORY[city_code])


def territory_where(boxes: tuple[Box, ...]) -> str:
    """The `where` a city model's OSM datasource reads its staged extract with.

    The extract (shared/osm.py) already fetches only the territory, but it
    runs weekly and a staged file keeps the territory it was cut with: when
    Northern Virginia (USNVA, since split into its counties) carved Arlington
    out of USWAS's box (#171), USWAS's extract from the
    week before still held 7,115 Virginia trees, and the rollup carried 5,153
    OSM ids under both cities until the next firing.  Filtering at read time
    makes a territory change take effect on the next city build.  Written into
    every model by tools/sync_osm_territory.py; tests/test_city_territory.py
    keeps the two equal.  Half-open, as in_city_territory.
    """
    return "\n    or ".join(
        f"(raw_latitude >= {lat_min} and raw_latitude < {lat_max} and "
        f"raw_longitude >= {lon_min} and raw_longitude < {lon_max})"
        for lat_min, lat_max, lon_min, lon_max in boxes
    )


def boxes_intersect(a: Box, b: Box) -> bool:
    """Whether two boxes share interior; touching edges do not."""
    return a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]


def dedup_cell_degrees(city_code: str) -> tuple[float, float]:
    """(cell_lat_deg, cell_lon_deg) for *city_code*'s dedup grid.

    A degree of latitude is ~111,320 m everywhere; a degree of longitude
    shrinks by cos(latitude), taken at the centre of the city's CITY_BOUNDS box.
    """
    metres = DEDUP_CELL_METRES[city_code]
    lat_min, lat_max, _, _ = CITY_BOUNDS[city_code]
    lat = math.radians((lat_min + lat_max) / 2)
    return metres / 111320.0, metres / (111320.0 * math.cos(lat))


# ---------------------------------------------------------------------------
# The position grid
# ---------------------------------------------------------------------------

# One fixed cell for every city, in degrees: 0.00002 deg of latitude is 2.2 m
# everywhere; 0.00003 deg of longitude is 3.3 m at the equator, 2.4 m at
# 45 deg and 1.7 m at 60 deg.  raw/tree_position.preql looks a row's cell up
# in a per-city table of cells that Overture says are under a building or a
# road (shared/overture.py builds it), and moves the row to the open ground
# that table names.  The cell is fixed rather than sized per city, the way the
# dedup grid is, so the key needs no per-city table on either side; the two
# constants are declared again in the model and test_position_grid.py pins
# that they agree.
SNAP_CELL_LAT_DEG = 0.00002
SNAP_CELL_LON_DEG = 0.00003

# The key packs the two indices into one bigint the way the dedup grid does:
# the longitude index is at most 180 / 0.00003 = 6.0e6 and the latitude index
# at most 90 / 0.00002 = 4.5e6, so 1e8 keeps them apart with no collisions,
# negative indices included, and the key stays under 1e15.
SNAP_CELL_LON_MULTIPLIER = 100_000_000


def snap_cell_indices(latitude: float, longitude: float) -> tuple[int, int]:
    """(lon_index, lat_index) of the grid cell a point falls in."""
    return (
        math.floor(longitude / SNAP_CELL_LON_DEG),
        math.floor(latitude / SNAP_CELL_LAT_DEG),
    )


def snap_cell_key(lon_index: int, lat_index: int) -> int:
    return lon_index * SNAP_CELL_LON_MULTIPLIER + lat_index


def snap_cell_for(latitude: float | None, longitude: float | None) -> int | None:
    """The packed cell key for one point, or None without coordinates."""
    if latitude is None or longitude is None:
        return None
    return snap_cell_key(*snap_cell_indices(latitude, longitude))


def snap_cell_centre(lon_index: int, lat_index: int) -> tuple[float, float]:
    """(latitude, longitude) of a cell's centre."""
    return (
        (lat_index + 0.5) * SNAP_CELL_LAT_DEG,
        (lon_index + 0.5) * SNAP_CELL_LON_DEG,
    )


# --- Coordinate ids: a source with no stable per-tree id ---------------------
#
# The rule and its reasoning are in EXTENDING.md (step 1): key on the position,
# rounded, rendered rather than hashed, and drop rows the key cannot tell apart.

# ~1 cm: below any real re-survey, and insensitive to a float writer's last digit.
COORDINATE_ID_DP = 7


def coordinate_key(lon: float, lat: float) -> tuple[float, float]:
    """The rounded `(lon, lat)` a coordinate id is built from."""
    return round(float(lon), COORDINATE_ID_DP), round(float(lat), COORDINATE_ID_DP)


def coordinate_tree_id(prefix: str, lon: float, lat: float, *, sep: str = "_") -> str:
    """`{prefix}-{lon:.7f}_{lat:.7f}`: a tree's id from its position alone.

    Never fold an attribute in: a re-survey re-measures DBH, and that would
    re-key every re-measured tree.  `sep` exists only for Tokyo, whose ids
    were published with `-` before this helper; a new city keeps `_`.
    """
    lon, lat = coordinate_key(lon, lat)
    return f"{prefix}-{lon:.{COORDINATE_ID_DP}f}{sep}{lat:.{COORDINATE_ID_DP}f}"


def drop_stacked_coordinates(
    table: pa.Table, *, label: str, identical: tuple[str, ...] = ()
) -> pa.Table:
    """Drop rows whose coordinate id another row shares.

    The id is the coordinate, so rows at one point cannot be told apart and
    publishing one would assert a tree the source never positioned.  Every
    row at a shared point is dropped -- unless `identical` names columns and
    every row at the point agrees on all of them (one tree recorded twice),
    when the first is kept.  Row order is otherwise preserved.  Logs counts.
    """
    ids = table["tree_id"].to_pylist()
    at_point: dict[str, list[int]] = {}
    for i, key in enumerate(ids):
        at_point.setdefault(key, []).append(i)
    stacked = {k: rows for k, rows in at_point.items() if len(rows) > 1}
    if not stacked:
        return table
    values = {c: table[c].to_pylist() for c in identical}
    drop: set[int] = set()
    repeats = repeat_rows = 0
    for rows in stacked.values():
        if identical and len({tuple(values[c][i] for c in identical) for i in rows}) == 1:
            drop.update(rows[1:])
            repeats += 1
            repeat_rows += len(rows) - 1
        else:
            drop.update(rows)
    kept = table.filter(pa.array([i not in drop for i in range(len(ids))]))
    different = len(stacked) - repeats
    print(
        f"{label}: dropped {len(drop) - repeat_rows} row(s) at {different} shared "
        f"coordinate(s)"
        + (f" and {repeat_rows} identical repeat(s) at {repeats} more" if repeats else "")
        + f", leaving {kept.num_rows}",
        file=sys.stderr,
    )
    return kept


def validate_coordinates(
    table: pa.Table,
    city: str = "",
    city_code: str = "",
    threshold: float = 0.10,
) -> pa.Table:
    """Validate and filter coordinates, returning the cleaned table.

    1. Raises ValueError if the table has 0 rows or >threshold null lat/lon.
    2. If *city_code* matches a CITY_BOUNDS entry, drops rows outside the
       bounding box and logs the count to stderr.
    3. If the city's territory is drawn by a polygon -- its own boundary, or
       the towns carved out of it -- drops rows outside the territory too
       (`clip_to_polygon_territory`).

    Parameters
    ----------
    table:      The Arrow table to validate.
    city:       Optional city name used in error messages.
    city_code:  City code (e.g. "USSFO") for bounding-box filtering.
    threshold:  Maximum allowed null fraction for latitude/longitude (default 10%).

    Returns
    -------
    The table with out-of-bounds rows removed (if a bounding box was applied).
    """
    import pyarrow.compute as pc

    n = table.num_rows
    prefix = f"{city} ingest" if city else "Ingest"
    if n == 0:
        raise ValueError(f"{prefix} produced 0 rows")
    for col in ("latitude", "longitude"):
        null_count = table.column(col).null_count
        if null_count == n:
            raise ValueError(
                f"{prefix}: '{col}' is NULL for all {n} rows — "
                "coordinate extraction failed"
            )
        null_pct = null_count / n
        if null_pct > threshold:
            raise ValueError(
                f"{prefix}: '{col}' is NULL for {null_pct:.0%} of rows "
                f"({null_count}/{n})"
            )

    bounds = CITY_BOUNDS.get(city_code)
    if bounds:
        lat_min, lat_max, lon_min, lon_max = bounds
        mask = (
            pc.and_(
                pc.and_(
                    pc.greater_equal(table["latitude"], lat_min),
                    pc.less_equal(table["latitude"], lat_max),
                ),
                pc.and_(
                    pc.greater_equal(table["longitude"], lon_min),
                    pc.less_equal(table["longitude"], lon_max),
                ),
            )
        )
        filtered = table.filter(mask)
        dropped = n - filtered.num_rows
        if dropped:
            # Break the count down by cause.  A null or (0, 0) coordinate fails
            # the comparisons above just like a genuinely distant one, so
            # reporting them all as "outside bounds" says the bounding box is
            # too tight when the real answer is that the source has no location
            # for those rows.  LA drops 262,112 rows here and every one of them
            # is a missing or null-island coordinate -- 120,000 sampled records
            # contained no valid coordinate outside the box at all -- but the
            # message read as a geography problem and cost an investigation.
            lat_col, lon_col = table["latitude"], table["longitude"]
            missing = pc.sum(
                pc.cast(pc.or_(pc.is_null(lat_col), pc.is_null(lon_col)), pa.int64())
            ).as_py() or 0
            at_origin = pc.sum(
                pc.cast(
                    pc.and_(
                        pc.fill_null(pc.equal(lat_col, 0), False),
                        pc.fill_null(pc.equal(lon_col, 0), False),
                    ),
                    pa.int64(),
                )
            ).as_py() or 0
            elsewhere = dropped - missing - at_origin
            parts = []
            if missing:
                parts.append(f"{missing} missing a coordinate")
            if at_origin:
                parts.append(f"{at_origin} at (0, 0)")
            if elsewhere:
                parts.append(
                    f"{elsewhere} outside {lat_min}–{lat_max}°N, "
                    f"{lon_min}–{lon_max}°E"
                )
            print(
                f"{prefix}: dropped {dropped} rows without a usable "
                f"{city_code} location (" + ", ".join(parts) + ")",
                file=sys.stderr,
            )
        return clip_to_polygon_territory(filtered, city=city, city_code=city_code)

    return table


def clip_to_polygon_territory(table: pa.Table, city: str = "", city_code: str = "") -> pa.Table:
    """Drop an inventory's rows that stand in a neighbouring polygon town.

    Only where a polygon draws the line: a city of rectangles keeps every row
    its portal attributes to it, because a staircase is too coarse to overrule
    the publisher.  A polygon is not, and two towns that meet at a street both
    inventory the trees on it (Cambridge and Somerville record ~100 of the
    same trees): keeping each tree only in the town it stands in is what
    publishes it once.  The price is the tree one town maintains a few metres
    past its line that the neighbour does not record, logged here by count.
    """
    if not has_boundary(city_code) and not carved_out_of(city_code):
        return table
    inside = pa.array(
        [
            in_city_territory(city_code, latitude, longitude)
            for latitude, longitude in zip(
                table["latitude"].to_pylist(), table["longitude"].to_pylist()
            )
        ],
        type=pa.bool_(),
    )
    clipped = table.filter(inside)
    dropped = table.num_rows - clipped.num_rows
    if dropped:
        prefix = f"{city} ingest" if city else "Ingest"
        print(
            f"{prefix}: dropped {dropped} of {table.num_rows} rows that stand outside "
            f"{city_code}'s boundary, in a neighbouring town's territory",
            file=sys.stderr,
        )
    return clipped


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

# Every request identifies the application. Portals reject the default
# `python-requests/...` User-Agent: Overpass with HTTP 406, Montreal's CKAN
# with 403 (from 2026-10). `_send` and the streaming downloads add this unless
# the caller sets its own User-Agent.
DEFAULT_HEADERS = {
    "User-Agent": "sf-tree-reporting/1.0 (https://github.com/greenmtnboy/tree_reporting)"
}
OVERPASS_HEADERS = DEFAULT_HEADERS


def _with_default_headers(headers: dict | None) -> dict:
    return {**DEFAULT_HEADERS, **(headers or {})}


class UpstreamUnavailable(RuntimeError):
    """An open data portal did not serve usable data.

    Covers everything that is the *portal's* problem rather than ours: connection
    errors, 5xx, 429, and 2xx responses whose body is not what the endpoint
    documents (a maintenance page served with HTTP 200 is the common one).
    Distinct from a parse error against a genuine payload, which means our field
    mapping is wrong and must stay loud.

    Subclasses RuntimeError so callers that only catch RuntimeError still work.
    """


def _body_snippet(response: requests.Response, limit: int = 160) -> str:
    """A one-line, truncated preview of a response body for error messages."""
    text = " ".join((response.text or "").split())
    # ASCII ellipsis: probe stderr lands in job logs with unpredictable encodings.
    return text[:limit] + ("..." if len(text) > limit else "")


# Overpass reports overload the same way whether it ran out of time or memory;
# anything else in `remark` (attribution notes, tag advisories) is not a failure.
_OVERPASS_FAILURE_RE = re.compile(
    r"runtime error|timed out|out of memory|too many requests", re.I
)


def error_envelope(payload) -> str | None:
    """A server-side error reported *inside* an HTTP 200 JSON body, if present.

    The GIS platforms these ingests use all answer a failed query with 200 and
    an error object rather than a 5xx — ArcGIS returns
    ``{"error": {"code": 500, "message": "Error performing query operation"}}``
    for a statistics query its backend could not run.  Left unclassified, that
    reaches the caller as a well-formed payload with no rows, and every probe's
    "no features" guard turns a portal hiccup into a fatal error.
    """
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    # ArcGIS / CKAN: a nested error object.
    if isinstance(error, dict) and (error.get("message") or error.get("code")):
        return f"{error.get('code', 'error')}: {error.get('message', '')}".strip()
    # Socrata: {"error": true, "message": "..."}
    if error is True:
        return str(payload.get("message") or "error")
    # CKAN failure with no error object.
    if payload.get("success") is False:
        return str(error or "success=false")
    # Overpass: an overloaded or timed-out query is HTTP 200 with a well-formed
    # body, an empty `elements` list and the failure in `remark`:
    #   {"elements": [], "remark": "runtime error: Query timed out in
    #    \"query\" at line 3 after 180 seconds."}
    # There is no `error` key, so without this the caller sees a valid payload
    # with no rows and its own "no features" guard turns an Overpass hiccup
    # into a fatal, unretried error.  `remark` is also used for benign notes,
    # so only the failure wordings count.
    remark = payload.get("remark")
    if isinstance(remark, str) and _OVERPASS_FAILURE_RE.search(remark):
        return f"overpass remark: {remark.strip()}"
    return None


def response_json(response: requests.Response, url: str):
    """Decode a JSON response, or raise UpstreamUnavailable describing the body.

    ``response.json()`` on an HTML maintenance page raises a bare
    ``JSONDecodeError: Expecting value: line 2 column 9``, which names neither
    the host nor what it actually served — the failure mode that made a
    gdi.berlin.de outage read like a bug in the probe.  This reports the status,
    content type, size and the first line of the body instead.

    A 200 carrying a provider error envelope is treated the same way: it is the
    portal saying it could not serve the request, so it is worth retrying and
    worth degrading on, not worth failing the whole refresh over.
    """
    try:
        payload = response.json()
    except ValueError as e:
        content_type = response.headers.get("Content-Type") or "unset"
        raise UpstreamUnavailable(
            f"{url} returned HTTP {response.status_code} with a non-JSON body "
            f"(content-type {content_type}, {len(response.content)} bytes): "
            f"{_body_snippet(response)!r} ({e})"
        ) from e
    detail = error_envelope(payload)
    if detail:
        raise UpstreamUnavailable(
            f"{url} returned HTTP {response.status_code} with an error payload: "
            f"{detail}"
        )
    return payload


def _retry(
    attempt: "Callable[[], object]",
    *,
    url: str,
    what: str,
    max_retries: int,
    backoff: float,
):
    """Call *attempt* until it succeeds, backing off on UpstreamUnavailable.

    *attempt* raises UpstreamUnavailable for a failure worth retrying; any other
    exception (a 4xx, a bad field mapping) propagates on the first try.
    """
    err = ""
    for i in range(max_retries):
        try:
            return attempt()
        except UpstreamUnavailable as e:
            err = str(e)
        if i < max_retries - 1:
            wait = backoff * (2 ** i)
            print(
                f"[retry {i + 1}/{max_retries}] {err}, waiting {wait:.0f}s",
                file=sys.stderr,
            )
            time.sleep(wait)
    raise UpstreamUnavailable(
        f"Failed to {what} {url} after {max_retries} attempts: {err}"
    )


def _send(method: str, url: str, **kwargs) -> requests.Response:
    """One HTTP attempt, classified: retryable failures raise UpstreamUnavailable.

    4xx other than 429 raise HTTPError immediately — auth, forbidden and not
    found are client-side problems that retrying cannot fix.
    """
    import requests

    try:
        kwargs["headers"] = _with_default_headers(kwargs.get("headers"))
        if "verify" not in kwargs:
            # A few hosts serve an incomplete TLS chain (leaf only); add their
            # missing intermediate to certifi's roots so verification stays ON.
            # None for every other host. See shared/tls_intermediates.py.
            from shared.tls_intermediates import verify_bundle_for

            bundle = verify_bundle_for(url)
            if bundle:
                kwargs["verify"] = bundle
        r = requests.request(method, url, **kwargs)
    except requests.exceptions.RequestException as e:
        raise UpstreamUnavailable(str(e)) from e
    if r.status_code < 400:
        return r
    if 400 <= r.status_code < 500 and r.status_code != 429:
        r.raise_for_status()  # raises immediately, no retry
    raise UpstreamUnavailable(f"HTTP {r.status_code}")


def get_with_retry(
    url: str,
    timeout: int = 120,
    max_retries: int = 5,
    backoff: float = 2.0,
    headers: dict | None = None,
    params: dict | None = None,
) -> requests.Response:
    """GET with exponential backoff on 5xx / connection errors.

    4xx errors (except 429 Too Many Requests) are not retried — they indicate
    a client-side problem (auth, forbidden, not found) that retrying won't fix.

    Callers expecting JSON should use `get_json_with_retry`, which also retries
    a 2xx whose body isn't JSON.
    """
    return _retry(
        lambda: _send("GET", url, timeout=timeout, headers=headers, params=params),
        url=url,
        what="fetch",
        max_retries=max_retries,
        backoff=backoff,
    )


def head_with_retry(
    url: str,
    timeout: int = 120,
    max_retries: int = 5,
    backoff: float = 2.0,
    headers: dict | None = None,
) -> requests.Response:
    """HEAD with the same retry policy as `get_with_retry`.

    For a probe whose only watermark is a static file's `Last-Modified`
    (Taipei publishes its tree CSVs as blobs with no catalogue stamp).
    Redirects are followed so the header read is the file's, not the
    redirector's.
    """
    return _retry(
        lambda: _send(
            "HEAD", url, timeout=timeout, headers=headers, allow_redirects=True
        ),
        url=url,
        what="probe",
        max_retries=max_retries,
        backoff=backoff,
    )


def get_json_with_retry(
    url: str,
    timeout: int = 120,
    max_retries: int = 5,
    backoff: float = 2.0,
    headers: dict | None = None,
    params: dict | None = None,
):
    """GET and decode JSON, retrying non-JSON 2xx bodies as well as 5xx.

    Portals in maintenance often answer *every* path with HTTP 200 and an HTML
    holding page — gdi.berlin.de serves a 1.4 KB "Wartungsarbeiten" page for the
    WFS and the metadata API alike.  That is a transient outage, so it is worth
    the same backoff as a 503, and worth an error message that says so.
    """

    def attempt():
        response = _send("GET", url, timeout=timeout, headers=headers, params=params)
        return response_json(response, url)

    return _retry(
        attempt, url=url, what="fetch JSON from", max_retries=max_retries, backoff=backoff
    )


def post_with_retry(
    url: str,
    data: dict,
    timeout: int = 240,
    max_retries: int = 5,
    backoff: float = 10.0,
    headers: dict | None = None,
) -> requests.Response:
    """POST with exponential backoff on 5xx / connection errors.

    Longer default backoff than get_with_retry — suited to Overpass API.
    4xx errors (except 429) are not retried.
    """
    return _retry(
        lambda: _send("POST", url, data=data, timeout=timeout, headers=headers),
        url=url,
        what="POST",
        max_retries=max_retries,
        backoff=backoff,
    )


def post_json_with_retry(
    url: str,
    data: dict,
    timeout: int = 240,
    max_retries: int = 5,
    backoff: float = 10.0,
    headers: dict | None = None,
):
    """POST and decode JSON, retrying non-JSON 2xx bodies as well as 5xx.

    Overpass in particular answers an overloaded instance with a 200 HTML error
    page rather than the JSON its API documents.
    """

    def attempt():
        response = _send("POST", url, data=data, timeout=timeout, headers=headers)
        return response_json(response, url)

    return _retry(
        attempt,
        url=url,
        what="POST JSON to",
        max_retries=max_retries,
        backoff=backoff,
    )


def download_parquet(url: str, timeout: int = 300) -> io.BytesIO:
    """Stream-download a parquet file into a BytesIO buffer and return it seeked to 0."""
    import requests

    r = requests.get(url, stream=True, timeout=timeout, headers=_with_default_headers(None))
    r.raise_for_status()
    buf = io.BytesIO()
    for chunk in r.iter_content(chunk_size=1024 * 1024):
        if chunk:
            buf.write(chunk)
    buf.seek(0)
    return buf


# ---------------------------------------------------------------------------
# Staged sources
# ---------------------------------------------------------------------------

# Some sources are too fragile to hit during a refresh.  Overpass allows two
# concurrent slots per client IP and answers an over-budget request with HTTP
# 200 carrying an error remark, so a refresh at `parallelism = 3` could fail a
# city on a transient -- `london_landmark_info` died that way and took
# `full_landmark_info` with it, while the same script run alone finished in
# 6.8s.  Those sources are *staged*: an extract script fetches them on its own
# schedule and writes a parquet here, and the refresh only ever reads the
# staged copy.
#
# The staging objects live in GCS rather than in the repo.  They were committed
# at first, which worked but made the freshness signal a lie: the probes read
# the file's mtime, and **git does not preserve mtime**.  Every fresh clone --
# which is every cloud job run -- stamps the checkout time, so the watermark
# advanced on every tick and Boston and Tempe rebuilt three times a day.  That
# is the same every-tick thrash the staging design set out to avoid; it had
# only swapped Overpass's minute-resolution timestamp for a checkout timestamp.
# A GCS object's Last-Modified is a real publication time that survives
# cloning, so `staging_modified_at` is a watermark that only moves when an
# extract is actually re-run.
STAGING_BASE_URL = "https://storage.googleapis.com/trilogy_public_models/duckdb/staging"
STAGING_GCS_PREFIX = "gs://trilogy_public_models/duckdb/staging"

# Staged files that live in the jobs' own bucket instead.  It is in us-east1,
# where the jobs run, so reading it carries no transfer charge, and a city job
# downloads its predictions (over 400 MB for Boston) on every build.  Nothing
# here is read by a browser.  A staged file's bucket follows from its name, so
# readers, probes and uploads cannot disagree.
JOB_DATA_BUCKET = "trilogy_job_data_us_east1"
JOB_DATA_STAGED_SUFFIXES = ("_predicted_staging.parquet",)


def staging_url(name: str) -> str:
    """Public read URL for a staged parquet, for a preql `file` clause."""
    if name.endswith(JOB_DATA_STAGED_SUFFIXES):
        return f"https://storage.googleapis.com/{JOB_DATA_BUCKET}/duckdb/staging/{name}"
    return f"{STAGING_BASE_URL}/{name}"


def staging_gcs_uri(name: str) -> str:
    """`gs://` write URI for a staged parquet."""
    if name.endswith(JOB_DATA_STAGED_SUFFIXES):
        return f"gs://{JOB_DATA_BUCKET}/duckdb/staging/{name}"
    return f"{STAGING_GCS_PREFIX}/{name}"


def staging_modified_at(name: str) -> datetime:
    """Publication time of a staged parquet, from the GCS object metadata.

    Returns the epoch when the object does not exist, matching how a missing
    staging file behaved when these lived on disk: an absent optional source
    sits out the run rather than aborting it.  A transport failure raises
    `UpstreamUnavailable` so `emit_freshness` degrades the same way.

    The objects are served with `Cache-Control: max-age=3600`, so the request
    carries a cache-buster -- without one a probe run just after an extract
    would read the previous publication time and call the city fresh.
    """
    import requests

    url = f"{staging_url(name)}?cb={int(time.time())}"
    try:
        response = requests.head(url, timeout=30, allow_redirects=True)
    except requests.RequestException as err:
        raise UpstreamUnavailable(f"Failed to HEAD staged object {name}: {err}") from err
    if response.status_code == 404:
        return datetime.fromtimestamp(0, tz=timezone.utc)
    if response.status_code >= 400:
        raise UpstreamUnavailable(
            f"HEAD {url} returned HTTP {response.status_code}"
        )
    header = response.headers.get("Last-Modified")
    if not header:
        # Not an availability problem: GCS always sends this, so its absence
        # means the URL is not the object we think it is.
        raise RuntimeError(f"staged object {name} has no Last-Modified header")
    return parsedate_to_datetime(header).astimezone(timezone.utc)


def upload_staging(local_path, name: str) -> None:
    """Publish a locally written staging parquet to GCS.

    Called by the extract scripts, which run on their own schedule and are the
    only writers.  Uploading is what makes the city's Parquet stale, so it is
    also the moment the refresh is allowed to notice the new data.
    """
    from google.cloud import storage as gcs

    uri = staging_gcs_uri(name)
    bucket_name, _, blob_name = uri[len("gs://"):].partition("/")
    blob = gcs.Client().bucket(bucket_name).blob(blob_name)
    blob.upload_from_filename(str(local_path))
    print(f"uploaded {local_path} -> {uri}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Streaming ingest
# ---------------------------------------------------------------------------

# A city ingest that accumulates every source record before transforming holds
# the whole dataset as Python dicts, which is the most expensive representation
# available: Amsterdam's 325k records peaked at 882 MB of Python heap and failed
# every cloud refresh that actually rebuilt it, while passing locally every
# time.  The failure is latent rather than absent for the others -- a city is
# only rebuilt when its source updates, so an ingest can sit oversized for
# months and break the day its portal publishes.
#
# The fix is always the same shape: yield a chunk of records, convert it to
# Arrow, drop the dicts.  Peak memory becomes one chunk plus the accumulated
# columnar data, which is roughly a tenth of the dict form and does not grow
# with the number of chunks.  These helpers exist so a new city gets that for
# free instead of reinventing the accumulate-everything loop.

DEFAULT_CHUNK_ROWS = 50_000


def stream_to_table(
    chunks: Iterable[list[dict]],
    transform: Callable[[list[dict]], pa.Table],
    *, keep: Callable[[dict], bool] | None = None,
    label: str = "",
) -> pa.Table:
    """Transform each chunk to Arrow and concatenate.

    The counterpart to the `iter_*` helpers below and the piece that actually
    bounds memory: `transform` runs per chunk, so the dicts for a chunk become
    garbage as soon as its Arrow table exists.

    `keep` filters records before transforming, for sources that carry rows
    which are not trees at all (Amsterdam publishes tree stumps alongside
    trees).  Filtering here rather than after the concat means the dropped rows
    never occupy a column.
    """
    tables: list[pa.Table] = []
    seen = kept = 0
    for chunk in chunks:
        seen += len(chunk)
        if keep is not None:
            chunk = [r for r in chunk if keep(r)]
        kept += len(chunk)
        if chunk:
            tables.append(transform(chunk))
    if not tables:
        raise RuntimeError(f"{label or 'ingest'}: source produced no rows")
    table = pa.concat_tables(tables)
    print(
        f"{label or 'ingest'}: streamed {seen} record(s) in {len(tables)} chunk(s)"
        + (f", {seen - kept} filtered out" if seen != kept else ""),
        file=sys.stderr,
    )
    return table


def stream_table_batches(
    table: pa.Table,
    transform: Callable[[pa.Table], pa.Table],
    *,
    chunk_rows: int = DEFAULT_CHUNK_ROWS,
    label: str = "",
) -> pa.Table:
    """Run a table-shaped `transform` over slices, concatenating the results.

    The counterpart of `stream_to_table` for cities whose source is one bulk
    file read with `pyarrow.csv` rather than a paged API.  The Arrow table
    itself is compact -- a million rows is unremarkable -- but these transforms
    call `.to_pylist()` on each column, which materialises a Python object per
    value and is where the memory actually goes.  Slicing bounds that to one
    chunk at a time; a zero-copy slice costs nothing, and the Python objects
    for each chunk become garbage as soon as its Arrow output exists.
    """
    if table.num_rows == 0:
        raise RuntimeError(f"{label or 'ingest'}: source produced no rows")
    out: list[pa.Table] = []
    for start in range(0, table.num_rows, chunk_rows):
        out.append(transform(table.slice(start, chunk_rows)))
    result = pa.concat_tables(out)
    print(
        f"{label or 'ingest'}: transformed {table.num_rows} row(s) "
        f"in {len(out)} chunk(s)",
        file=sys.stderr,
    )
    return result


def iter_link_pages(
    url: str, *, rows_key: str, next_key: str = "next", **kwargs
) -> Iterator[list[dict]]:
    """Pages from an API that advertises the next page as a link.

    The HAL/DSO shape: `_embedded.<rows_key>` holds the records and
    `_links.<next_key>.href` the next page, absent on the last.
    """
    while url:
        data = get_json_with_retry(url, **kwargs)
        yield data.get("_embedded", {}).get(rows_key, [])
        link = data.get("_links", {}).get(next_key, {})
        url = link.get("href") if isinstance(link, dict) else None


def iter_offset_pages(
    fetch_page: Callable[[int], list[dict]], *, page_size: int
) -> Iterator[list[dict]]:
    """Pages from an API paged by offset, stopping on a short or empty page.

    `fetch_page(offset)` returns that page's records.  Covers both the Socrata
    `$offset`/`$limit` and WFS `startIndex`/`COUNT` spellings -- the caller
    supplies the request, this owns the loop and the termination rule.
    """
    offset = 0
    while True:
        batch = fetch_page(offset)
        if not batch:
            return
        yield batch
        if len(batch) < page_size:
            return
        offset += page_size


def iter_csv_row_chunks(
    url: str,
    *,
    chunk_rows: int = DEFAULT_CHUNK_ROWS,
    delimiter: str | None = None,
    timeout: int = 600,
) -> Iterator[list[dict]]:
    """Chunks of dict rows from a remote CSV, without holding the whole file.

    Streams the body to a temporary file and reads it back with
    `csv.DictReader`, so peak memory is one chunk rather than the file text
    *and* a dict per row simultaneously -- London's 1.1M-row CSV was doing
    both.  The temporary file is removed on the way out.

    The delimiter is sniffed from the header when not given, since these
    exports are inconsistently comma- and semicolon-separated.
    """
    import csv
    import tempfile

    import requests

    handle, path = tempfile.mkstemp(suffix=".csv")
    os.close(handle)
    try:
        with requests.get(url, stream=True, timeout=timeout, headers=_with_default_headers(None)) as r:
            r.raise_for_status()
            with open(path, "wb") as fh:
                for block_ in r.iter_content(chunk_size=1024 * 1024):
                    if block_:
                        fh.write(block_)
        # utf-8-sig strips a BOM when present; latin-1 never fails, so it is a
        # safe last resort for these municipal exports.
        for encoding in ("utf-8-sig", "latin-1"):
            try:
                with open(path, "r", encoding=encoding, newline="") as fh:
                    header = fh.readline()
                    if delimiter is None:
                        sep = max(",;	|", key=header.count)
                    else:
                        sep = delimiter
                    fh.seek(0)
                    reader = csv.DictReader(fh, delimiter=sep)
                    chunk: list[dict] = []
                    for row in reader:
                        chunk.append(row)
                        if len(chunk) >= chunk_rows:
                            yield chunk
                            chunk = []
                    if chunk:
                        yield chunk
                return
            except UnicodeDecodeError:
                continue
        raise RuntimeError(f"could not decode CSV at {url}")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Pushdown filters
# ---------------------------------------------------------------------------

def pushdown_equals(filters: "Iterable[Filter]", column: str) -> str | None:
    """The value an `=` filter Trilogy pushed down pins *column* to, if any.

    A datasource-level `where city = 'USTEM'` is compiled into both a SQL
    predicate and a `--filter 'city=USTEM'` argument, which `trilogy.io.run`
    parses and hands to a source that declares a `filters` parameter.  Such a
    source owns its filters, so `run` does not re-apply them; honouring one is
    still only an optimisation here, because the SQL predicate filters the
    rows either way.  That is why any other filter is ignored rather than
    fatal.
    """
    for f in filters:
        if f.column.lower() == column and f.op == "=" and f.value is not None:
            return str(f.value).strip()
    return None


def required_city(filters: "Iterable[Filter]", script: str, known: "Iterable[str]", configure: str) -> str:
    """The city a staging script is pinned to: unlike `pushdown_equals`, mandatory.

    These scripts fetch one city's rows from a shared upstream, so a missing
    filter would mean fetching every city's on every firing.
    """
    code = (pushdown_equals(filters, "city") or "").upper()
    if not code:
        raise ContractError(
            f"{script} needs a city: the staging model's datasource must carry "
            "`where city = '<CODE>'`, which Trilogy pushes down as --filter."
        )
    if code not in set(known):
        raise ContractError(f"{code} is not configured for {script}; {configure}")
    return code


# ---------------------------------------------------------------------------
# Freshness probes
# ---------------------------------------------------------------------------

# What a probe emits when its portal is unreachable.  It loses every
# `greatest()` against a real timestamp, so the city's Parquet compares as fresh
# and is skipped for this run rather than rebuilt from a portal that is down.
PORTAL_UNAVAILABLE_TIMESTAMP = datetime(1970, 1, 1, tzinfo=timezone.utc)


def emit_freshness(
    city_code: str | None,
    fetch: "Callable[[], datetime]",
    *,
    label: str = "",
) -> None:
    """Serve `freshness_table` as this probe's `trilogy.io` source, and exit.

    The fetch runs inside `run`, so a traced refresh sees the probe's own time,
    rows and error.
    """
    raise SystemExit(run(lambda: freshness_table(city_code, fetch, label=label)))


def freshness_table(
    city_code: str | None,
    fetch: "Callable[[], datetime]",
    *,
    label: str = "",
) -> pa.Table:
    """The one-row freshness table Trilogy probes, tolerating a dead portal.

    *city_code* is the five-letter code the probe reports for, emitted as the
    `city` column; pass None for a probe with no city (the ecoregion layer) and
    name it with *label* for the log line instead.

    Every tree and landmark probe is a root datasource feeding some Parquet's
    `freshness by`, and Trilogy collects those watermarks in one un-isolated
    planning phase: `_collect_root_watermarks` calls `future.result()` with no
    per-probe guard, so a single probe raising ends the whole `trilogy refresh
    raw` command before any asset is refreshed.  One city's portal being in
    maintenance therefore fails all fourteen cities plus landmarks and
    enrichment — the same blast radius a raising community probe would have.

    So an *availability* failure (connection error, 5xx, 429, or a 2xx that
    isn't the documented payload) degrades to PORTAL_UNAVAILABLE_TIMESTAMP with
    a loud stderr note: this city sits out the run and the next scheduled tick
    picks it up once the portal is back.

    A *parse* failure does not degrade.  A KeyError or a bad date against a
    genuine payload means our field mapping drifted from the portal's schema,
    and silently reporting "no new data" would freeze the city's Parquet
    indefinitely with nothing in the logs.  Those still abort, loudly.
    """
    try:
        updated_at = fetch()
    except UpstreamUnavailable as e:
        # One line, and short.  A degrading probe is the *expected* path when a
        # portal is down, but the retry helper's message quotes the offending
        # body, and a run's captured stderr is a tail: Berlin in maintenance
        # printed its 1.4 KB holding page ten times over and pushed the
        # traceback of a genuinely failing asset clean out of the window, which
        # cost two diagnostic round trips on an unrelated bug.  A probe that is
        # working as designed must not be able to hide the errors of one that
        # is not.
        detail = " ".join(str(e).split())
        if len(detail) > 200:
            detail = detail[:200] + "…"
        print(
            f"{label or city_code} freshness probe: portal unavailable "
            f"({detail}); reporting no new data so the refresh can proceed",
            file=sys.stderr,
        )
        updated_at = PORTAL_UNAVAILABLE_TIMESTAMP
    columns = {}
    if city_code is not None:
        columns["city"] = pa.array([city_code], type=pa.string())
    columns["data_updated_through"] = pa.array(
        [updated_at], type=pa.timestamp("us", tz="UTC")
    )
    return pa.table(columns)


# ---------------------------------------------------------------------------
# WKB / WKT geometry helpers
# ---------------------------------------------------------------------------

def parse_wkb_point(wkb: bytes | None) -> tuple[float | None, float | None]:
    """Parse a WKB binary Point into (lon, lat).

    OpenDataSoft exports geo_point_2d as WKB:
      byte 0   : byte order (1 = little-endian, 0 = big-endian)
      bytes 1-4: geometry type (uint32, value 1 = Point)
      bytes 5-12: x (double) = longitude
      bytes 13-20: y (double) = latitude

    Returns (None, None) for None or too-short input.
    """
    if wkb is None or len(wkb) < 21:
        return None, None
    bo = "<" if wkb[0] == 1 else ">"
    x, y = struct.unpack_from(bo + "dd", wkb, 5)
    return x, y


def make_point_wkt(lon, lat) -> str | None:
    """Return a WKT POINT string or None if either coordinate is None."""
    if lon is None or lat is None:
        return None
    return f"POINT({lon} {lat})"


# ---------------------------------------------------------------------------
# RD New (EPSG:28992) → WGS84
# ---------------------------------------------------------------------------

def rd_to_wgs84(x: float, y: float) -> tuple[float, float]:
    """Convert RD New (x, y) to (lat, lon) in WGS84.

    Polynomial approximation (~1 m accuracy).
    Coefficients from the Dutch Kadaster / RDNAPTRANS reference.
    """
    x0, y0 = 155000.0, 463000.0
    phi0, lam0 = 52.15517440, 5.38720621

    dx = (x - x0) * 1e-5
    dy = (y - y0) * 1e-5

    coefs_phi = [
        (0, 1, 3235.65389),
        (2, 0, -32.58297),
        (0, 2, -0.24750),
        (2, 1, -0.84978),
        (0, 3, -0.06550),
        (2, 2, -0.01709),
        (1, 0, -0.00738),
        (4, 0, 0.00530),
        (2, 3, -0.00039),
        (4, 1, 0.00033),
        (1, 1, -0.00012),
    ]
    coefs_lam = [
        (1, 0, 5260.52916),
        (1, 1, 105.94684),
        (1, 2, 2.45656),
        (3, 0, -0.81885),
        (1, 3, 0.05594),
        (3, 1, -0.05607),
        (0, 1, 0.01199),
        (3, 2, -0.00256),
        (1, 4, 0.00128),
        (0, 2, 0.00022),
        (2, 0, -0.00022),
        (5, 0, 0.00026),
    ]

    dphi = sum(c * (dx ** p) * (dy ** q) for p, q, c in coefs_phi)
    dlam = sum(c * (dx ** p) * (dy ** q) for p, q, c in coefs_lam)

    lat = phi0 + dphi / 3600.0
    lon = lam0 + dlam / 3600.0
    return lat, lon


def rd_centroid(ring: list) -> tuple[float, float]:
    """Return (mean_x, mean_y) of a coordinate ring (RD New)."""
    xs = [c[0] for c in ring]
    ys = [c[1] for c in ring]
    return sum(xs) / len(xs), sum(ys) / len(ys)


def twd97_to_wgs84(x: float, y: float) -> tuple[float, float]:
    """Convert TWD97 / TM2 zone 121 (EPSG:3826) easting, northing to (lat, lon).

    Taiwan's national grid: a Transverse Mercator on GRS80 with central
    meridian 121 E, scale 0.9999 and a 250 km false easting.  TWD97 is
    realised on ITRF94, which is WGS84 to well under a metre, so no datum
    shift is applied -- the projection inverse is the whole conversion.  The
    series is the standard one (Snyder 1987, eq. 8-17 to 8-25) and is exact to
    a millimetre across the island.

    Taipei's tree files publish nothing else: `TWD97X`/`TWD97Y` and no lat/lon.
    """
    a = 6378137.0
    f = 1 / 298.257222101
    k0 = 0.9999
    false_easting = 250000.0
    lon0 = math.radians(121.0)

    e2 = 2 * f - f * f
    ep2 = e2 / (1 - e2)
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))

    x = x - false_easting
    m = y / k0
    mu = m / (a * (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256))
    phi1 = (
        mu
        + (3 * e1 / 2 - 27 * e1**3 / 32) * math.sin(2 * mu)
        + (21 * e1**2 / 16 - 55 * e1**4 / 32) * math.sin(4 * mu)
        + (151 * e1**3 / 96) * math.sin(6 * mu)
        + (1097 * e1**4 / 512) * math.sin(8 * mu)
    )
    sin1, cos1, tan1 = math.sin(phi1), math.cos(phi1), math.tan(phi1)
    n1 = a / math.sqrt(1 - e2 * sin1 * sin1)
    t1 = tan1 * tan1
    c1 = ep2 * cos1 * cos1
    r1 = a * (1 - e2) / (1 - e2 * sin1 * sin1) ** 1.5
    d = x / (n1 * k0)

    lat = phi1 - (n1 * tan1 / r1) * (
        d * d / 2
        - (5 + 3 * t1 + 10 * c1 - 4 * c1 * c1 - 9 * ep2) * d**4 / 24
        + (61 + 90 * t1 + 298 * c1 + 45 * t1 * t1 - 252 * ep2 - 3 * c1 * c1) * d**6 / 720
    )
    lon = lon0 + (
        d
        - (1 + 2 * t1 + c1) * d**3 / 6
        + (5 - 2 * c1 + 28 * t1 - 3 * c1 * c1 + 8 * ep2 + 24 * t1 * t1) * d**5 / 120
    ) / cos1
    return math.degrees(lat), math.degrees(lon)


# ---------------------------------------------------------------------------
# Plant date helpers
# ---------------------------------------------------------------------------

def parse_plant_date_year(year) -> date | None:
    """Convert an integer or string year to January 1 of that year.

    Returns None for None, 0, negative values, values > 2100, or
    non-numeric input.
    """
    if year is None:
        return None
    try:
        y = int(year)
    except (ValueError, TypeError):
        return None
    if y <= 0 or y > 2100:
        return None
    return date(y, 1, 1)


# ---------------------------------------------------------------------------
# DBH / dimension conversion helpers
# ---------------------------------------------------------------------------

def circumference_cm_to_dbh_inches(circ_cm) -> float | None:
    """Convert trunk circumference in cm to diameter at breast height in inches.

    DBH = circumference / π, then convert cm → inches (÷ 2.54).
    Returns None for None or zero input.
    """
    if circ_cm is None:
        return None
    try:
        v = float(circ_cm)
    except (ValueError, TypeError):
        return None
    if v == 0:
        return None
    return v / (math.pi * 2.54)


def cm_to_inches(cm) -> float | None:
    """Convert a centimetre value to inches (÷ 2.54).  Returns None for None."""
    if cm is None:
        return None
    try:
        return float(cm) / 2.54
    except (ValueError, TypeError):
        return None


