#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pillow", "instructor[litellm]", "duckdb", "google-genai", "jsonref", "pytrilogy>=0.3.391", "pydantic", "google-cloud-storage"]
# ///
"""
Backfill NULL fields in the enrichment parquet without re-running full enrichment.

Each *provider* knows how to fill a specific set of fields. Only the providers
needed for the requested --fields are invoked, and only for rows where those
fields are currently NULL. Existing non-null values are never overwritten.

Providers
---------
    inat_photos — fills: photo_url, photo_license, photo_attribution
                source: iNaturalist API (no credentials needed)

  photo_colors — fills: foliage_colors
                source: the row's own leaf photo (photo_url); the dominant greens
                (enrichment/_foliage_colors.py). A row with no photo, or a photo
                with no leaf in it, is left alone.

  wcvp_family — fills: family
                source: Kew's WCVP (shared/wcvp.py): the name's own record, else
                its genus when Kew has one accepted genus of that name. No LLM.

  llm         — fills: all LLM-derived fields (description, common_names, tree_form, …)
                source: Instructor LLM (requires --model, optionally --vertex-*)
                One call per species answers every field; `native_ecoregions`
                keeps only ids from the shortlist matched off the WCVP areas.

Usage
-----
  # Backfill iNat photo columns (no LLM needed)
  uv run enrichment/backfill.py --fields photo_url

  # Preview which species need backfill without running
  uv run enrichment/backfill.py --fields photo_url --dry-run

  # Read leaf shades off the leaf photos that have none yet (no LLM needed)
  uv run enrichment/backfill.py --fields foliage_colors --limit 200

  # Backfill description for species missing it
  uv run enrichment/backfill.py --fields description --model gemini-2.0-flash

    # Re-run a single species and overwrite its existing description
    uv run enrichment/backfill.py --fields description --species "Acer x freemanii 'sienna glen'" --overwrite-existing --model gemini-2.5-flash

    # Inspect the exact LLM context for a targeted rerun
    uv run enrichment/backfill.py --fields description --species "Acer x freemanii 'sienna glen'" --overwrite-existing --print-llm-context --model gemini-2.5-flash

  # Multiple fields — all providers needed are resolved automatically
  uv run enrichment/backfill.py --fields photo_url,description --model gemini-2.0-flash

  # Cap how many species to process, write a local checkpoint
  uv run enrichment/backfill.py --fields photo_url --limit 50 --output tree_enrichment.parquet

  # Use a local checkpoint as the source instead of the remote GCS parquet
  uv run enrichment/backfill.py --fields photo_url --source tree_enrichment.parquet --output tree_enrichment.parquet

  # Name every family Kew can (no LLM)
  uv run enrichment/backfill.py --fields family --flush-every 1000 --no-upload --output ck.parquet

  # Traits for the species most trees are, most planted first, in resumable
  # batches: each run reads and writes the checkpoint, the asked log keeps a
  # species whose answer was empty from being asked again, and only the
  # requested fields are written.
  uv run enrichment/backfill.py --fields fire_risk,usda_zone_min,usda_zone_max \
      --model google/gemini-3.5-flash --order trees --tree-coverage 0.97 --only-requested \
      --asked-log asked.jsonl --time-budget 780 --source ck.parquet --output ck.parquet --no-upload

  # Publish a finished checkpoint: the published table is re-read and is the
  # base, the checkpoint only fills what is still empty there, and the upload
  # is refused if anything published would be lost.
  uv run enrichment/backfill.py --fields family,fire_risk --publish-checkpoint --source ck.parquet --output final.parquet
"""

import sys
import os
import argparse
from pathlib import Path

# Run directly and sys.path[0] is `enrichment/`, not `data/raw`, so the
# package imports below need the raw directory put back on the path.
RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))
import time as _time
import pyarrow as pa
import pyarrow.parquet as pq
import duckdb

from enrichment._tree_shared import (
    DATA_VERSION,
    ENRICHMENT_PARQUET,
    ENRICHMENT_GCS_URI,
    is_enrichable_species,
    should_skip_species,
)
from enrichment._backfill_plan import (
    already_asked,
    covering,
    read_asked,
    rebase_on_published,
    record_asked,
    regressions,
    tree_ordered,
)
from enrichment._tree_enrichment_sources import (
    family_genus_candidates,
    prefetch_wcvp,
    wcvp_checklist,
    wcvp_family,
)

