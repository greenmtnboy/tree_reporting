#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Luxembourg City's remarkable trees: the NOTABLE_LULUX register.

Two registers, both linked into the city's inventory
(`luxembourg_tree_info.py`), never added as trees of their own
(`shared/notable.py`, EXTENDING.md "Notable registers"):

  * **The city's own "Arbres remarquables"** (maps.vdl.lu,
    DYNDATA/CULTURE_LOISIRS/FeatureServer/19): 180 trees the Service Parcs
    singles out on its leisure map, with crown and height.  **No licence is
    stated** (displayed with attribution only, not licensed for reuse, like
    the inventory).  It is a view of the same asset system: 169 of the 180
    carry their inventory tree's GUID in `STRINGGUID`, at the same point
    (median 0 m, at most 4.8 m), so those link by id, as Ballarat's do.  The
    other 11 go through the spatial rule (same genus, within 30 m).
  * **The national register** (ANF "Arbres remarquables", CC0;
    `shared/anf.py`): the 13 trees inside the city classed as remarkable by
    grand-ducal regulation, linked by the spatial rule.  Elsewhere in the
    country those trees are a municipal partition (ANF_{code}), because no
    other commune has an inventory to link into.

A tree both registers name is one row, with both reasons.  Neither register
has names (the city's titles are species), so `tree_name` stays null; the
significance quotes why each lists the tree.  No trunk measure in either.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.anf import REMARKABLE  # noqa: E402
from shared.ingest import CITY_BOUNDS, enforce_tree_schema, validate_coordinates  # noqa: E402
from shared.inpa import features  # noqa: E402
from shared.notable import link_to_inventory, notable_table  # noqa: E402
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402

CITY_LAYER = FeatureLayer(
    "https://maps.vdl.lu/arcgis/rest/services/DYNDATA/CULTURE_LOISIRS/FeatureServer/19",
    timeout=120,
)
CITY_PAGE = "https://maps.vdl.lu/portal/apps/sites/#/topo"
NATIONAL_PAGE = "https://data.public.lu/en/datasets/arbres-remarquables/"
DATA_SOURCE = "NOTABLE_LULUX"
CITY_REASON = "One of the City of Luxembourg's remarkable trees (Service Parcs, \"Arbres remarquables\")."

# `interet` words, as the regulation lists them.
INTERESTS = {
    "paysager": "landscape",
    "dendrologique": "dendrological",
    "historique": "historical",
    "biologique": "biological",
    "morphologique": "morphological",
    "commémoratif": "commemorative",
}


def guid(value) -> str | None:
    text = (value or "").strip().strip("{}").lower()
    return text or None


def national_reason(interet: str | None) -> str:
    words = [w.strip().lower() for w in (interet or "").split("/") if w.strip()]
    known = [INTERESTS[w] for w in words if w in INTERESTS]
    text = "Classed a remarkable tree of the Grand Duchy by grand-ducal regulation"
    if known:
        listed = known[0] if len(known) == 1 else ", ".join(known[:-1]) + " and " + known[-1]
        text += f", for its {listed} interest (intérêt {' / '.join(words)})"
    return text + "."


def city_rows() -> list[dict]:
    rows = []
    for page in iter_features(
        CITY_LAYER, out_fields="OBJECTID,STRINGGUID,BAUMART", return_geometry=True, out_sr=4326,
        order_by="OBJECTID",
    ):
        for feature in page:
            attrs = feature.get("attributes") or {}
            lat, lon = esri_point(feature.get("geometry"))
            key = guid(attrs.get("STRINGGUID")) or f"oid-{attrs['OBJECTID']}"
            rows.append({
                "tree_id": f"vdl-ar-{key}",
                "guid": guid(attrs.get("STRINGGUID")),
                "species": (attrs.get("BAUMART") or "").strip() or None,
                "tree_name": None,
                "latitude": lat,
                "longitude": lon,
                "dbh_in": None,
                "significance": CITY_REASON,
                "significance_source": CITY_PAGE,
            })
    if not rows:
        raise RuntimeError("Luxembourg City remarkable trees: the layer answered no rows")
    return rows


def national_rows() -> list[dict]:
    rows = []
    for feature in features(REMARKABLE, CITY_BOUNDS["LULUX"]):
        props = feature.get("properties") or {}
        lon, lat = feature["geometry"]["coordinates"][:2]
        rows.append({
            "tree_id": f"anf-ar-{props['nr_id']}",
            "species": (props.get("essence") or "").strip() or None,
            "tree_name": None,
            "latitude": float(lat),
            "longitude": float(lon),
            "dbh_in": None,
            "significance": national_reason(props.get("interet")),
            "significance_source": NATIONAL_PAGE,
        })
    return rows


def city_links(rows: list[dict], inventory: pa.Table) -> list[str | None]:
    """By GUID where the inventory holds it; the rest by the spatial rule."""
    held = set(inventory.column("tree_id").to_pylist())
    links: list[str | None] = [
        f"vdl-{r['guid']}" if r["guid"] and f"vdl-{r['guid']}" in held else None for r in rows
    ]
    by_id = sum(1 for l in links if l)
    rest = [i for i, l in enumerate(links) if l is None]
    taken = {l for l in links if l}
    spatial = link_to_inventory(
        [rows[i] for i in rest],
        inventory.filter(pc.invert(pc.is_in(inventory.column("tree_id"), pa.array(sorted(taken), type=pa.string())))),
        label="Luxembourg City remarkable trees (no GUID match)",
    )
    for i, link in zip(rest, spatial):
        links[i] = link
    print(f"Luxembourg City remarkable trees: {by_id} of {len(rows)} linked by GUID", file=sys.stderr)
    return links


def build(city: list[dict], national: list[dict], inventory: pa.Table) -> pa.Table:
    links = city_links(city, inventory)
    national = [r for r in national if r["latitude"] is not None]
    national_links = link_to_inventory(national, inventory, label="National remarkable trees in Luxembourg City")
    owner = {link: i for i, link in enumerate(links) if link}
    rows, row_links = list(city), list(links)
    merged = 0
    for row, link in zip(national, national_links):
        if link and link in owner:
            # Both registers name this tree: one row, both reasons.
            target = rows[owner[link]]
            target["significance"] = f"{row['significance']} {target['significance']}"
            target["significance_source"] = row["significance_source"]
            merged += 1
        else:
            rows.append(row)
            row_links.append(link)
    if merged:
        print(f"National remarkable trees: {merged} are also on the city's list, merged", file=sys.stderr)
    table = notable_table(rows, row_links, city="LULUX")
    table = validate_coordinates(table, city="Luxembourg City", city_code="LULUX")
    return enforce_tree_schema(table, city="Luxembourg City", data_source=DATA_SOURCE, proper_names=True)


def luxembourg_remarkable_trees() -> pa.Table:
    sys.path.insert(0, str(Path(__file__).parent))
    from luxembourg_tree_info import load_register  # noqa: E402

    return build(city_rows(), national_rows(), load_register())


if __name__ == "__main__":
    raise SystemExit(run(luxembourg_remarkable_trees))
