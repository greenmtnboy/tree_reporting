"""Source-declared diameter defaults, after conversion to canonical inches."""

from dataclasses import dataclass
from datetime import date
import math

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
