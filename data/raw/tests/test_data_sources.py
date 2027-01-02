"""The `data_source` picklist has to agree in three places at once.

`shared.ingest.DATA_SOURCES` is what the ingest scripts validate against, the
per-city `{code}_source` enums in the preql models are what Trilogy validates
against, and the raw datasources' `complete where` clauses are what make the
municipal/community union resolve.  If any of the three drifts, the failure is
either a Trilogy resolution error a long way from the cause, or — worse —
community rows silently vanishing from a city's Parquet.
"""

from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))

from shared.ingest import (  # noqa: E402
    CITY_BOUNDS,
    COMMUNITY_DATA_SOURCES,
    DATA_SOURCES,
    MUNICIPAL_DATA_SOURCES,
    NOTABLE_DATA_SOURCES,
    OSM_DATA_SOURCES,
    SATELLITE_DATA_SOURCES,
    community_source_for,
)
from shared.osm import staging_name  # noqa: E402

ENUM_RE = re.compile(r"key (\w+_source) enum<string>\[(.*?)\];", re.S)
COMPLETE_RE = re.compile(r"complete where city = '(\w+)' and (\w+_source) = '(\w+)'")


@cache
def city_models() -> dict[str, Path]:
    """City code -> its tree model, discovered from the `complete where` clauses.

    Cached: every per-city test asks, and reading all the models each time made
    the suite quadratic in the city count."""
    models: dict[str, Path] = {}
    for path in sorted(RAW_DIR.glob("*/[a-z]*_tree_info.preql")):
        text = path.read_text(encoding="utf-8")
        match = ENUM_RE.search(text)
        if not match:
            continue
        code = match.group(1)[: -len("_source")].upper()
        models[code] = path
    return models


@cache
def parsed(path: Path):
    """The model as Trilogy reads it.

    A city's datasources `extend` the templates in tree_dedup.preql, so what a
    datasource stores, its `where` and its assertions are only visible
    composed; the text names just what the city adds.
    """
    from trilogy import Environment

    env = Environment(working_path=path.parent)
    env.parse(path.read_text(encoding="utf-8"))
    return env


def published_target(code: str):
    """A city's source target (`{slug}_tree_source`, which the world tiles read)."""
    path = city_models()[code]
    return parsed(path).datasources[path.stem.removesuffix("_tree_info") + "_tree_source"]


def raw_partitions(code: str) -> list:
    """The city's raw sources: every root datasource that maps its source enum."""
    source = f"local.{code.lower()}_source"
    return [
        ds
        for ds in parsed(city_models()[code]).datasources.values()
        if ds.is_root and any(c.concept.address == source for c in ds.columns)
    ]


def stored(datasource) -> set[str]:
    """The concepts a datasource stores, without the `local.` namespace."""
    return {c.concept.address.removeprefix("local.") for c in datasource.columns}


def where(datasource) -> str:
    from trilogy.parsing.render import Renderer

    return Renderer().to_string(datasource.where) if datasource.where else ""


def enum_values(path: Path) -> list[str]:
    match = ENUM_RE.search(path.read_text(encoding="utf-8"))
    assert match, f"{path.name} declares no `{{code}}_source` enum"
    return re.findall(r"'([^']+)'", match.group(2))


def test_every_city_has_a_source_enum():
    assert set(city_models()) == set(MUNICIPAL_DATA_SOURCES)


