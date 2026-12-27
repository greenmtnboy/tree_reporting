#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
#
# [tool.trilogy]
# contract = 2
# ///
"""Freshness probes for landmark registers published on a common platform.

One source per platform, chosen by the address's `#name`; the city's code and
the register's address are its arguments:

    file `../landmarks_probe.py#arcgis_edit`('AUPER', 'https://.../FeatureServer/1');

Each call is its own source to Trilogy (its own watermark), however many cities
share this file. A register no platform here describes (several sources
combined, a hand-rolled request) keeps a probe of its own beside its model.

Every source answers through `freshness_table`, so a dead portal degrades to the
epoch and the city sits the tick out, while a payload that changed shape fails.

    nrhp                CODE                      the National Register inside the city's box
    nrhp_osm            CODE                      the same, else the staged OpenStreetMap sites' publication time
    arcgis_edit         CODE URL [URL...]         the newest editingInfo over the layers
    arcgis_field_max    CODE URL FIELD            the newest value of an edit-date column
    arcgis_hub          CODE HUB_HOST URL         the Hub catalogue's stamp for the layer
    ckan                CODE DOMAIN ID [ID...]    the newest data stamp over the resources
    socrata             CODE DOMAIN DATASET       the dataset's rowsUpdatedAt
    wfs_max_property    CODE BASE TYPE PROPERTY   the newest value of a WFS property
    register            CODE REGISTER             the newest stamp in a staged national register
    rce                 CODE                      the newest rijksmonument inside the city's box (NL)
    inpa                CODE                      when the protected-buildings register last changed (LU, national)
    rvr                 CODE                      the newest entry among the town's Ruhr-listed monuments (DE)
    erfgoed             CODE MUNICIPALITY         the newest designation in the Flemish municipality
    http_last_modified  CODE URL                  one HEAD's Last-Modified
    staging             CODE OBJECT               a staged parquet's publication time
    reviewed            CODE YYYY-MM-DD           a constant: the day a person last checked

`timeout := N` sets the request budget where the platform takes one.
"""

import sys
from collections.abc import Callable
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent))
from shared.ingest import freshness_table, head_with_retry, staging_modified_at  # noqa: E402
from shared.nrhp import national_register_modified_at  # noqa: E402
from shared.onroerend_erfgoed import register_modified_at as erfgoed_modified_at  # noqa: E402
from shared.inpa import register_modified_at  # noqa: E402
from shared.registers import register_updated_at  # noqa: E402
from shared.rce import rijksmonumenten_modified_at  # noqa: E402
from shared.rvr_monuments import register_modified_at as rvr_modified_at  # noqa: E402
from shared.platforms.arcgis import FeatureLayer, field_max, hub_last_modified, layer_last_edit  # noqa: E402
from shared.platforms.ckan import CkanResource, data_last_modified  # noqa: E402
from shared.platforms.socrata import SocrataDataset, rows_updated_at  # noqa: E402
from shared.platforms.wfs import WfsLayer, wfs_max_property  # noqa: E402

DEFAULT_TIMEOUT = 120


def split_args(args: tuple[str, ...]) -> tuple[str, list[str], int]:
    """(city code, positional arguments, timeout) from `CODE ... [--timeout N]`."""
    positional, timeout, rest = [], DEFAULT_TIMEOUT, list(args)
    while rest:
        token = rest.pop(0)
        if token == "--timeout":
            timeout = int(rest.pop(0))
        elif token.startswith("--"):
            raise ValueError(f"unknown option {token}")
        else:
            positional.append(token)
    if not positional:
        raise ValueError("the city code is the first argument")
    return positional[0], positional[1:], timeout


def probe(fetch: Callable[[str, list[str], int], datetime]) -> Callable[[tuple[str, ...]], pa.Table]:
    def source(args: tuple[str, ...]) -> pa.Table:
        code, rest, timeout = split_args(args)
        return freshness_table(code, lambda: fetch(code, rest, timeout), label=f"{code} landmarks")

    return source


def http_last_modified(url: str, timeout: int) -> datetime:
    header = head_with_retry(url, timeout=timeout).headers.get("Last-Modified")
    if not header:
        # Not availability: the hosts wired here always send one, so its
        # absence means the URL is not the object we think it is.
        raise RuntimeError(f"no Last-Modified header on {url}")
    return parsedate_to_datetime(header).astimezone(timezone.utc)


def reviewed(day: str) -> datetime:
    return datetime.combine(date.fromisoformat(day), datetime.min.time(), tzinfo=timezone.utc)


SOURCES = {
    "nrhp": probe(lambda code, _, __: national_register_modified_at(code, code)),
    "nrhp_osm": probe(lambda code, _, __: national_register_modified_at(code, code, osm_fallback=True)),
    "arcgis_edit": probe(lambda _, urls, t: max(layer_last_edit(FeatureLayer(u, timeout=t)) for u in urls)),
    "arcgis_field_max": probe(lambda _, a, t: field_max(FeatureLayer(a[0], timeout=t), a[1])),
    "arcgis_hub": probe(lambda _, a, t: hub_last_modified(a[0], a[1], timeout=t)),
    "ckan": probe(lambda _, a, t: max(data_last_modified(CkanResource(a[0], r, timeout=t)) for r in a[1:])),
    "socrata": probe(lambda _, a, t: rows_updated_at(SocrataDataset(a[0], a[1], timeout=t))),
    "register": probe(lambda _, a, __: register_updated_at(a[0])),
    "rce": probe(lambda code, _, __: rijksmonumenten_modified_at(code)),
    "inpa": probe(lambda _, __, ___: register_modified_at()),
    "rvr": probe(lambda code, _, t: rvr_modified_at(code, t)),
    "erfgoed": probe(lambda _, a, __: erfgoed_modified_at(a[0])),
    "wfs_max_property": probe(lambda _, a, t: wfs_max_property(WfsLayer(a[0], a[1], timeout=t), a[2])),
    "http_last_modified": probe(lambda _, a, t: http_last_modified(a[0], t)),
    "staging": probe(lambda _, a, __: staging_modified_at(a[0])),
    "reviewed": probe(lambda _, a, __: reviewed(a[0])),
}


if __name__ == "__main__":
    raise SystemExit(run(SOURCES))
