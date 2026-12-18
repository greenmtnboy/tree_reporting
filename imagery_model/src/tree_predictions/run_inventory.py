"""A bulk run's imagery inventory: the source scenes behind each mosaic it
predicted on, where they are, when they were flown and at what resolution.

Every staged prediction row carries ``run_id`` and ``imagery_version``
(``naip2023-ff2b27356cca``: the provider, the year, and a digest of the scene
ids the tile's mosaic was read from; ``tile_bundle_export.imagery_version``).
The digest cannot be read back into scenes, so the run publishes them itself:
one row per ``(run_id, imagery_version)`` it covered, written next to the run
(``<out>/imagery_inventory.parquet``) and uploaded by ``bulk_predict upload``
*before* the run's world tiles, so no staged row is ever published without
its inventory. ``data/world/publish_aerial_coverage.py`` joins the inventories
of every run to the staged tiles on that key (docs/AERIAL_COVERAGE.md).

A tile record written since this module exists keeps its mosaic's sources
(``imagery.sources`` in ``bulk_predict.tile_record``). An older record has only the
version, so ``inventory --recover`` finds the scenes again: from the local
window cache's manifests when they are there, else by searching the
provider's catalog over the tile and keeping the set of scenes whose digest
is the version's. A version neither finds is left out and reported.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

INVENTORY_NAME = "imagery_inventory.parquet"
#: Under the staging prefix ``bulk_predict upload`` writes to; the coverage job lists it.
INVENTORY_PREFIX = "imagery_inventory"
NAIP_STAC_SEARCH = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
#: Every plan before ``resolutionM`` was recorded: 512-pixel chips (153.6 m at 30 cm).
LEGACY_CHIP_PIXELS = 512
#: The most scenes a recovered mosaic is searched for (a tile at a quarter-quad corner meets four).
MAX_RECOVERED_SOURCES = 6

#: What each provider is, for a reader who never saw the run.
PROVIDERS: dict[str, dict[str, Any]] = {
    "naip": {
        "attribution": "USDA Farm Production and Conservation Business Center, National Agriculture Imagery Program",
        "licence": "Public domain",
    },
    "pdok": {
        "attribution": "Beeldmateriaal Nederland / Het Waterschapshuis; PDOK",
        "licence": "CC BY 4.0",
        "resolution_m": 0.25,
    },
}

#: Scenes from outside the version's catalog: tiles whose catalog imagery was
#: bad and were replaced by hand in the window cache, the manifest keeping the
#: version's provider (``naip2023-...``) while the pixels are another's. A row
#: names the provider of its scenes, never only its version's.
KNOWN_SOURCES: dict[str, dict[str, Any]] = {
    # DC's NAIP 2023 white fill, replaced with DC GIS Ortho 2023
    # (imagery.dcgis.dc.gov Ortho/Ortho_2023 ImageServer: 8 cm, EPSG:26985);
    # the May 2023 northwest splice is the same product (licence and credit
    # as its replacement manifests record them).
    **{item: {
        "provider": "dcgis",
        "resolution_m": 0.08,
        "attribution": "District of Columbia Office of the Chief Technology Officer: DC GIS Ortho 2023",
        "licence": "CC BY 4.0",
    } for item in ("dcgis-ortho-2023", "dcgis-ortho-2023-may-splice")},
}

# st_m_qqqqqqq_qq_zz_RRR_YYYYMMDD[_YYYYMMDD]: RRR is the ground sample distance in cm.
_NAIP_ID = re.compile(r"_(\d{3})_(\d{8})(?:_\d{8})?$")
_VERSION = re.compile(r"^([a-z]+)(\d{4})?-([0-9a-f]{12})$")


@dataclass(frozen=True)
class Source:
    """One scene a mosaic was read from."""

    item_id: str
    acquired: str  # ISO date
    resolution_m: float | None


def version_digest(item_ids: Iterable[str]) -> str:
    """The digest ``tile_bundle_export.imagery_version`` puts in a version, from scene ids."""
    return hashlib.sha256("\n".join(sorted(str(i) for i in item_ids)).encode("utf-8")).hexdigest()[:12]


def parse_version(version: str) -> tuple[str, int | None, str]:
    """``naip2023-ff2b27356cca`` -> ``("naip", 2023, "ff2b27356cca")``."""
    match = _VERSION.match(str(version))
    if not match:
        raise ValueError(f"imagery version {version!r} is not <provider><year>-<12 hex digits>")
    return match.group(1), int(match.group(2)) if match.group(2) else None, match.group(3)


def naip_resolution_m(item_id: str) -> float | None:
    """A NAIP scene's ground sample distance from its id (``..._030_20230707_...`` -> 0.3)."""
    match = _NAIP_ID.search(item_id)
    return int(match.group(1)) / 100.0 if match else None