def test_every_city_bounds_entry_has_a_community_source():
    # The community ingest drops any row whose city is missing from either map.
    assert set(CITY_BOUNDS) == set(COMMUNITY_DATA_SOURCES)


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_preql_enum_matches_python_picklist(code: str):
    expected = [*MUNICIPAL_DATA_SOURCES[code], community_source_for(code)]
    if code in OSM_DATA_SOURCES:
        expected.append(OSM_DATA_SOURCES[code])
    if code in SATELLITE_DATA_SOURCES:
        expected.append(SATELLITE_DATA_SOURCES[code])
    # No PREDICTED_ value: predictions reach a city through the world tiles,
    # never a source of its model (docs/WORLD_TILES.md).
    if code in NOTABLE_DATA_SOURCES:
        expected.append(NOTABLE_DATA_SOURCES[code])
    assert sorted(enum_values(city_models()[code])) == sorted(expected)


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_every_enum_value_is_claimed_by_exactly_one_raw_source(code: str):
    """Trilogy only unions sources that partition the enum, one value each.

    A value with no source leaves the city's Parquet unprovable and the model
    unresolvable; a value claimed twice makes the union ambiguous.

    Only `root` datasources count as claims.  A city whose enum ever shrinks
    to a single value must additionally pin that value on the *published*
    target's `complete where`, because a lone partial source is never a union
    candidate — the materialisation query has to imply the source's
    completeness clause directly.  GRMLO shipped that way before its OSM
    partition existed (see the historical note in grmlo/milos_tree_info.preql);
    counting only root claims keeps such a pin from reading as a duplicate.
    """
    path = city_models()[code]
    text = path.read_text(encoding="utf-8")
    root_blocks = re.findall(
        r"^root\b.*?;", text, flags=re.S | re.M
    )
    claimed = [
        source
        for block in root_blocks
        for city, _key, source in COMPLETE_RE.findall(block)
        if city == code
    ]
    assert sorted(claimed) == sorted(enum_values(path))


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_every_city_declares_a_community_partition(code: str):
    """The whole point of the feature: approved trees must reach each city."""
    text = city_models()[code].read_text(encoding="utf-8")
    assert f"'{community_source_for(code)}'" in text
    assert "community_tree_info.py" in text, (
        f"{code} declares a community source label but no datasource reading "
        "the community ingest, so no approved tree would ever land in its Parquet"
    )


def test_data_source_labels_are_globally_unique():
    """A label names one dataset.  The one kind several cities share is a
    county's inventory, which its towns read their shares of: those cities are
    one carved family, and the label is their municipal source in each."""
    from shared.ingest import territory_family

    assert len(DATA_SOURCES) == len(set(DATA_SOURCES))
    holders: dict[str, list[str]] = {}
    for code, labels in MUNICIPAL_DATA_SOURCES.items():
        for label in labels:
            holders.setdefault(label, []).append(code)
    for code in MUNICIPAL_DATA_SOURCES:
        for label in (COMMUNITY_DATA_SOURCES[code], OSM_DATA_SOURCES.get(code), SATELLITE_DATA_SOURCES.get(code)):
            assert label is None or label not in holders, f"{code}: {label} is also a municipal source"
    for label, codes in holders.items():
        if len(codes) > 1:
            family = set(territory_family(codes[0]))
            assert set(codes) <= family, f"{label} is shared by {codes}, which are not one carved family"


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_city_freshness_uses_its_own_community_column(code: str):
    """Community freshness must be per city, or one approval rebuilds all 14.

    Trilogy pushes a datasource's `complete where` into row queries but *not*
    into the watermark probe, so isolating cities by filtering rows does not
    work — it stays `SELECT MAX(col) FROM uv_run(...)` over every row. The
    isolation has to come from each city probing its own column.
    """
    text = city_models()[code].read_text(encoding="utf-8")
    column = f"{code.lower()}_community_data_updated_through"
    if MUNICIPAL_DATA_SOURCES[code]:
        # Prefix match: cities with an OSM staging source append a third argument.
        assert f"greatest({code.lower()}_data_updated_through, {column}" in text
    else:
        # A city with no municipal source (GRMLO) has no municipal probe, so
        # its watermark must not include a municipal column nothing feeds —
        # the community column leads instead, either alone or as the first
        # arm of a greatest() with the OSM staging column.
        assert (
            f"_published_data_updated_through <- {column}" in text
            or f"_published_data_updated_through <- greatest({column}" in text
        )
    assert f"{column}: {column}" in text
    # The bare shared name would silently re-couple every city.
    assert ", community_data_updated_through)" not in text


def test_probe_emits_one_column_per_city():
    from community_update_time import column_for, fetch_published_at_by_city

    expected = {column_for(code) for code in MUNICIPAL_DATA_SOURCES}
    declared = set(
        re.findall(
            r"property <\*>\.(\w+_community_data_updated_through) datetime;",
            (RAW_DIR / "community_tree_info.preql").read_text(encoding="utf-8"),
        )
    )
    assert declared == expected
    assert {column_for(c) for c in fetch_published_at_by_city()} == expected


