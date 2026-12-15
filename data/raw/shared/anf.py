"""Luxembourg's national tree layers, from the Administration de la nature et
des forêts (ANF), read for one commune at a time.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.
`../anf_tree_info.py` serves it to the commune models.

Luxembourg's communes publish no tree inventories (searched 2026-12-15:
data.public.lu, the national geoportal's 784 OGC API collections, the
communes' own portals; Luxembourg City's register is the one exception and is
read by `lulux/luxembourg_tree_info.py`).  What the State publishes is two
small national layers of single trees, both CC0 on data.public.lu and served
by the geoportal's OGC API (features.geoportail.lu):

  * **Arbres remarquables** (collection 419, dataset `arbres-remarquables`):
    the 238 trees classed as remarkable by grand-ducal regulation, with
    `nr_id` (the regulation's number, distinct over the layer), `essence`
    (a scientific name, sometimes with its authority, `Quercus robur L.`, or
    a genus, `Tilia sp.`), `interet` (why it is listed) and the commune.
  * **Cormier - Sorbus domestica** (collection 3242, dataset
    `cormier-sorbus-domestica`): "every service tree the ANF knows of in
    Luxembourg", 964 points with `Name` (the survey's tag, `S1`, `W2`;
    distinct over the layer) and `Alter`: `Plantation` (614, a planting of
    the ANF's conservation programme), `AdulterB.` (244, adult),
    `Altbaum` (100, veteran) or `Abgestorbener B.` (6, dead, kept as a
    standing dead tree).

**Why they are a municipal partition and not a NOTABLE_ register.**  A
register (`shared/notable.py`) only lends its name and reasons to a tree an
inventory already holds; ninety of these communes have no inventory to link
into, so each layer's trees are trees in their own right, as Singapore's
heritage register is (`sgsin/singapore_tree_info.py`).  Both are surveys of
individual trees by the agency that manages them, at the point it recorded.
In Luxembourg City, which has an inventory, the remarkable trees are a
NOTABLE_LULUX register instead (`lulux/luxembourg_remarkable_trees.py`), and
this partition is not wired there.

`interet` is not published: `significance` is bound only from a notable
source (tree_dedup.preql), so on a municipal row it would be dropped at the
merge.  The layers carry no trunk, height, crown or planting date.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from datetime import datetime, timezone

import pyarrow as pa

from shared.ingest import (
    CITY_BOUNDS,
    DEAD_SPECIES,
    enforce_tree_schema,
    get_json_with_retry,
    validate_coordinates,
)
from shared.inpa import features

REMARKABLE = "419"
SERVICE_TREES = "3242"
DATASETS = (
    "https://data.public.lu/api/1/datasets/arbres-remarquables/",
    "https://data.public.lu/api/1/datasets/cormier-sorbus-domestica/",
)
SERVICE_TREE = "Sorbus domestica"
DEAD = "abgestorbener b."
AGES = {"plantation", "adulterb.", "altbaum", DEAD}


def data_source_for(code: str) -> str:
    return f"ANF_{code}"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")


def point(feature: dict) -> tuple[float | None, float | None]:
    geometry = feature.get("geometry") or {}
    if geometry.get("type") != "Point":
        return None, None
    lon, lat = geometry["coordinates"][:2]
    return float(lat), float(lon)


def remarkable_rows(found: list[dict]) -> list[dict]:
    rows = []
    for feature in found:
        props = feature.get("properties") or {}
        number = props.get("nr_id")
        if number is None:
            raise RuntimeError("ANF remarkable trees: a row without nr_id")
        lat, lon = point(feature)
        rows.append({
            "tree_id": f"anf-ar-{number}",
            "species": (props.get("essence") or "").strip() or None,
            "latitude": lat,
            "longitude": lon,
        })
    return rows


def service_tree_rows(found: list[dict]) -> list[dict]:
    rows = []
    ages: Counter[str] = Counter()
    for feature in found:
        props = feature.get("properties") or {}
        name = (props.get("Name") or "").strip()
        if not name:
            raise RuntimeError("ANF service trees: a row without Name")
        age = (props.get("Alter") or "").strip().lower()
        if age not in AGES:
            raise RuntimeError(f"ANF service trees: unknown Alter {props.get('Alter')!r}")
        ages[age] += 1
        lat, lon = point(feature)
        rows.append({
            "tree_id": f"anf-cormier-{slug(name)}",
            "species": DEAD_SPECIES if age == DEAD else SERVICE_TREE,
            "latitude": lat,
            "longitude": lon,
        })
    if ages[DEAD]:
        print(f"ANF service trees: {ages[DEAD]} dead, published as {DEAD_SPECIES}", file=sys.stderr)
    return rows


def anf_table(code: str, *, timeout: int = 120) -> pa.Table:
    """The commune's ANF trees: both layers inside its box, clipped to its line."""
    box = CITY_BOUNDS[code]
    rows = remarkable_rows(features(REMARKABLE, box, timeout)) + service_tree_rows(
        features(SERVICE_TREES, box, timeout)
    )
    ids = Counter(r["tree_id"] for r in rows)
    if repeated := [i for i, n in ids.items() if n > 1]:
        raise RuntimeError(f"ANF {code}: ids repeat: {repeated[:5]}")
    table = pa.table({
        "tree_id": pa.array([r["tree_id"] for r in rows], type=pa.string()),
        "city": pa.array([code] * len(rows), type=pa.string()),
        "species": pa.array([r["species"] for r in rows], type=pa.string()),
        "latitude": pa.array([r["latitude"] for r in rows], type=pa.float64()),
        "longitude": pa.array([r["longitude"] for r in rows], type=pa.float64()),
    })
    table = validate_coordinates(table, city=code, city_code=code)
    return enforce_tree_schema(table, city=code, data_source=data_source_for(code))


def modified_at(timeout: int = 60) -> datetime:
    """The newer of the two datasets' `last_update` on data.public.lu.

    The OGC API carries no edit date.  National, not per commune: an edit
    anywhere rebuilds every wired commune, which is ninety small reads."""
    stamps = []
    for url in DATASETS:
        payload = get_json_with_retry(url, timeout=timeout)
        stamp = payload.get("last_update") or payload.get("last_modified")
        if not stamp:
            raise RuntimeError(f"data.public.lu {url}: no last_update")
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        stamps.append(parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc))
    return max(stamps)