# Trees per species, for `--order trees`: the rollup every dashboard reads.
ROLLUP_PARQUET = (
    "https://storage.googleapis.com/trilogy_public_models/duckdb/trees/"
    f"tree_rollup_origin_v{DATA_VERSION}.parquet"
)

# Local filename derived from the GCS URI, e.g. "tree_enrichment_v2.parquet"
_DEFAULT_OUTPUT = os.path.basename(ENRICHMENT_GCS_URI)
from enrichment._foliage_colors import fetch_leaf_colors
from enrichment._shade_palette import with_packed_shades
from enrichment._tree_enrichment_helpers import (
    convert_length_range_to_feet,
    map_tree_form,
    normalize_bloom_months,
    normalize_hex_color,
    normalize_hex_colors,
    normalize_growth_rate,
    parse_scientific_name,
    parse_lifespan_range,
    split_scientific_parts,
)

# Import the pieces we reuse from tree_enrichment without re-running its __main__
import importlib.util as _ilu
_te_spec = _ilu.spec_from_file_location("tree_enrichment", RAW_DIR / "tree_enrichment.py")
_te = _ilu.module_from_spec(_te_spec)  # type: ignore[arg-type]
_te_spec.loader.exec_module(_te)  # type: ignore[union-attr]

SCHEMA: pa.Schema = _te.SCHEMA
upload_to_gcs = _te.upload_to_gcs
parquet_exists = _te.parquet_exists
fetch_inat_photo = _te.fetch_inat_photo
enrich_species = _te.enrich_species
LLMUnavailable = _te.LLMUnavailable


# ── Provider registry ──────────────────────────────────────────────────────────

# Maps each provider name to the complete set of fields it can fill.
PROVIDER_FIELDS: dict[str, frozenset[str]] = {
    "inat_photos": frozenset({
        "photo_url", "photo_license", "photo_attribution",
    }),
    "photo_colors": frozenset({"foliage_colors"}),
    "wcvp_family": frozenset({"family"}),
    "llm": frozenset({
        "common_names", "description", "is_evergreen",
        "mature_height_min_ft", "mature_height_max_ft",
        "canopy_spread_min_ft", "canopy_spread_max_ft",
        "growth_rate", "lifespan_min_years", "lifespan_max_years",
        "drought_tolerance", "water_needs", "sun_exposure",
        "soil_preferences", "root_behavior", "coastal_tolerance",
        "salt_tolerance", "pollution_tolerance",
        "bloom_months", "wildlife_value", "fire_risk", "tree_form",
        "usda_zone_min", "usda_zone_max", "native_ecoregions",
        "foliage_colors", "fall_foliage_colors", "trunk_color",
        "leaf_drop_timing", "leaf_out_timing",
    }),
}

# Reverse map: field → provider name. `foliage_colors` is fillable two ways;
# the photo wins because it costs no model call, and `--model` is the way to
# ask the LLM for it instead.
FIELD_TO_PROVIDER: dict[str, str] = {
    field: provider
    for provider, fields in PROVIDER_FIELDS.items()
    for field in fields
    if not (provider == "llm" and field in PROVIDER_FIELDS["photo_colors"])
}

ALL_FILLABLE_FIELDS: frozenset[str] = frozenset().union(*PROVIDER_FIELDS.values())


# ── Table loading ──────────────────────────────────────────────────────────────

_pa_type_to_duckdb_sql = _te._pa_type_to_duckdb_sql


def load_full_table(source: str) -> pa.Table:
    """Load existing parquet, patching missing columns with NULLs to match SCHEMA."""
    conn = duckdb.connect()
    try:
        col_rows = conn.execute(
            "SELECT column_name FROM (DESCRIBE SELECT * FROM read_parquet(?)) LIMIT 200",
            [source],
        ).fetchall()
        existing_cols = {row[0] for row in col_rows}
    except Exception:
        existing_cols = set()
    finally:
        conn.close()

    # Derive DuckDB NULL type from SCHEMA — no hardcoded type map needed
    schema_field_map = {f.name: f.type for f in SCHEMA}

    def _col(name: str) -> str:
        if name in existing_cols:
            return name
        sql_type = _pa_type_to_duckdb_sql(schema_field_map[name])
        return f"CAST(NULL AS {sql_type}) AS {name}"

    col_list = ", ".join(_col(f.name) for f in SCHEMA if f.name not in ("is_complete", "enriched_at"))
    enriched_at_sql = _col("enriched_at")

    conn = duckdb.connect()
    try:
        table = conn.execute(
            f"SELECT {col_list}, {enriched_at_sql} FROM read_parquet(?)",
            [source],
        ).to_arrow_table()
    finally:
        conn.close()

    # Cast to canonical schema (normalises list child names etc.)
    schema_no_is_complete = pa.schema([f for f in SCHEMA if f.name != "is_complete"])
    table = table.cast(schema_no_is_complete)
    return table