@pytest.mark.parametrize("code", sorted(OSM_DATA_SOURCES))
def test_osm_city_is_fully_wired(code: str):
    """A city in OSM_DATA_SOURCES must have every half of the OSM wiring.

    The failure modes mirror the community ones: a missing staging datasource
    silently emits zero OSM rows, a shared/missing freshness column either
    re-couples cities or never marks the Parquet stale, and a dropped
    cluster merge publishes overlapping rows with no flag for the frontend
    to filter on.
    """
    lower = code.lower()
    text = city_models()[code].read_text(encoding="utf-8")
    assert f"'{OSM_DATA_SOURCES[code]}'" in text
    staged = staging_name(code)  # its country's, where that is staged whole
    assert staged in text, (
        f"{code} declares an OSM source label but no staging datasource"
    )
    # Staged in GCS, never a repo-relative path.  The probe's watermark is the
    # object's Last-Modified; a committed copy would be read at its mtime, which
    # git does not preserve, so every fresh clone would look like new data and
    # the city would rebuild on every tick.
    assert f"file `./{staged}`" not in text, (
        f"{code} reads its OSM staging parquet from the repo; it belongs in GCS"
    )
    assert f"staging/{staged}`" in text, (
        f"{code}'s OSM staging datasource must point at the GCS staging prefix"
    )
    column = f"{lower}_osm_data_updated_through"
    assert f"data_updated_through: {column}" in text
    # A city whose municipal portal is down cannot be allowed to demand a
    # rebuild it cannot complete.  The published watermark is a greatest()
    # across sources, so one fresh source marks the Parquet stale and the
    # rebuild then needs *every* partition -- which is how wiring Berlin's OSM
    # source made it permanently stale against a dead gdi.berlin.de and took
    # full_tree_info down with it on every tick.  Dropping the OSM term is the
    # documented escape hatch, and it costs the city its "re-extraction rebuilds
    # the Parquet" property, so it is listed here rather than left implicit.
    WATERMARK_EXEMPT = {
        "DEBER": "gdi.berlin.de has been in maintenance for days; see the "
                 "comment in deber/berlin_tree_info.preql",
    }
    if code in WATERMARK_EXEMPT:
        assert column not in text.split("greatest(", 1)[1].split(")", 1)[0], (
            f"{code} is watermark-exempt ({WATERMARK_EXEMPT[code]}) but "
            f"{column} is back in greatest(); remove the exemption instead"
        )
    else:
        assert column in text.split("greatest(", 1)[1].split(")", 1)[0], (
            f"{code}'s published watermark must include {column} or a "
            "re-extraction never rebuilds the Parquet"
        )
    assert "import ..tree_dedup;" in text, (
        f"{code} has an OSM partition but does not import the shared cluster "
        "merge, so its overlap with the inventory is never resolved"
    )


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_every_city_prunes_absorbed_rows(code: str):
    """Every city's published target drops the rows it absorbed.

    `where tree_id = cluster_id` is what makes the Parquet one row per tree.
    Without it the absorbed rows are published and the map double-renders every
    tree that OSM and the inventory both know about -- which is what the old
    `is_duplicate` flag and the worker's `AND NOT COALESCE(...)` existed to
    hide.  Nothing else reports its absence: the city builds and its counts are
    simply high, so this is the only thing between a new city and a silently
    duplicated map.
    """
    text = city_models()[code].read_text(encoding="utf-8")
    assert "import ..tree_dedup;" in text
    # The prune comes from the template; a city may AND its own gates onto it
    # (Boston's border dedup).
    assert where(published_target(code)).startswith("tree_id = cluster_id"), (
        f"{code}'s published target has no `where tree_id = cluster_id`, so it "
        "publishes the rows its clusters absorbed"
    )


# Cities whose model unions neighbouring inventories that record the same
# street trees (docs/BORDER_DEDUP.md).
BORDER_DEDUP_CITIES = ("AUMEL",)