def source_provider(provider: str, item_id: str) -> str:
    """Who a scene is from: its own entry in KNOWN_SOURCES, else the version's provider."""
    return KNOWN_SOURCES.get(item_id, {}).get("provider", provider)


def source_resolution_m(provider: str, item_id: str, catalog: dict[str, Any] | None = None) -> float | None:
    if item_id in KNOWN_SOURCES:
        return KNOWN_SOURCES[item_id]["resolution_m"]
    if provider == "naip":
        return naip_resolution_m(item_id)
    if catalog and catalog.get("resolution_m"):
        return float(catalog["resolution_m"])
    return PROVIDERS.get(provider, {}).get("resolution_m")


# ---------------------------------------------------------------------------
# Finding a version's scenes
# ---------------------------------------------------------------------------


def match_sources(digest: str, candidates: list[Source], max_sources: int = MAX_RECOVERED_SOURCES) -> list[Source] | None:
    """The subset of *candidates* whose ids digest to *digest*, smallest first, or None."""
    unique = list({c.item_id: c for c in candidates}.values())
    for size in range(1, min(len(unique), max_sources) + 1):
        for subset in itertools.combinations(unique, size):
            if version_digest(s.item_id for s in subset) == digest:
                return sorted(subset, key=lambda s: s.item_id)
    return None


def cached_sources(cache_root: Path) -> dict[str, list[Source]]:
    """``{imagery_version: sources}`` from the window cache's mosaic manifests
    (``artifacts/point-tiles/<cache version>/<provider><year>/*.manifest.json``)."""
    found: dict[str, list[Source]] = {}
    for path in cache_root.glob("*/*/*.manifest.json"):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        sources = manifest.get("sources") or []
        if not sources:
            continue
        provider = str(manifest.get("collection") or "naip").lower()
        ids = [str(s["item_id"]) for s in sources]
        version = f"{provider}{manifest.get('year')}-{version_digest(ids)}"
        found.setdefault(version, [
            Source(str(s["item_id"]), str(s.get("acquisition_datetime") or "")[:10],
                   source_resolution_m(provider, str(s["item_id"]))) for s in sources
        ])
    return found


def naip_search(bounds: dict[str, float], year: int | None) -> list[Source]:
    """NAIP scenes meeting a lon/lat box in *year*, from the Planetary Computer catalog."""
    body: dict[str, Any] = {
        "collections": ["naip"],
        "bbox": [bounds["west"], bounds["south"], bounds["east"], bounds["north"]],
        "limit": 100,
    }
    if year:
        body["datetime"] = f"{year}-01-01T00:00:00Z/{year}-12-31T23:59:59Z"
    request = urllib.request.Request(NAIP_STAC_SEARCH, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=120) as response:
        features = json.load(response)["features"]
    return [
        Source(f["id"], str(f["properties"].get("datetime") or "")[:10],
               float(f["properties"]["gsd"]) if f["properties"].get("gsd") else naip_resolution_m(f["id"]))
        for f in features
    ]


def catalog_search(catalog: dict[str, Any]) -> Callable[[tuple[float, float, float, float]], list[Source]]:
    """Scenes of a local catalog (``pdok_sheets``) meeting a box in the catalog's own CRS."""
    provider = str(catalog["collection"]).lower()

    def search(box: tuple[float, float, float, float]) -> list[Source]:
        west, south, east, north = box
        return [
            Source(str(item["id"]), str(item.get("datetime") or "")[:10],
                   source_resolution_m(provider, str(item["id"]), catalog))
            for item in catalog["items"]
            if item["bbox"][0] < east and item["bbox"][2] > west and item["bbox"][1] < north and item["bbox"][3] > south
        ]

    return search


# ---------------------------------------------------------------------------
# The inventory
# ---------------------------------------------------------------------------


def record_sources(record: dict[str, Any], provider: str, catalog: dict[str, Any] | None) -> list[Source] | None:
    """The sources a tile record kept (``bulk_predict.tile_record``'s ``imagery``), or None."""
    sources = (record.get("imagery") or {}).get("sources")
    if not sources:
        return None
    return [Source(str(s["item_id"]), str(s.get("acquisition_datetime") or "")[:10],
                   source_resolution_m(provider, str(s["item_id"]), catalog)) for s in sources]


