"""When a city's derived tables' inputs last published.

A city's `derived-{code}` job (city_derived.preql) builds its predictions and
browser projection from three kinds of published object: the city's own tree
parquet, the species enrichment table and the four fit tables. The city's
parquet and the fits count from their `Last-Modified`, so the job rebuilds when
either moves, and not when another city does.

The enrichment table is one file for every city, and the core chain rewrites it
on most days for a handful of species some city added. Its `Last-Modified` would
rebuild all of the cities every day, so it counts in two parts:

  * at once, the newest `enriched_at` among the species this city grows: a
    species enriched, or edited by hand, reaches the cities that have it on
    their next tick;
  * by week, the object's `Last-Modified` (`settled_by_week`): what changes
    without moving `enriched_at` (a photo backfill, a load-time normalisation)
    reaches every city from the following Monday.

Object publication time rather than a column inside the objects, for the reason
`city_parquet_probe.py` gives: a rebuild that changes the shape and not the
data watermark still republishes the object, and this notices. Every HEAD
carries a cache-buster (the bucket serves `Cache-Control: max-age=3600`).

Every city's probe is the one script `raw/derived_probe.py`, called with the
city's code (``file `../derived_probe.py`('USBEL')``); a missing object or
a transport failure degrades to the epoch through `UpstreamUnavailable`, and the
city sits the tick out.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import pyarrow as pa
import requests

from shared.ingest import UpstreamUnavailable, freshness_table

DATA_VERSION = "2"
TREES_BASE_URL = "https://storage.googleapis.com/trilogy_public_models/duckdb/trees"
FIT_TABLES = ("age_genus_fits", "age_class_fits", "height_genus_fits", "height_class_fits")


def published_at(label: str, url: str) -> datetime:
    """The object's Last-Modified, read with a cache-buster."""
    try:
        response = requests.head(f"{url}?cb={int(time.time())}", timeout=30, allow_redirects=True)
    except requests.RequestException as err:
        raise UpstreamUnavailable(f"Failed to HEAD the {label} parquet: {err}") from err
    if response.status_code >= 400:
        raise UpstreamUnavailable(f"HEAD {url} returned HTTP {response.status_code}")
    header = response.headers.get("Last-Modified")
    if not header:
        # Not availability: GCS always sends this, so its absence means the
        # URL is not the object we think it is.
        raise RuntimeError(f"the {label} parquet has no Last-Modified")
    return parsedate_to_datetime(header).astimezone(timezone.utc)


def city_inputs(city_code: str) -> dict[str, str]:
    """Every object a city's derived tables read, by label."""
    return {
        "city": f"{TREES_BASE_URL}/{city_code.lower()}_tree_info_v{DATA_VERSION}.parquet",
        "enrichment": f"{TREES_BASE_URL}/tree_enrichment_v{DATA_VERSION}.parquet",
        **{name: f"{TREES_BASE_URL}/{name}_v{DATA_VERSION}.parquet" for name in FIT_TABLES},
    }


def week_of(moment: datetime) -> datetime:
    """Midnight UTC on the Monday of the moment's week."""
    day = moment.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return day - timedelta(days=day.weekday())


def settled_by_week(published: datetime, now: datetime) -> datetime:
    """*published*, held at this week's Monday while it is newer than that.

    A file rewritten daily moves this once a week. One rewritten midweek and
    then left alone still counts, at its own time, from the next Monday; a
    plain floor to the week would lose it.
    """
    return min(published, week_of(now))


def newest_species_enrichment(enrichment: str, trees: str) -> datetime | None:
    """The newest `enriched_at` among the species *trees* holds; None if it has none."""
    # Here, not at the top: the tile scripts import this module for its constants.
    import duckdb

    try:
        with duckdb.connect() as conn:
            # Epoch microseconds: a timestamptz fetch needs pytz.
            (newest,) = conn.execute(
                "SELECT epoch_us(max(enriched_at)) FROM read_parquet(?)"
                " WHERE species IN (SELECT species FROM read_parquet(?))",
                [enrichment, trees],
            ).fetchone()
    except (duckdb.IOException, duckdb.HTTPException) as err:
        raise UpstreamUnavailable(f"Failed to read the enrichment of {trees}: {err}") from err
    return None if newest is None else datetime.fromtimestamp(0, timezone.utc) + timedelta(microseconds=newest)


def newest_input_publication(city_code: str) -> datetime:
    urls = city_inputs(city_code)
    moments = {label: published_at(label, url) for label, url in urls.items()}
    moments["enrichment"] = settled_by_week(moments["enrichment"], datetime.now(timezone.utc))
    buster = f"?cb={int(time.time())}"
    species = newest_species_enrichment(urls["enrichment"] + buster, urls["city"] + buster)
    return max([*moments.values(), *([species] if species else [])])


def derived_freshness(city_code: str) -> pa.Table:
    return freshness_table(city_code, lambda: newest_input_publication(city_code), label=f"{city_code} derived inputs")


def band_freshness(city_code: str, bands: int) -> pa.Table:
    """The newest of a banded city's band parquets (tools/sync_bands.py)."""
    urls = {f"band {n}": f"{TREES_BASE_URL}/{city_code.lower()}_tree_info_band{n}_v{DATA_VERSION}.parquet"
            for n in range(1, bands + 1)}
    return freshness_table(city_code, lambda: max(published_at(label, url) for label, url in urls.items()),
                           label=f"{city_code} bands")