@pytest.mark.parametrize("code", BORDER_DEDUP_CITIES)
def test_border_dedup_city_gates_on_its_stored_flag(code: str):
    """The border flag only drops a row from the target's `where`, which can
    read only a stored column; a model that computes the flag but does not
    store and gate on it publishes every border tree twice, silently."""
    column = f"{code.lower()}_border_duplicate"
    target = published_target(code)
    assert column in stored(target), f"{code}'s published target does not store {column}"
    assert f"{column} = False" in where(target).split(" and "), (
        f"{code}'s published target does not gate on {column}"
    )


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_every_city_drops_trees_reported_gone(code: str):
    """Every city's published target stores `reported_missing` and gates on it.

    A tree whose latest approved report says it is gone has it true; only the
    target's `where` keeps it off the map, and the `where` can read only a
    stored column.  A city missing either half publishes removed trees without
    any error.
    """
    target = published_target(code)
    assert "reported_missing" in stored(target), (
        f"{code}'s published target does not store reported_missing"
    )
    assert "reported_missing = False" in where(target).split(" and "), (
        f"{code}'s published target does not drop trees an approved report says are gone"
    )


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_every_city_refuses_a_collapsed_build(code: str):
    """A build that lost a quarter of a city, or of one of its bulk sources,
    is refused and the published parquet kept.

    On 2026-10-13 Bogotá's portal served 100 rows instead of ~1.47M and a run
    published them.  The total comes from the template; the per-source checks
    are the city's own, because only the city names its source enum, so a
    label added to the enum without its check is what this catches.  Community
    and satellite labels are left out on purpose: their rows are few and can
    all be absorbed by the inventory in one build (see `kept` in core.preql).
    Bulk predictions are left out too: a new run at a stricter threshold may
    rightly shed a quarter of them.  So are notable registers: a register row
    linked to its inventory tree is absorbed by design, so most never publish
    as rows of their own.
    """
    from trilogy.parsing.render import Renderer

    lower = code.lower()
    rendered = {
        Renderer().to_string(a.condition) for a in published_target(code).assertions
    }
    expected = {"@kept(tree_id, 0.75)"} | {
        f"@source_kept(tree_id, {lower}_source, '{label}', 0.75)"
        for label in enum_values(city_models()[code])
        if not label.startswith(("COMMUNITY_", "SATELLITE_", "PREDICTED_", "NOTABLE_"))
    }
    assert expected <= rendered, f"{code} is missing {sorted(expected - rendered)}"


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_every_city_publishes_cluster_id(code: str):
    """Every city's published target projects `cluster_id`.

    It looks redundant -- the prune means it always equals `tree_id` -- which
    is exactly why `new_city.py`'s template dropped it, and why the first three
    cities scaffolded from that template published fourteen columns where every
    other city has fifteen.  Nothing at model time noticed; it was caught by
    reading the built parquet.

    What a ragged column set costs, measured against DuckDB rather than
    assumed, because the first version of this docstring got it wrong:

    * projecting only the columns every file shares -- which is what
      `full_tree_publish.preql` does today -- **tolerates** the mismatch in
      either file order.  So this would not have failed `urban-tree-full`.
    * projecting the column the short file lacks raises, whichever order the
      files are in.
    * `select *` over the scan raises when a long file is read first, and
      **silently drops the column** when a short one is.  That is the one to
      care about: the rollup's file list is ordered, so whether an ad-hoc
      `select *` loses `cluster_id` depends on which city happens to be first.

    So this is not load-bearing for the daily jobs as they stand, and it is
    still worth pinning: it is the column any check of the prune reads
    (`where tree_id <> cluster_id`), the one a future rollup projection would
    reach for, and a city whose parquet does not match the others is a
    difference nobody chose.
    """
    assert "cluster_id" in stored(published_target(code)), (
        f"{code}'s published target does not project cluster_id, so its parquet "
        "will have a different column set from every other city's and the "
        "rollup's multi-file scan will fail"
    )


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_no_city_publishes_the_old_duplicate_flag(code: str):
    """The flag is gone, and a copy-paste must not bring it back.

    It was the workaround for a planner that could not apply a row gate when
    materialising a target, fixed in pytrilogy 0.3.348.  A city still
    publishing it would name a concept the shared model no longer derives, so
    the build fails -- but pointing at the missing concept is a long way from
    saying the prune replaced it.
    """
    text = city_models()[code].read_text(encoding="utf-8")
    assert "is_duplicate" not in text, (
        f"{code} still publishes is_duplicate; the absorbed rows are pruned "
        "now, so the flag has no rows left to mark"
    )