# ── Providers ──────────────────────────────────────────────────────────────────

def run_inat_provider(species: str) -> dict:
    """Call iNaturalist and return a partial row dict for the iNat media fields."""
    _, photo_url, photo_license, photo_attribution = fetch_inat_photo(species)
    _time.sleep(0.3)  # stay under iNat 100 req/min
    return {
        "photo_url":        photo_url,
        "photo_license":    photo_license,
        "photo_attribution": photo_attribution,
    }


def run_photo_colors_provider(row: dict) -> dict:
    """Read the leaf shades off the row's own leaf photo; nothing when it has none."""
    try:
        colors = fetch_leaf_colors(row.get("photo_url"))
    except Exception as exc:
        print(f"    [photo_colors] {row.get('species')!r}: {exc}", file=sys.stderr)
        return {}
    return {"foliage_colors": colors}


def load_tree_counts(source: str = ROLLUP_PARQUET) -> dict[str, int]:
    """Trees per species key in the published rollup."""
    conn = duckdb.connect()
    try:
        rows = conn.execute(
            "SELECT species, sum(rollup_tree_count) FROM read_parquet(?) "
            "WHERE species IS NOT NULL GROUP BY 1",
            [source],
        ).fetchall()
    finally:
        conn.close()
    return {species: int(count) for species, count in rows}


def run_family_provider(species: str) -> dict:
    """Kew's family for the name; nothing when Kew cannot place it."""
    return {"family": wcvp_family(species)}


def prefetch_families(species: list[str]) -> None:
    """One scan of the checklist for the whole queue and its genera."""
    kew = wcvp_checklist()
    if kew is None:
        raise SystemExit("[abort] WCVP is unavailable; family has no other source")
    kew.prefetch([*species, *(g for s in species for g in family_genus_candidates(s))])


def run_llm_provider(species: str, client, print_llm_context: bool = False) -> dict:
    """Run LLM enrichment and return a partial row dict for all LLM-derived fields."""
    enrichment = enrich_species(
        species, client, print_full_context=print_llm_context, shortlisted_ecoregions_only=True
    )
    if enrichment is None:
        return {}

    genus, species_epithet = split_scientific_parts(species)
    lifespan_min, lifespan_max = parse_lifespan_range(enrichment.lifespan_years)
    height_min, height_max = convert_length_range_to_feet(
        enrichment.mature_height_min_value,
        enrichment.mature_height_max_value,
        enrichment.mature_height_unit,
    )
    spread_min, spread_max = convert_length_range_to_feet(
        enrichment.canopy_spread_min_value,
        enrichment.canopy_spread_max_value,
        enrichment.canopy_spread_unit,
    )

    return {
        "genus":               genus,
        "species_epithet":     species_epithet,
        "common_names":        enrichment.common_names or None,
        "description":         enrichment.description.strip() if enrichment.description else None,
        "is_evergreen":        enrichment.is_evergreen,
        "mature_height_min_ft": height_min,
        "mature_height_max_ft": height_max,
        "canopy_spread_min_ft": spread_min,
        "canopy_spread_max_ft": spread_max,
        "growth_rate":         normalize_growth_rate(
            enrichment.growth_rate_min_value,
            enrichment.growth_rate_max_value,
            enrichment.growth_rate_unit,
            enrichment.growth_rate,
        ),
        "lifespan_min_years":  lifespan_min,
        "lifespan_max_years":  lifespan_max,
        "drought_tolerance":   enrichment.drought_tolerance,
        "water_needs":         enrichment.water_needs,
        "sun_exposure":        enrichment.sun_exposure or None,
        "soil_preferences":    enrichment.soil_preferences or None,
        "root_behavior":       enrichment.root_behavior,
        "coastal_tolerance":   enrichment.coastal_tolerance,
        "salt_tolerance":      enrichment.salt_tolerance,
        "pollution_tolerance": enrichment.pollution_tolerance,
        "bloom_months":        normalize_bloom_months(enrichment.bloom_months),
        "wildlife_value":      enrichment.wildlife_value,
        "fire_risk":           enrichment.fire_risk,
        "tree_form":           map_tree_form(enrichment.tree_form),
        "usda_zone_min":       enrichment.usda_zone_min,
        "usda_zone_max":       enrichment.usda_zone_max,
        "native_ecoregions":   sorted(set(enrichment.native_ecoregions)) or None,
        "foliage_colors":      normalize_hex_colors(enrichment.foliage_colors),
        "fall_foliage_colors": normalize_hex_colors(enrichment.fall_foliage_colors),
        "trunk_color":         normalize_hex_color(enrichment.trunk_color),
        "leaf_drop_timing":    enrichment.leaf_drop_timing,
        "leaf_out_timing":     enrichment.leaf_out_timing,
    }


