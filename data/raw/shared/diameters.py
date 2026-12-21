"""Source-declared diameter defaults, after conversion to canonical inches."""

from dataclasses import dataclass
from datetime import date
import math
import re

import pyarrow as pa
import pyarrow.compute as pc


@dataclass(frozen=True)
class DbhFloorPolicy:
    """A documented source floor that is unreliable on older plantings.

    This is an ingest policy, not a growth model: a small diameter and an old
    planting date alone do not establish that a measurement is wrong. Cities
    opt in only when their source is known to stamp or clamp this value.
    """

    floor_inches: float
    min_age_years: int = 10

    def __post_init__(self) -> None:
        if (isinstance(self.floor_inches, bool)
                or not math.isfinite(self.floor_inches) or self.floor_inches <= 0):
            raise ValueError("DBH floor must be positive finite inches")
        if (isinstance(self.min_age_years, bool)
                or not isinstance(self.min_age_years, int) or self.min_age_years <= 0):
            raise ValueError("DBH floor minimum age must be a positive integer")


def clear_aged_dbh_floor(
    table: pa.Table,
    policy: DbhFloorPolicy,
    *,
    dbh_column: str,
    date_column: str,
    as_of: date,
) -> tuple[pa.Table, int]:
    """Null exact floor values on old plantings; retain rows, dates and other DBH.

    The caller supplies canonical types and already-sanitized planting dates.
    Missing dates/diameters and absent optional columns cannot trigger the rule.
    Arrow expressions work independently of page size and city field names.
    """
    if dbh_column not in table.column_names or date_column not in table.column_names:
        return table, 0
    if policy.min_age_years >= as_of.year:
        return table, 0
    try:
        cutoff = as_of.replace(year=as_of.year - policy.min_age_years)
    except ValueError:  # February 29 in a non-leap cutoff year.
        cutoff = as_of.replace(year=as_of.year - policy.min_age_years, day=28)
    dbh = table.column(dbh_column)
    stale = pc.fill_null(pc.and_(
        pc.equal(dbh, policy.floor_inches),
        pc.less_equal(table.column(date_column), pa.scalar(cutoff, type=pa.date32())),
    ), False)
    count = pc.sum(pc.cast(stale, pa.int64())).as_py() or 0
    if not count:
        return table, 0
    return table.set_column(
        table.schema.get_field_index(dbh_column), dbh_column,
        pc.if_else(stale, pa.scalar(None, type=pa.float64()), dbh),
    ), count