RAW_ATTRIBUTES = {
    "species": "raw_species",
    "cultivar": "raw_cultivar",
    "tree_name": "raw_tree_name",
    "plant_date": "raw_plant_date",
    "latitude": "raw_latitude",
    "longitude": "raw_longitude",
    "diameter_at_breast_height": "raw_dbh",
    "crown_width_m": "raw_crown_width_m",
    "submission_photo_url": "raw_photo_url",
}


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_city_feeds_the_shared_cluster_merge(code: str):
    """Every raw source maps the shared raw_* concepts, never the canonical ones.

    A raw source that maps `species: species` directly hands the planner a
    second, unmerged path to the concept, so the cluster merge in
    tree_dedup.preql silently stops applying to that attribute.  The city also
    has to feed `source_label` (the merge classifies rows by its prefix) and
    merge dbh itself -- the one attribute the shared file leaves to the city,
    because Boston imputes it first.
    """
    lower = code.lower()
    text = city_models()[code].read_text(encoding="utf-8")
    assert f"merge {lower}_source_label into source_label;" in text, (
        f"{code} does not feed source_label; the shared merge cannot classify its rows"
    )
    partitions = raw_partitions(code)
    assert partitions, f"{code} declares no raw sources"
    for attr, raw in RAW_ATTRIBUTES.items():
        for partition in partitions:
            assert attr not in stored(partition), (
                f"{code}'s {partition.name} maps {attr} straight onto the "
                f"canonical concept; map {raw} and let tree_dedup.preql derive it"
            )
        assert any(raw in stored(p) for p in partitions), (
            f"{code} never maps {raw}, so the merge has nothing to pick from"
        )
    # Boston imputes a missing dbh, and so do the towns that were its partitions.
    imputing = ("USBOS", "USBEL", "USBKL", "USCAM", "USSOM", "USWAT")
    dbh_merge = "processed_dbh" if code in imputing else "merged_dbh"
    assert f"merge {dbh_merge} into diameter_at_breast_height;" in text, (
        f"{code} does not merge {dbh_merge} into diameter_at_breast_height"
    )
    for column in ("merged_sources", "merged_tree_ids"):
        assert column in stored(published_target(code)), f"{code} does not publish {column}"


def test_shared_dedup_merges_every_attribute_but_dbh_and_position():
    text = (RAW_DIR / "tree_dedup.preql").read_text(encoding="utf-8")
    for attr in RAW_ATTRIBUTES:
        if attr == "diameter_at_breast_height":
            assert re.search(r"^merge merged_dbh into", text, re.M) is None, (
                "dbh is merged per city (Boston imputes it first); a second "
                "merge into diameter_at_breast_height would conflict"
            )
            continue
        if attr in ("latitude", "longitude"):
            # The position policy is the city's: tree_position.preql merges
            # the corrected point for a city with an Overture lookup, and
            # every other city merges merged_latitude itself
            # (test_position_grid.py).  A merge here would conflict with both.
            assert re.search(rf"^merge merged_{attr} into {attr};", text, re.M) is None
            continue
        merged = "merged_photo_url" if attr == "submission_photo_url" else f"merged_{attr}"
        assert f"merge {merged} into {attr};" in text


def test_cross_city_model_does_not_redefine_the_dedup():
    """The cross-city union takes the dedup columns from the published parquets.

    `merged_sources` and `merged_tree_ids` are one shared
    derivation in tree_dedup.preql, computed inside each city's own build over
    that city's rows.  tree_info.preql must not re-derive or merge anything of
    its own for them: the published parquets carry the columns, and asking the
    planner to resolve the cluster aggregate over the union of every city fails
    with a keyless join.
    """
    text = (RAW_DIR / "tree_info.preql").read_text(encoding="utf-8")
    for token in ("cluster_id", "merged_sources", "merged_tree_ids"):
        assert f"merge {token}" not in text and f"auto {token}" not in text, (
            f"tree_info.preql redefines {token}; the city parquets already carry it"
        )


def test_no_staging_parquet_is_committed():
    """Staged sources live in GCS, not the repo.

    They were committed at first and it worked, but the probes read the file's
    mtime as the freshness watermark and **git does not preserve mtime**: every
    fresh clone -- which is every cloud job run -- stamped the checkout time, so
    the watermark advanced on every tick and Boston and Tempe rebuilt three
    times a day.  That is the same every-tick thrash staging was introduced to
    avoid, just sourced from a checkout instead of Overpass's clock.
    """
    committed = sorted(p.name for p in RAW_DIR.glob("*/*_staging.parquet"))
    assert not committed, (
        f"{committed} are in the working tree; publish them with "
        "shared.ingest.upload_staging and let .gitignore keep them out"
    )