# ── Row-level merge ────────────────────────────────────────────────────────────

def apply_provider_updates(row: dict, updates: dict, overwrite_fields: frozenset[str] = frozenset()) -> tuple[dict, list[str]]:
    """
    Merge *updates* into *row*, touching only fields that are currently NULL.
    Returns (updated_row, list_of_fields_changed).
    """
    result = dict(row)
    changed = []
    for field, value in updates.items():
        if value is None:
            continue
        if result.get(field) is None or field in overwrite_fields:
            result[field] = value
            changed.append(field)
    return result, changed


def format_debug_value(value: object, max_len: int = 220) -> str:
    text = repr(value)
    if len(text) <= max_len:
        return text
    return f"{text[:max_len - 3]}..."


# ── Main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backfill NULL enrichment fields for existing species.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--fields",
        required=True,
        help="Comma-separated field names to backfill, e.g. 'photo_url' or 'photo_url,description'.",
    )
    parser.add_argument(
        "--source",
        default=ENRICHMENT_PARQUET,
        metavar="PATH_OR_URL",
        help="Parquet to read from (default: remote GCS). Use a local path for checkpoint-based runs.",
    )
    parser.add_argument(
        "--output",
        default=_DEFAULT_OUTPUT,
        metavar="PATH",
        help=f"Local parquet to write the updated table to (default: {_DEFAULT_OUTPUT}, matching the GCS filename).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Process at most N species.",
    )
    parser.add_argument(
        "--species",
        default=None,
        metavar="SCIENTIFIC_NAME",
        help="Only backfill this species. Matches exact stored name and normalized scientific-name forms.",
    )
    parser.add_argument(
        "--flush-every",
        dest="flush_every",
        type=int,
        default=10,
        metavar="N",
        help="Checkpoint to --output every N species (default: 10).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List which species need backfill without making any API calls or writes.",
    )
    parser.add_argument(
        "--upload",
        action="store_true",
        default=True,
        help="Upload to GCS after writing (default: true).",
    )
    parser.add_argument(
        "--no-upload",
        dest="upload",
        action="store_false",
        help="Skip GCS upload (write local file only).",
    )
    parser.add_argument(
        "--overwrite-existing",
        action="store_true",
        help="Overwrite the requested --fields even when they are already populated. Other fields still only fill NULLs.",
    )
    parser.add_argument(
        "--print-llm-context",
        action="store_true",
        help="Print the full concatenated source text and native-range evidence sent to the LLM for each targeted species.",
    )
    parser.add_argument(
        "--order",
        choices=("table", "trees"),
        default="table",
        help="Queue order: the table's own, or most trees first (from the rollup), so an interrupted run has done the most useful part.",
    )
    parser.add_argument(
        "--tree-coverage",
        dest="tree_coverage",
        type=float,
        default=None,
        metavar="SHARE",
        help="With --order trees: stop the queue at the species that bring it to this share of identified trees, e.g. 0.97.",
    )
    parser.add_argument(
        "--rollup",
        default=ROLLUP_PARQUET,
        metavar="PATH_OR_URL",
        help="Rollup parquet read for tree counts (species, rollup_tree_count).",
    )
    parser.add_argument(
        "--asked-log",
        dest="asked_log",
        default=None,
        metavar="PATH",
        help="JSON-lines log of species already asked. A species in it is skipped, so a null that came back null is not asked again on resume.",
    )
    parser.add_argument(
        "--retry-failed",
        dest="retry_failed",
        action="store_true",
        help="With --asked-log: ask again the species whose LLM call failed (never the ones that answered).",
    )
    parser.add_argument(
        "--only-requested",
        dest="only_requested",
        action="store_true",
        help="Write only the --fields asked for; by default a provider fills every null field it can.",
    )
    parser.add_argument(
        "--time-budget",
        dest="time_budget",
        type=int,
        default=None,
        metavar="SECONDS",
        help="Stop starting new species after this many seconds and write the checkpoint.",
    )
    parser.add_argument(
        "--publish-checkpoint",
        dest="publish_checkpoint",
        action="store_true",
        help="Call no provider: rebase --source onto the published table for --fields, verify nothing published is lost, write --output and upload it.",
    )
    # LLM options — only needed if 'llm' provider is required
    parser.add_argument("--model", default=None)
    parser.add_argument("--vertex-project", dest="vertex_project", default=None)
    parser.add_argument("--vertex-location", dest="vertex_location", default=None)
    args = parser.parse_args()
    started = _time.monotonic()

    # Resolve requested fields
    target_fields = [f.strip() for f in args.fields.split(",") if f.strip()]
    unknown = [f for f in target_fields if f not in ALL_FILLABLE_FIELDS]
    if unknown:
        print(f"[error] unknown fields: {', '.join(unknown)}", file=sys.stderr)
        print(f"[info]  fillable fields: {', '.join(sorted(ALL_FILLABLE_FIELDS))}", file=sys.stderr)
        raise SystemExit(1)

    if args.publish_checkpoint:
        if not parquet_exists(args.source) or args.source.startswith("http"):
            raise SystemExit("[error] --publish-checkpoint needs a local --source checkpoint")
        publish(load_full_table(args.source).to_pylist(), target_fields, args.output)
        return

    # Resolve which providers are needed. With --model, the LLM answers for
    # every field it can, the leaf photo only for what it cannot.
    providers_needed: set[str] = {FIELD_TO_PROVIDER[f] for f in target_fields}
    if args.model and providers_needed == {"photo_colors"}:
        providers_needed = {"llm"}
    print(f"[info] target fields : {', '.join(target_fields)}", file=sys.stderr)
    print(f"[info] providers     : {', '.join(sorted(providers_needed))}", file=sys.stderr)
    if args.species:
        print(f"[info] species filter: {args.species}", file=sys.stderr)
    if args.overwrite_existing:
        print(f"[info] overwrite     : {', '.join(target_fields)}", file=sys.stderr)
    if args.print_llm_context:
        print("[info] print llm context enabled", file=sys.stderr)

    # Validate LLM args if needed
    llm_client = None
    if "llm" in providers_needed:
        if not args.model:
            print("[error] --model is required when backfilling LLM fields", file=sys.stderr)
            raise SystemExit(1)
        from enrichment._tree_enrichment_llm import (
            create_instructor_client,
            normalize_instructor_model_name,
            DEFAULT_VERTEX_PROJECT,
            DEFAULT_VERTEX_LOCATION,
        )
        model = normalize_instructor_model_name(args.model)
        project = args.vertex_project or DEFAULT_VERTEX_PROJECT
        location = args.vertex_location or DEFAULT_VERTEX_LOCATION
        print(f"[info] llm model={model}", file=sys.stderr)
        llm_client = create_instructor_client(model, project, location)

    # Load existing table
    source = args.source
    if not parquet_exists(source):
        print(f"[error] source parquet not found: {source}", file=sys.stderr)
        raise SystemExit(1)

    print(f"[info] loading {source}", file=sys.stderr)
    table = load_full_table(source)
    rows = table.to_pylist()
    print(f"[info] loaded {len(rows)} rows", file=sys.stderr)

    normalized_species_filter = parse_scientific_name(args.species) if args.species else None

    def species_matches(row_species: str) -> bool:
        if not args.species:
            return True
        if row_species == args.species:
            return True
        return parse_scientific_name(row_species) == normalized_species_filter

    # Find rows that need backfill (any target field is NULL)
    def needs_backfill(row: dict) -> bool:
        return args.overwrite_existing or any(row.get(f) is None for f in target_fields)

    matching_rows = [
        row for row in rows
        if species_matches(row.get("species", ""))
    ]
    if args.species and not matching_rows:
        print(f"[error] species not found in source parquet: {args.species}", file=sys.stderr)
        raise SystemExit(1)

    # A sentinel or a chimera is never put to the model (`is_enrichable_species`):
    # ordered by trees, `Unknown` would otherwise be the first species asked.
    def askable(row_species: str) -> bool:
        if should_skip_species(row_species):
            return False
        return "llm" not in providers_needed or is_enrichable_species(row_species)

    candidates = [row for row in matching_rows if askable(row.get("species", ""))]
    if args.order == "trees":
        tree_counts = load_tree_counts(args.rollup)
        by_species = {row["species"]: row for row in candidates}
        ordered = tree_ordered(list(by_species), tree_counts)
        if args.tree_coverage is not None:
            in_scope = covering(ordered, tree_counts, args.tree_coverage)
            print(
                f"[info] {len(in_scope)} of {len(ordered)} species hold "
                f"{args.tree_coverage:.0%} of {sum(tree_counts.get(s, 0) for s in ordered):,} identified trees",
                file=sys.stderr,
            )
            ordered = in_scope
        candidates = [by_species[s] for s in ordered]
    elif args.tree_coverage is not None:
        raise SystemExit("[error] --tree-coverage needs --order trees")

    asked = read_asked(args.asked_log)
    skip_asked = already_asked(asked, args.retry_failed)
    to_backfill = [
        row for row in candidates
        if needs_backfill(row) and row["species"] not in skip_asked
    ]
    if args.asked_log:
        print(
            f"[info] asked log: {len(asked)} species asked so far, {len(to_backfill)} still to ask",
            file=sys.stderr,
        )
    if args.limit:
        to_backfill = to_backfill[:args.limit]

    print(
        f"[info] {len(to_backfill)} / {len(matching_rows)} matching species need backfill",
        file=sys.stderr,
    )

    if args.dry_run:
        print(f"\n{'-'*60}", file=sys.stderr)
        print(f"DRY RUN — species that would be backfilled ({len(to_backfill)}):", file=sys.stderr)
        for row in to_backfill[:50]:
            null_fields = [f for f in target_fields if row.get(f) is None]
            print(f"  {row['species']}  (null: {', '.join(null_fields)})", file=sys.stderr)
        if len(to_backfill) > 50:
            print(f"  … and {len(to_backfill) - 50} more", file=sys.stderr)
        return

    if not to_backfill:
        print("[info] nothing to backfill — all target fields are already populated", file=sys.stderr)
        return

    # Build a mutable index of all rows by species for fast lookup during merge
    rows_by_species: dict[str, dict] = {row["species"]: row for row in rows}
    update_count = 0
    llm_failures = 0

    # Kew's checklist for the whole queue in a few scans, not one per species.
    queue_names = [row["species"] for row in to_backfill]
    if "wcvp_family" in providers_needed:
        prefetch_families(queue_names)
    if "llm" in providers_needed:
        prefetch_wcvp(parse_scientific_name(name) for name in queue_names)

    for i, row in enumerate(to_backfill):
        species = row["species"]
        if args.time_budget is not None and _time.monotonic() - started > args.time_budget:
            print(
                f"[budget] stopping after {_time.monotonic() - started:.0f}s; "
                f"{len(to_backfill) - i} species left for the next run",
                file=sys.stderr,
            )
            break
        pct = f"{i + 1:03d}/{len(to_backfill):03d}"
        print(f"{pct}  {species}", file=sys.stderr)

        merged_updates: dict = {}
        status = "answered"

        if "inat_photos" in providers_needed:
            updates = run_inat_provider(species)
            merged_updates.update(updates)

        if "wcvp_family" in providers_needed:
            merged_updates.update(run_family_provider(species))

        if "llm" in providers_needed and llm_client is not None:
            failures_before = _llm_failures()
            try:
                updates = run_llm_provider(species, llm_client, print_llm_context=args.print_llm_context)
            except LLMUnavailable as exc:
                # What is done is on disk before the run dies; the species the
                # model could not be reached for is logged as failed, not asked.
                record_asked(args.asked_log, species, "llm_failed", [])
                _write_table(list(rows_by_species.values()), args.output)
                raise SystemExit(f"[abort] {exc} (checkpoint written to {args.output})")
            if not updates:
                status = "llm_failed" if _llm_failures() > failures_before else "no_sources"
                llm_failures += status == "llm_failed"
            merged_updates.update(updates)

        if "photo_colors" in providers_needed and merged_updates.get("foliage_colors") is None:
            merged_updates.update(run_photo_colors_provider(rows_by_species[species]))

        if args.only_requested:
            merged_updates = {f: v for f, v in merged_updates.items() if f in target_fields}

        updated_row, changed = apply_provider_updates(
            rows_by_species[species],
            merged_updates,
            frozenset(target_fields) if args.overwrite_existing else frozenset(),
        )
        if changed:
            rows_by_species[species] = updated_row
            update_count += 1
            print(f"    [updated] {', '.join(changed)}", file=sys.stderr)
            if args.print_llm_context:
                for field in changed:
                    print(
                        f"      [value] {field}={format_debug_value(updated_row.get(field))}",
                        file=sys.stderr,
                    )
        else:
            print("    [no change]", file=sys.stderr)
        record_asked(args.asked_log, species, status, changed)

        # Periodic checkpoint
        if args.flush_every and (i + 1) % args.flush_every == 0:
            _write_table(list(rows_by_species.values()), args.output)
            print(f"  [checkpoint] {i + 1} processed, {update_count} updated → {args.output}", file=sys.stderr)

    # Final write
    _write_table(list(rows_by_species.values()), args.output)
    print(f"\n[info] wrote {len(rows_by_species)} rows ({update_count} updated) → {args.output}", file=sys.stderr)
    if llm_failures:
        print(f"[info] {llm_failures} LLM call(s) failed; --retry-failed asks those again", file=sys.stderr)

    if args.upload:
        publish(list(rows_by_species.values()), target_fields, args.output)