# The widest trunk each taxon is published with, in inches.  Above it a
# diameter is a keying error -- a dropped decimal point (Strasbourg's 23 m
# Norway maple at 453 cm, its crown 11 m), a digit too many (Hamburg's 1,488 cm
# circumference on a maple planted in 1973), a source's "not measured" code
# (Charlotte's 99, Calgary's 200 cm) -- and it is nulled, as the global 5 m
# ceiling nulls the ones past any tree.  The global ceiling cannot catch them:
# they sit just under it, and a single sorted list (the species pages' "largest
# recorded trees") puts every one of them at the top.
#
# Each figure is meant to be the largest single trunk the champion registers
# record for the taxon (American Forests, the Tree Register of Britain and
# Ireland, monumentaltrees.com), with about a quarter again for margin, rounded
# generously.  The first figures are an estimate of those records, not a
# citation of them; before lowering one, find the register entry.  It is a
# ceiling on a trunk, not on a tree: a multi-stem tree an inventory records as
# the sum of its stems is past it, and that sum is not a diameter either.
# Calibrated on December 21, 2026 against every published inventory: of 18.8M
# measured rows, 761 are over a ceiling, among them the five Norway maples
# above 170 in, and most of the rest are three sources' placeholder values.
#
# A taxon is absent on purpose when its record trunks pass 150 in or the genus
# spans trees too different to share one figure: oaks, planes, poplars,
# willows, figs, eucalypts, the big conifers, cedars, yews, ginkgo, zelkova,
# camphor, olive.  Those keep only the global ceiling.  A species entry wins
# over its genus's; a genus entry covers every species in it and the bare genus
# ("Acer").  Keys are the published scientific names (`enforce_tree_schema`
# normalises them before this runs).
GENUS_DBH_MAX_INCHES: dict[str, float] = {
    # Small trees and large shrubs.
    "Amelanchier": 40,
    "Syringa": 40,
    "Cercis": 50,
    "Cornus": 50,
    "Lagerstroemia": 50,
    "Ostrya": 50,
    "Crataegus": 60,
    "Ilex": 60,
    "Koelreuteria": 60,
    "Ligustrum": 60,
    "Gymnocladus": 70,
    "Sorbus": 70,
    "Corylus": 80,
    "Malus": 80,
    "Pyrus": 80,
    # Palms: a trunk that does not thicken after it forms.
    "Syagrus": 40,
    "Sabal": 50,
    "Washingtonia": 60,
    "Phoenix": 70,
    # Broadleaf trees.
    "Betula": 90,
    "Gleditsia": 100,
    "Jacaranda": 100,
    "Magnolia": 100,
    "Melia": 100,
    "Nyssa": 100,
    "Alnus": 110,
    "Carpinus": 110,
    "Catalpa": 110,
    "Liquidambar": 110,
    "Robinia": 110,
    "Aesculus": 120,
    "Carya": 120,
    "Larix": 120,
    "Morus": 130,
    "Acer": 140,
    "Celtis": 140,
    "Fraxinus": 140,
    "Lophostemon": 140,
    "Melaleuca": 140,
    "Prunus": 140,
    "Fagus": 150,
    "Juglans": 150,
    "Liriodendron": 150,
    "Styphnolobium": 150,
    "Ulmus": 150,
    "Tilia": 170,
}

# Species far from their genus's figure.  The maples are the reason this table
# is per species: a bigleaf maple (Acer macrophyllum, the Pacific Northwest)
# grows a trunk twice a Norway maple's.
SPECIES_DBH_MAX_INCHES: dict[str, float] = {
    "Acer ginnala": 40,
    "Acer griseum": 40,
    "Acer tataricum": 40,
    "Acer palmatum": 60,
    "Acer buergerianum": 70,
    "Acer campestre": 80,
    "Acer negundo": 90,
    "Acer platanoides": 100,
    "Acer rubrum": 110,
    "Acer saccharum": 110,
    "Acer pseudoplatanus": 130,
    "Acer saccharinum": 130,
    "Acer macrophyllum": 180,
    "Pyrus calleryana": 50,
}


def species_dbh_max_inches(species: str | None) -> float | None:
    """The trunk ceiling for a published species name, or None for none."""
    if not species:
        return None
    if species in SPECIES_DBH_MAX_INCHES:
        return SPECIES_DBH_MAX_INCHES[species]
    return GENUS_DBH_MAX_INCHES.get(species.split(" ", 1)[0])


def clear_over_species_ceiling(
    table: pa.Table, *, dbh_column: str, species_column: str
) -> tuple[pa.Table, int]:
    """Null diameters wider than their species' ceiling; keep the rows.

    Each distinct species is looked up once (an inventory repeats a few hundred
    names across a million rows), then the ceiling is one column compared
    against the diameters.
    """
    if dbh_column not in table.column_names or species_column not in table.column_names:
        return table, 0
    species = table.column(species_column)
    names = pc.unique(species).to_pylist()
    ceilings = [species_dbh_max_inches(name) for name in names]
    if all(c is None for c in ceilings):
        return table, 0
    index = pc.index_in(species, value_set=pa.array(names, type=species.type))
    ceiling = pc.take(pa.array(ceilings, type=pa.float64()), index)
    dbh = table.column(dbh_column)
    over = pc.fill_null(pc.greater(dbh, ceiling), False)
    count = pc.sum(pc.cast(over, pa.int64())).as_py() or 0
    if not count:
        return table, 0
    return table.set_column(
        table.schema.get_field_index(dbh_column), dbh_column,
        pc.if_else(over, pa.scalar(None, type=pa.float64()), dbh),
    ), count