def test_hardcoded_and_scripted_datasources_are_roots():
    """A table written inline (`query '''select * from (values ...)'''`) or
    produced by a Python script is a source, not something refresh builds.

    Left unmarked, it reads as a managed datasource: a forced rebuild of every
    non-root datasource tries to plan `city_home_ecoregion` from the model and
    fails, since nothing else relates `city` to `home.ecoregion_id`.
    """
    unmarked = [
        f"{source.model}: {source.name}"
        for source in every_datasource()
        if (source.is_query or source.script is not None) and not source.is_root
    ]
    assert not unmarked, f"mark these `root datasource`: {sorted(set(unmarked))}"


@dataclass(frozen=True)
class DeclaredSource:
    model: str
    name: str
    script: Path | None
    is_query: bool
    is_root: bool


# The tile model is one script every tile job runs with its own parameters
# (docs/WORLD_TILES.md); any tile's stand in for reading it here.
MODEL_PARAMETERS = {"tile.preql": {"x": "321", "y": "707", "inputs": "z11_321_707|CAVIC|"}}
# Read by `trilogy cloud sync` to name the tile jobs, never run as a model.
# Its `std.cloud` import needs the CLI that reads `for_each`.
SYNC_ONLY = frozenset({"tile_jobs.preql"})


@cache
def every_datasource() -> tuple[DeclaredSource, ...]:
    """Every datasource every model under data/ declares, as Trilogy reads it."""
    from trilogy import Environment

    found = []
    for path in sorted(RAW_DIR.parent.rglob("*.preql")):
        if path.name in SYNC_ONLY:
            continue
        env = Environment(working_path=path.parent)
        env.set_parameters(**MODEL_PARAMETERS.get(path.name, {}))
        env.parse(path.read_text(encoding="utf-8"))
        for name, ds in env.datasources.items():
            address = ds.address
            scripted = address.is_file and str(address.location).endswith(".py")
            found.append(
                DeclaredSource(
                    model=str(path.relative_to(RAW_DIR.parent)),
                    name=name,
                    script=Path(address.location) if scripted else None,
                    is_query=address.is_query,
                    is_root=ds.is_root,
                )
            )
    return tuple(found)


# Serves through `trilogy.io.run` by calling one of these shared helpers.
SERVING_HELPERS = frozenset({"emit_freshness", "publish", "publish_town"})
# Its own command line (`--limit` is species to enrich, `--output` a local
# checkpoint) collides with the contract's flags of the same names.
NOT_SERVED_BY_RUN = frozenset({"tree_enrichment.py"})


def serves_through_run(script: Path) -> bool:
    """Its `__main__` block is `raise SystemExit(run(...))` or a serving helper."""
    tree = ast.parse(script.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.If) and "__main__" in ast.unparse(node.test):
            body = node.body
            if len(body) != 1:
                return False
            (stmt,) = body
            if isinstance(stmt, ast.Raise):
                return ast.unparse(stmt.exc).startswith("SystemExit(run(")
            return (
                isinstance(stmt, ast.Expr)
                and isinstance(stmt.value, ast.Call)
                and isinstance(stmt.value.func, ast.Name)
                and stmt.value.func.id in SERVING_HELPERS
            )
    return False


def test_every_script_datasource_serves_through_trilogy_io_run():
    """A script that writes its own Arrow stream (`emit_arrow`, `pa.ipc`) runs,
    but a traced refresh sees only its launch and exit: no rows, no error, no
    start-up gap. `trilogy.io.run` reports all three, and applies the
    `--filter`/`--limit`/`--columns` Trilogy pushes down."""
    scripts = {s.script for s in every_datasource() if s.script is not None}
    stray = sorted(
        str(script.relative_to(RAW_DIR.parent))
        for script in scripts
        if script.name not in NOT_SERVED_BY_RUN and not serves_through_run(script)
    )
    assert not stray, f"serve these with `raise SystemExit(run(fn))`: {stray}"