def plan_resolution_m(plan: dict[str, Any]) -> float:
    if plan.get("resolutionM"):
        return float(plan["resolutionM"])
    return float(plan["tileM"]) / LEGACY_CHIP_PIXELS


def local_catalog_payload(plan: dict[str, Any]) -> dict[str, Any] | None:
    imagery = str(plan.get("imagery") or "")
    if not imagery.startswith("local:"):
        return None
    path = Path(imagery.removeprefix("local:"))
    if not path.exists():
        raise SystemExit(f"the plan's imagery catalog {path} is not on this machine; "
                         "copy it there (pdok_sheets writes it) to inventory the run")
    return json.loads(path.read_text(encoding="utf-8"))


def run_versions(out: Path) -> tuple[dict[str, Any], dict[tuple[str, str], dict[str, Any]]]:
    """The run's plan, and per ``(run_id, imagery_version)`` the plan tiles it
    covered and a record of one of them. Only the tiles ``assemble`` recorded
    as covered, when it has (``coverage.json``): the ground the run published."""
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    covered = None
    if (out / "coverage.json").exists():
        tiles = json.loads((out / "coverage.json").read_text(encoding="utf-8")).get("tiles")
        covered = {tuple(t) for t in tiles} if tiles is not None else None
    paths = []
    for path in sorted((out / "tiles").glob("*.json")):
        i, _, j = path.stem.partition("_")
        if j and (covered is None or (int(i), int(j)) in covered):
            paths.append(((int(i), int(j)), path))

    def read(item: tuple[tuple[int, int], Path]) -> tuple[tuple[int, int], dict[str, Any]]:
        record = json.loads(item[1].read_text(encoding="utf-8"))
        record.get("predictionLayer", {}).pop("predictions", None)
        return item[0], record

    versions: dict[tuple[str, str], dict[str, Any]] = {}
    # Reading tens of thousands of records is file opens, not parsing: in parallel.
    with ThreadPoolExecutor(max_workers=16) as pool:
        records = list(pool.map(read, paths))
    for (i, j), record in records:
        if record.get("status") != "ok" or not record.get("imageryVersion"):
            continue
        key = (str(record["predictionLayer"]["runId"]), str(record["imageryVersion"]))
        entry = versions.setdefault(key, {"tiles": [], "record": record, "city": str(record["city"]).upper(),
                                          "release": record["predictionLayer"].get("modelReleaseSha256")})
        entry["tiles"].append((i, j))
        if record.get("imagery") and not entry["record"].get("imagery"):
            entry["record"] = record
    return plan, versions


def tile_footprints(tiles: list[tuple[int, int]], epsg: int, tile_m: float):
    """The lon/lat box of the tiles' corners, and the first tile's box in the plan's CRS and in lon/lat."""
    from pyproj import Transformer

    back = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
    xs = [(i + di) * tile_m for i, _ in tiles for di in (0, 1) for _ in (0, 1)]
    ys = [(j + dj) * tile_m for _, j in tiles for _ in (0, 1) for dj in (0, 1)]
    lons, lats = back.transform(xs, ys)
    bounds = {"west": min(lons), "south": min(lats), "east": max(lons), "north": max(lats)}
    i, j = tiles[0]
    native = (i * tile_m, j * tile_m, (i + 1) * tile_m, (j + 1) * tile_m)
    first_lons, first_lats = lons[:4], lats[:4]
    first = {"west": min(first_lons), "south": min(first_lats), "east": max(first_lons), "north": max(first_lats)}
    return bounds, native, first