# --- Multi-stem trees ---------------------------------------------------------
#
# A tree with several stems at breast height publishes one diameter: that of
# the single trunk with the same cross-section, the square root of the sum of
# the stems' squares (ISA's rule, and the one Barrie, Lisbon and MIT already
# applied).  It is the right input for a crown, which tracks the wood feeding
# it, and `stem_count` says how many stems it stands for, so a height -- set
# by each stem, not by their total -- can be read from one stem
# (tree_predictions.preql).
#
# Inventories write a multi-stem tree four ways, and which one is never in a
# portal's metadata; docs/MULTI_STEM.md has the within-species test that tells
# them apart and each source's reading.  From a stem count:
#
#   the stems' sum            / sqrt(n)    within 2% (Baton Rouge's 51k trees with
#   the stems' mean           * sqrt(n)    every stem, Arlington, Marysville)
#   the largest stem          * LARGEST_STEM_FACTOR[n]   within 10-15%
#
# A clump's stems are near one size, which is why the first two are close and
# the third is not: the largest stem says little about the others.

# A count past this is a hedge, a coppice or a keying slip (Sioux Falls
# records 90 trunks), not a tree's stems, and is published as no count.
STEM_COUNT_MAX = 20

# The combined diameter over the largest stem's, by stem count (5 for five or
# more): the median over Baton Rouge's multi-stem trees, 2026-12-21.
LARGEST_STEM_FACTOR = {2: 1.28, 3: 1.51, 4: 1.68, 5: 1.94}


def combined_diameter(stems) -> float | None:
    """One trunk's diameter with the stems' cross-section; None for no stem."""
    values = [float(s) for s in stems if s is not None and float(s) > 0]
    if not values:
        return None
    return math.sqrt(sum(v * v for v in values))


def _countable(n) -> bool:
    return n is not None and 2 <= n <= STEM_COUNT_MAX


def combined_from_sum(total: float | None, n: int | None) -> float | None:
    """The combined diameter from the stems' summed diameters and their count."""
    if total is None or not _countable(n):
        return total
    return total / math.sqrt(n)


def combined_from_mean(mean: float | None, n: int | None) -> float | None:
    """The combined diameter from the stems' mean diameter and their count."""
    if mean is None or not _countable(n):
        return mean
    return mean * math.sqrt(n)


def combined_from_largest(largest: float | None, n: int | None) -> float | None:
    """The combined diameter from the largest stem's and the stem count."""
    if largest is None or not _countable(n):
        return largest
    return largest * LARGEST_STEM_FACTOR[min(n, 5)]


_SINGLE = {"1", "single", "single trunk", "single stem", "no", "n", "non", "false", "0"}
_MULTI = {"multi", "multiple", "multiple trunks", "multiple stems", "multi-stem", "yes", "y", "o",
          "oui", "true"}
_AT_LEAST = re.compile(r"^\s*>\s*(\d+)\s*$")


def stem_count(value, *, zero_is_single: bool = False) -> int | None:
    """A source's stem field as a count: its number, 1 for "single", and 2 --
    a lower bound -- for a bare "multiple".  `>5` is 6.  Zero, a negative, a
    count past STEM_COUNT_MAX and anything unreadable are no count; a flag
    whose "no" is 0 passes `zero_is_single`.
    """
    if value is None or isinstance(value, bool):
        return None if value is None else (2 if value else 1)
    if isinstance(value, (int, float)):
        if math.isnan(value):
            return None
        n = int(value)
        if n == 0 and zero_is_single:
            return 1
        return n if 1 <= n <= STEM_COUNT_MAX else None
    text = str(value).strip().lower()
    if not text:
        return None
    match = _AT_LEAST.match(text)
    if match:
        n = int(match.group(1)) + 1
        return n if n <= STEM_COUNT_MAX else None
    if text == "0" and not zero_is_single:
        return None
    if text in _SINGLE:
        return 1
    if text in _MULTI:
        return 2
    try:
        return stem_count(float(text), zero_is_single=zero_is_single)
    except ValueError:
        return None