def _llm_failures() -> int:
    from enrichment import _tree_enrichment_llm

    return _tree_enrichment_llm._consecutive_failures


def publish(rows: list[dict], fields: list[str], output: str) -> None:
    """Upload *rows* as the published table, adding to it and never taking away.

    The published table is read again here and is the base
    (`rebase_on_published`): a run takes hours, and whatever the daily job or
    the admin form published meanwhile is kept, row for row and value for
    value.  Then the result is checked against that same read
    (`regressions`), and against the row count the job's own stale-checkpoint
    guard reads, before `upload_to_gcs` uploads and reads back.  A check that
    fails leaves the file on disk and uploads nothing.
    """
    published = load_full_table(ENRICHMENT_PARQUET).to_pylist()
    rebased, gained = rebase_on_published(rows, published, fields)
    for field in fields:
        print(f"[publish] {field}: +{gained[field]} value(s)", file=sys.stderr)
    problems = regressions(rebased, published)
    if problems or len(rebased) < len(published):
        _write_table(rebased, output)
        raise SystemExit(
            f"[abort] {output} would lose published data; nothing uploaded:\n  "
            + "\n  ".join(problems or [f"{len(rebased)} rows against {len(published)} published"])
        )
    if not any(gained.values()):
        print("[publish] nothing to add to the published table; not uploading", file=sys.stderr)
        return
    _write_table(rebased, output)
    print(f"[publish] wrote {len(rebased)} rows → {output}", file=sys.stderr)
    _te.assert_checkpoint_is_not_stale(output)
    upload_to_gcs(output, ENRICHMENT_GCS_URI)


def _write_table(rows: list[dict], path: str) -> None:
    """Rebuild is_complete and write the table to *path*."""
    import datetime

    schema_names = {f.name for f in SCHEMA}

    cleaned: list[dict] = []
    for row in rows:
        r = {k: v for k, v in row.items() if k in schema_names}
        # Recompute is_complete from current field population
        r["is_complete"] = _recompute_is_complete(r)
        # Ensure enriched_at is set
        if r.get("enriched_at") is None:
            r["enriched_at"] = datetime.datetime.now(tz=datetime.timezone.utc)
        cleaned.append(r)

    table = with_packed_shades(pa.Table.from_pylist(cleaned, schema=SCHEMA))
    pq.write_table(table, path)


def _recompute_is_complete(row: dict) -> bool:
    """Mirror the SQL completeness expression from tree_enrichment.py."""
    return bool(
        row.get("common_names")
        and row.get("is_evergreen") is not None
        and row.get("mature_height_max_ft") is not None
        and row.get("canopy_spread_max_ft") is not None
        and row.get("growth_rate") is not None
        and row.get("drought_tolerance") is not None
        and row.get("tree_form") is not None
    )


if __name__ == "__main__":
    main()