def inventory_rows(out: Path, *, recover: bool = False, cache_root: Path | None = None,
                   naip=naip_search, workers: int = 8) -> tuple[list[dict[str, Any]], list[str]]:
    """The run's inventory rows, and the versions whose scenes could not be found."""
    plan, versions = run_versions(out)
    epsg, tile_m = int(plan["epsg"]), float(plan["tileM"])
    catalog = local_catalog_payload(plan)
    search_catalog = catalog_search(catalog) if catalog else None
    unrecorded = [v for v in versions.values() if not (v["record"].get("imagery") or {}).get("sources")]
    cached = (cached_sources(cache_root) if recover and unrecorded and search_catalog is None
              and cache_root is not None and cache_root.exists() else {})

    def resolve(item: tuple[tuple[str, str], dict[str, Any]]) -> tuple[tuple[str, str], dict[str, Any], Any, list[Source] | None]:
        (run_id, version), entry = item
        provider, year, digest = parse_version(version)
        footprint = tile_footprints(entry["tiles"], epsg, tile_m)
        sources = record_sources(entry["record"], provider, catalog)
        if sources is None and recover:
            sources = cached.get(version)
            if sources is None:
                if search_catalog is not None:
                    candidates = search_catalog(footprint[1])
                elif provider == "naip":
                    candidates = naip(footprint[2], year)
                else:
                    candidates = []
                sources = match_sources(digest, candidates)
        return (run_id, version), entry, footprint, sources

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        resolved = list(pool.map(resolve, sorted(versions.items())))

    now = datetime.now(timezone.utc)
    rows, missing = [], []
    for (run_id, version), entry, (bounds, _, _), sources in resolved:
        provider, year, _ = parse_version(version)
        if not sources:
            missing.append(version)
            continue
        dates = sorted(s.acquired for s in sources if s.acquired)
        resolutions = [s.resolution_m for s in sources if s.resolution_m]
        providers = sorted({source_provider(provider, s.item_id) for s in sources})
        infos = [KNOWN_SOURCES.get(s.item_id) or PROVIDERS.get(provider, {}) for s in sources]
        attributions = list(dict.fromkeys(
            (catalog or {}).get("attribution") if (catalog and s.item_id not in KNOWN_SOURCES) else i.get("attribution")
            for s, i in zip(sources, infos)))
        licences = list(dict.fromkeys(i.get("licence") for i in infos))
        rows.append({
            "run_id": run_id,
            "city": entry["city"],
            "imagery_version": version,
            # The scenes' providers: a hand-replaced tile is not its version's.
            "provider": "+".join(providers),
            "imagery_year": year,
            "acquisition_start": date.fromisoformat(dates[0]) if dates else None,
            "acquisition_end": date.fromisoformat(dates[-1]) if dates else None,
            "source_item_ids": [s.item_id for s in sources],
            "source_resolution_cm_min": round(min(resolutions) * 100, 1) if resolutions else None,
            "source_resolution_cm_max": round(max(resolutions) * 100, 1) if resolutions else None,
            "model_resolution_cm": round(plan_resolution_m(plan) * 100, 1),
            "model_release_sha256": entry["release"] or plan.get("modelReleaseSha256"),
            "tiles": len(entry["tiles"]),
            **{k: round(v, 6) for k, v in bounds.items()},
            "attribution": "; ".join(a for a in attributions if a) or None,
            "licence": None if None in licences else "; ".join(licences),
            "run_name": out.resolve().name,
            "inventoried_at": now,
        })
    return rows, missing


def inventory_schema():
    import pyarrow as pa

    return pa.schema([
        ("run_id", pa.string()), ("city", pa.string()), ("imagery_version", pa.string()),
        ("provider", pa.string()), ("imagery_year", pa.int32()),
        ("acquisition_start", pa.date32()), ("acquisition_end", pa.date32()),
        ("source_item_ids", pa.list_(pa.string())),
        ("source_resolution_cm_min", pa.float64()), ("source_resolution_cm_max", pa.float64()),
        ("model_resolution_cm", pa.float64()), ("model_release_sha256", pa.string()),
        ("tiles", pa.int32()),
        ("west", pa.float64()), ("south", pa.float64()), ("east", pa.float64()), ("north", pa.float64()),
        ("attribution", pa.string()), ("licence", pa.string()),
        ("run_name", pa.string()), ("inventoried_at", pa.timestamp("s", tz="UTC")),
    ])


def write_inventory(out: Path, *, recover: bool = False, cache_root: Path | None = None,
                    allow_missing: bool = False, naip=naip_search) -> Path:
    """Write ``<out>/imagery_inventory.parquet``; refuses a run with a version it
    cannot account for unless *allow_missing* (the coverage job then shows
    those rows with no scenes)."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows, missing = inventory_rows(out, recover=recover, cache_root=cache_root, naip=naip)
    if missing and not allow_missing:
        hint = "" if recover else " (rerun with --recover to search for them)"
        raise SystemExit(f"{len(missing)} imagery versions have no recorded scenes{hint}: "
                         + ", ".join(sorted(missing)[:10]) + (" ..." if len(missing) > 10 else ""))
    target = out / INVENTORY_NAME
    pq.write_table(pa.Table.from_pylist(rows, schema=inventory_schema()), target)
    print(f"{out.name}: {len(rows)} imagery versions inventoried"
          + (f", {len(missing)} without scenes" if missing else "") + f" -> {target}", file=sys.stderr)
    return target


def inventory_object_name(out: Path) -> str:
    """The run's inventory under the staging prefix: one per run directory, so a
    later run over the same ground adds an inventory and never replaces one."""
    return f"{INVENTORY_PREFIX}/{out.resolve().name.lower()}.parquet"
