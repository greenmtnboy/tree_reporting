#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pillow", "instructor[litellm]", "duckdb", "google-genai", "jsonref", "pytrilogy>=0.3.391", "pydantic", "google-cloud-storage"]
# ///

import sys
import os
import argparse
import json as _json
import time as _time
import urllib.request as _urllib_request
import urllib.parse as _urllib_parse
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import requests
import duckdb
from datetime import datetime, timezone
from random import randint
from enrichment.ecoregion_matcher import (
    EcoregionReference,
    build_native_range_evidence as build_native_range_evidence_for_entries,
    make_ecoregion_reference,
    select_ecoregion_candidates as select_ecoregion_candidates_from_evidence,
)
from shared.ecoregions import (
    LAYER_QUERY_URL,
    REMOTE_ECOREGION_PARQUET,
)
from enrichment._tree_shared import (
    ENRICHMENT_PARQUET,
    ENRICHMENT_GCS_URI,
    TREE_INFO_PARQUET,
    ENRICHMENT_COMPLETE_SQL,
    REENRICH_INCOMPLETE_BEFORE,
    SKIP_SPECIES,
    SPECIES_EXCLUSION_SQL,
    SPECIES_SENTINELS,
    is_enrichable_species,
    published_species_keys,
    purge_non_taxa,
    purge_unreachable_keys,
    normalize_common_names,
    with_normalized_common_names,
    with_species_aliases,
    with_sentinel_rows,
    should_skip_species,
)
from enrichment._tree_enrichment_helpers import (
    build_inat_lookup_candidates,
    compute_is_complete,
    convert_length_range_to_feet,
    map_tree_form,
    map_wikipedia_lookup,
    normalize_bloom_months,
    normalize_hex_color,
    normalize_hex_colors,
    normalize_growth_rate,
    parse_lifespan_range,
    parse_scientific_name,
    split_scientific_parts,
)
from enrichment._foliage_colors import with_hero_foliage, with_hero_season, with_marker_foliage
from enrichment._shade_palette import PACKED_FIELDS, assert_packed_shades, with_packed_shades
from enrichment._tree_enrichment_llm import (
    DEFAULT_INSTRUCTOR_MODEL,
    DEFAULT_VERTEX_LOCATION,
    DEFAULT_VERTEX_PROJECT,
    LLMUnavailable,
    create_instructor_client,
    debug_print_source_details,
    normalize_instructor_model_name,
    parse_enrichment_from_text_v2,
)
from enrichment._tree_enrichment_models import TreeEnrichment
from enrichment._tree_enrichment_sources import (
    SourceTexts,
    build_reference_text,
    gather_source_texts,
    prefetch_wcvp,
    source_labels,
    wcvp_family,
    with_wcvp_family,
)

# ── iNaturalist photo fetching ─────────────────────────────────────────────────

_INAT_BASE = "https://api.inaturalist.org/v1"
_INAT_ACCEPTABLE_LICENSES: frozenset[str] = frozenset({"cc0", "cc-by", "cc-by-sa", "cc-by-nc", "cc-by-nc-sa"})


def _inat_get(path: str, params: dict) -> dict:
    url = f"{_INAT_BASE}{path}?{_urllib_parse.urlencode(params)}"
    req = _urllib_request.Request(url, headers={"User-Agent": "tree-enrichment/1.0"})
    with _urllib_request.urlopen(req, timeout=15) as resp:
        return _json.loads(resp.read())


def inat_rank_for(query_name: str) -> str:
    """The iNat rank a scientific name is searched at: a one-word name is a genus."""
    return "genus" if len(query_name.split()) == 1 else "species,hybrid"


def resolve_inat_taxon(query_name: str, rank: str | None = None) -> dict | None:
    """The iNat plant taxon `query_name` names, or None.

    A genus row (`Tilia`, `Pyrus`) has to be searched at genus rank.  Searched
    as a species, iNat answers with whichever species' text matches best -- the
    firebug *Pyrrhocoris apterus* for `Tilia`, *Sorbus aucuparia* for `Pyrus` --
    and that is the photo the row shipped with.  Only plants are accepted, so a
    name shared with an animal never resolves to it.
    """
    data = _inat_get("/taxa", {"q": query_name, "rank": rank or inat_rank_for(query_name), "per_page": 5})
    results = [r for r in data.get("results", []) if r.get("iconic_taxon_name") == "Plantae"]
    if not results:
        return None
    wanted = {query_name.lower(), query_name.lower().replace(" x ", " × ")}
    return next((r for r in results if r.get("name", "").lower() in wanted), results[0])


def _fetch_inat_photo_for_query(query_name: str) -> tuple[int | None, str | None, str | None, str | None]:
    taxon = resolve_inat_taxon(query_name)
    if taxon is None:
        return None, None, None, None

    taxon_id: int = taxon["id"]

    dp = taxon.get("default_photo")
    if dp and dp.get("license_code") in _INAT_ACCEPTABLE_LICENSES:
        return taxon_id, dp.get("medium_url"), dp.get("license_code"), dp.get("attribution")

    license_param = ",".join(sorted(_INAT_ACCEPTABLE_LICENSES))
    obs_data = _inat_get("/observations", {
        "taxon_id": taxon_id,
        "photos": "true",
        "quality_grade": "research",
        "license": license_param,
        "photo_license": license_param,
        "per_page": 5,
        "order_by": "votes",
    })
    for obs in obs_data.get("results", []):
        for photo in obs.get("photos", []):
            lic = photo.get("license_code")
            if lic in _INAT_ACCEPTABLE_LICENSES:
                url = photo["url"].replace("square", "medium")
                return taxon_id, url, lic, photo.get("attribution")

    return taxon_id, None, None, None


def fetch_inat_photo(scientific_name: str) -> tuple[int | None, str | None, str | None, str | None]:
    """Return (taxon_id, photo_url, photo_license, photo_attribution).

    Tries the curated taxon default photo first; falls back to the best
    research-grade observation photo with an acceptable open license.
    Returns (None, None, None, None) on any network failure or when no
    acceptable-license photo exists.
    """
    try:
        candidates = build_inat_lookup_candidates(scientific_name)
        fallback_result: tuple[int | None, str | None, str | None, str | None] | None = None
        for idx, candidate in enumerate(candidates):
            taxon_id, photo_url, photo_license, photo_attribution = _fetch_inat_photo_for_query(candidate)
            if photo_url:
                if idx > 0:
                    print(
                        f"    [inat] fallback photo lookup {scientific_name!r} -> {candidate!r}",
                        file=sys.stderr,
                    )
                return taxon_id, photo_url, photo_license, photo_attribution
            if fallback_result is None and taxon_id is not None:
                fallback_result = (taxon_id, photo_url, photo_license, photo_attribution)

        if fallback_result is not None:
            return fallback_result
        return None, None, None, None

    except Exception as exc:
        print(f"    [inat] failed for {scientific_name!r}: {exc}", file=sys.stderr)
        return None, None, None, None


# ── External data sources ───────────────────────────────────────────────────────

_ECOREGION_CACHE: list[EcoregionReference] | None = None


def load_ecoregion_references() -> list[EcoregionReference]:
    global _ECOREGION_CACHE
    if _ECOREGION_CACHE is not None:
        return _ECOREGION_CACHE

    rows: list[tuple[int, str, str | None, str | None]] = []

    conn = duckdb.connect()
    try:
        try:
            rows = conn.execute(
                """
                SELECT
                    ecoregion_id,
                    ecoregion_name,
                    realm,
                    biome
                FROM read_parquet(?)
                WHERE ecoregion_id IS NOT NULL
                ORDER BY ecoregion_id
                """,
                [REMOTE_ECOREGION_PARQUET],
            ).fetchall()
        except Exception:
            rows = []
    finally:
        conn.close()

    if not rows:
        try:
            response = requests.get(
                LAYER_QUERY_URL,
                params={
                    "where": "ECO_ID IS NOT NULL AND ECO_ID > 0",
                    "outFields": "ECO_ID,ECO_NAME,REALM,BIOME_NAME",
                    "returnGeometry": "false",
                    "orderByFields": "ECO_ID",
                    "f": "json",
                },
                timeout=120,
            )
            response.raise_for_status()
            payload = response.json()
            rows = [
                (
                    int(feature["attributes"]["ECO_ID"]),
                    feature["attributes"]["ECO_NAME"],
                    feature["attributes"].get("REALM"),
                    feature["attributes"].get("BIOME_NAME"),
                )
                for feature in payload.get("features", [])
                if feature.get("attributes", {}).get("ECO_ID") is not None
            ]
        except Exception:
            rows = []

    _ECOREGION_CACHE = [
        make_ecoregion_reference(
            ecoregion_id=ecoregion_id,
            ecoregion_name=ecoregion_name,
            realm=realm,
            biome=biome,
        )
        for ecoregion_id, ecoregion_name, realm, biome in rows
    ]
    return _ECOREGION_CACHE


def build_native_range_evidence(texts: SourceTexts, reference_text: str) -> str:
    return build_native_range_evidence_for_entries(
        [
            ("Wikipedia", texts.wikipedia),
            ("WCVP", texts.wcvp),
            ("GBIF", texts.gbif),
            ("SelecTree", texts.selectree),
        ],
        reference_text,
    )


def select_ecoregion_candidates(native_range_evidence: str, limit: int = 40) -> list[EcoregionReference]:
    return select_ecoregion_candidates_from_evidence(
        native_range_evidence,
        load_ecoregion_references(),
        limit=limit,
    )


def run_standalone_debug(q_species: str, client) -> int:
    scientific_name = parse_scientific_name(q_species)
    if not scientific_name:
        print("[debug] empty species", file=sys.stderr)
        return 2

    wiki_name = map_wikipedia_lookup(scientific_name)
    print(f"[debug] input: {q_species}", file=sys.stderr)
    print(f"[debug] scientific_name: {scientific_name}", file=sys.stderr)
    print(f"[debug] wikipedia_lookup: {wiki_name}", file=sys.stderr)

    texts = gather_source_texts(scientific_name, wiki_name)
    labels = source_labels(texts)
    native_range_evidence = build_native_range_evidence(texts, build_reference_text(texts))
    ecoregion_candidates = select_ecoregion_candidates(native_range_evidence)
    if labels:
        print(f"[debug] sources: {', '.join(labels)}", file=sys.stderr)
    else:
        print("[debug] sources: none", file=sys.stderr)
    print(f"[debug] ecoregion shortlist count: {len(ecoregion_candidates)}", file=sys.stderr)

    debug_print_source_details(texts)

    reference_text = build_reference_text(texts)
    print(f"[debug] combined_reference_chars: {len(reference_text)}", file=sys.stderr)

    enrichment = parse_enrichment_from_text_v2(
        scientific_name,
        wiki_name,
        texts,
        client,
        native_range_evidence,
        ecoregion_candidates,
        print_full_context=True,
    )
    if enrichment is None:
        print("[debug] enrichment: none", file=sys.stderr)
        return 1

    is_complete, missing = compute_is_complete(enrichment)
    print("[debug] parsed enrichment JSON:", file=sys.stderr)
    print(enrichment.model_dump_json(indent=2), file=sys.stderr)
    if is_complete:
        print("[debug] completeness: complete", file=sys.stderr)
    else:
        print(f"[debug] completeness: incomplete; missing: {', '.join(missing)}", file=sys.stderr)
    return 0


# ── Enrichment ─────────────────────────────────────────────────────────────────

def keep_shortlisted_ecoregions(enrichment: TreeEnrichment | None, shortlist: list[EcoregionReference]) -> TreeEnrichment | None:
    """Drop every ecoregion id the model returned that was not on its shortlist.

    The prompt says to choose only from the shortlist, and with no shortlist
    lets the model answer when "the evidence is exceptionally clear" -- which
    is an id recalled from memory, a number nothing checks.  The shortlist is
    matched from Kew's areas, so an id outside it has no evidence behind it.
    """
    if enrichment is None or not enrichment.native_ecoregions:
        return enrichment
    allowed = {candidate.ecoregion_id for candidate in shortlist}
    kept = [i for i in enrichment.native_ecoregions if i in allowed]
    if len(kept) != len(enrichment.native_ecoregions):
        print(
            f"    [ecoregions] dropped {len(enrichment.native_ecoregions) - len(kept)} id(s) not on the shortlist",
            file=sys.stderr,
        )
        enrichment.native_ecoregions = kept
    return enrichment


def enrich_species(
    q_species: str,
    client,
    print_full_context: bool = False,
    shortlisted_ecoregions_only: bool = False,
) -> TreeEnrichment | None:
    scientific_name = parse_scientific_name(q_species)
    if not scientific_name:
        return None
    
    wiki_name = map_wikipedia_lookup(scientific_name)

    # Gather text from all available sources
    texts = gather_source_texts(scientific_name, wiki_name)
    labels = source_labels(texts)

    if not labels:
        print(
            f"  [skip] no content found for {scientific_name!r} (lookup: {wiki_name!r})",
            file=sys.stderr,
        )
        return None

    print(f"    [sources] {', '.join(labels)}", file=sys.stderr)
    native_range_evidence = build_native_range_evidence(texts, build_reference_text(texts))
    ecoregion_candidates = select_ecoregion_candidates(native_range_evidence)
    if ecoregion_candidates:
        print(f"    [ecoregions] shortlist={len(ecoregion_candidates)}", file=sys.stderr)
    enrichment = parse_enrichment_from_text_v2(
        scientific_name,
        wiki_name,
        texts,
        client,
        native_range_evidence,
        ecoregion_candidates,
        print_full_context=print_full_context,
    )
    if shortlisted_ecoregions_only:
        return keep_shortlisted_ecoregions(enrichment, ecoregion_candidates)
    return enrichment


# ── Species list ───────────────────────────────────────────────────────────────

def get_all_species() -> list[str]:
    """Return all distinct species values from the tree dataset."""
    conn = duckdb.connect()
    try:
        rows = conn.execute(
            f"""
            SELECT DISTINCT species
            FROM read_parquet(?)
            WHERE {SPECIES_EXCLUSION_SQL}
            ORDER BY species
            """,
            [TREE_INFO_PARQUET],
        ).fetchall()
        return [row[0] for row in rows if is_enrichable_species(row[0])]
    finally:
        conn.close()


_NEW_COMPLETENESS_EXPR = """
    (common_names IS NOT NULL
     AND array_length(common_names) > 0
     AND is_evergreen IS NOT NULL
     AND mature_height_max_ft IS NOT NULL
     AND canopy_spread_max_ft IS NOT NULL
     AND growth_rate IS NOT NULL
     AND drought_tolerance IS NOT NULL
     AND tree_form IS NOT NULL)
""".strip()

def parquet_exists(source: str) -> bool:
    """Return True if *source* (local path or https URL) points to an existing parquet file."""
    if source.startswith("http://") or source.startswith("https://"):
        resp = requests.head(source, timeout=10)
        return resp.status_code == 200
    return os.path.exists(source)


def get_already_enriched(source: str = ENRICHMENT_PARQUET) -> set[str]:
    """Return the set of species names already present in *source* (local path or https URL).

    Returns an empty set only if the file does not exist. Raises on any other error.
    """
    if not parquet_exists(source):
        return set(SKIP_SPECIES)
    conn = duckdb.connect()
    try:
        rows = conn.execute(
            """
            SELECT species
            FROM read_parquet(?)
            WHERE species IS NOT NULL
            """,
            [source],
        ).fetchall()
        return {row[0] for row in rows}.union(SKIP_SPECIES)
    finally:
        conn.close()


# A ceiling on one invocation, so a run started by `trilogy refresh` cannot
# turn into an unbounded LLM bill on a day when a city publishes a few thousand
# new species.  It used to be a bare `if counter>250: break` with no message,
# which is a silent cap: the run exits 0 having quietly done a fraction of the
# work, and nothing says so.  It now says so.
MAX_SPECIES_PER_RUN = 250

# The run emits its table only at the end, so a run the platform kills at the
# job's timeout (3600 s, data/trilogy.toml) publishes nothing. A species takes
# ~15 s with a working model -- sources, the call, a retry, the photo -- so the
# 250 cap alone would overrun it. Stop sourcing new species past this many
# seconds and publish what is done; the rest stays queued for the next tick.
DEFAULT_TIME_BUDGET_S = int(os.getenv("TREE_ENRICHMENT_TIME_BUDGET_S", "2700"))


def assert_checkpoint_is_not_stale(path: str) -> None:
    """Refuse to resume from a checkpoint that holds less than the published table.

    Local mode reads `--output` in preference to GCS and uploads the result at
    the end, so a stale file there does not merely get ignored -- it *replaces*
    the published table with its own contents.  `--output` defaults to
    `tree_enrichment.parquet` in the working directory, and a months-old one
    with a third of the rows was sitting there gitignored, one default
    invocation away from reverting every city's species labels.

    A checkpoint written by a real run is always a superset of what it read, so
    fewer rows than the remote means it is not this run's checkpoint at all.
    """
    remote_rows = _row_count(ENRICHMENT_PARQUET)
    local_rows = _row_count(path)
    if remote_rows is None or local_rows is None or local_rows >= remote_rows:
        return
    raise SystemExit(
        f"[abort] {path} holds {local_rows} rows but the published table has "
        f"{remote_rows}. Local mode uploads this file at the end, so resuming "
        f"from it would drop {remote_rows - local_rows} rows from every city's "
        f"species labels. Delete it, or pass a fresh --output path."
    )


def _row_count(source: str) -> int | None:
    if not parquet_exists(source):
        return None
    conn = duckdb.connect()
    try:
        return conn.execute("SELECT count(*) FROM read_parquet(?)", [source]).fetchone()[0]
    except Exception:
        return None
    finally:
        conn.close()


def get_incomplete_species(source: str = ENRICHMENT_PARQUET) -> set[str]:
    """Species whose row exists but is missing what the freshness probe wants.

    `get_already_enriched` answers "is there a row", which is not the same
    question.  226 species had a row with a null `common_names` and were
    therefore never revisited, while the probe -- which wants a common name --
    reported them missing on every run.  The two now read the same definition
    of complete, so what the probe reports is what the next run picks up.

    Bounded by REENRICH_INCOMPLETE_BEFORE: a row rewritten today falls out of
    scope, so a species the model cannot name is retried once, not for ever.
    """
    if not parquet_exists(source):
        return set()
    conn = duckdb.connect()
    try:
        rows = conn.execute(
            f"""
            SELECT species
            FROM read_parquet(?)
            WHERE species IS NOT NULL
              AND NOT ({ENRICHMENT_COMPLETE_SQL})
              AND (enriched_at IS NULL OR enriched_at < ?)
            """,
            [source, REENRICH_INCOMPLETE_BEFORE],
        ).fetchall()
    finally:
        conn.close()
    # A sentinel's row is authored, not enriched -- see purge_non_taxa.
    return {row[0] for row in rows} - set(SKIP_SPECIES)


def _pa_type_to_duckdb_sql(t: pa.DataType) -> str:
    """Convert a PyArrow type to the equivalent DuckDB SQL type string."""
    if pa.types.is_boolean(t):
        return "BOOLEAN"
    if pa.types.is_int32(t):
        return "INTEGER"
    if pa.types.is_int64(t):
        return "BIGINT"
    if pa.types.is_float32(t) or pa.types.is_float16(t):
        return "FLOAT"
    if pa.types.is_float64(t):
        return "DOUBLE"
    if pa.types.is_string(t) or pa.types.is_large_string(t):
        return "VARCHAR"
    if pa.types.is_timestamp(t):
        return "TIMESTAMPTZ" if t.tz else "TIMESTAMP"
    if pa.types.is_date(t):
        return "DATE"
    if pa.types.is_list(t):
        inner = _pa_type_to_duckdb_sql(t.value_type)
        return f"{inner}[]"
    return "VARCHAR"


def load_existing_table(source: str) -> pa.Table | None:
    """Load the full enrichment parquet from *source*.

    Returns None only if the file does not exist. Raises on any other error.
    Column patching is schema-driven: any column in SCHEMA missing from the
    source parquet is synthesised as ``CAST(NULL AS <type>)`` so the query
    never fails when the parquet predates a schema addition.
    """
    if not parquet_exists(source):
        return None
    conn = duckdb.connect()
    try:
        try:
            col_rows = conn.execute(
                "SELECT column_name FROM (DESCRIBE SELECT * FROM read_parquet(?)) LIMIT 200",
                [source],
            ).fetchall()
            existing_cols = {row[0] for row in col_rows}
        except Exception:
            existing_cols = set()

        schema_field_map = {f.name: f.type for f in SCHEMA}

        def _col(name: str) -> str:
            if name in existing_cols:
                return name
            sql_type = _pa_type_to_duckdb_sql(schema_field_map[name])
            return f"CAST(NULL AS {sql_type}) AS {name}"

        # Build column list from SCHEMA — is_complete is always recomputed
        data_cols = ", ".join(
            _col(f.name) for f in SCHEMA
            if f.name not in ("is_complete", "enriched_at")
        )
        table = conn.execute(
            f"""
            SELECT
              {data_cols},
              {_NEW_COMPLETENESS_EXPR} AS is_complete,
              {_col("enriched_at")}
            FROM read_parquet(?)
            """,
            [source],
        ).to_arrow_table()
    except Exception as exc:
        raise RuntimeError(f"load_existing_table({source!r}) failed: {exc}") from exc
    finally:
        conn.close()

    # Drop any extra columns not in SCHEMA (e.g. legacy icon_rgba_b64/width/height)
    schema_names = {f.name for f in SCHEMA}
    extra = [name for name in table.schema.names if name not in schema_names]
    if extra:
        table = table.drop(extra)

    # Cast to canonical SCHEMA — normalizes list child field names (DuckDB emits 'l', PyArrow uses 'item')
    # and ensures all column types match exactly before concat.
    table = table.cast(SCHEMA)

    # purge_non_taxa strips every sentinel row the parquet held; with_sentinel_rows
    # puts the authored ones back, so both the checkpoint and the final merge
    # carry them. On a first run there is no parquet to load and they arrive on
    # the run after — there is nothing to join to yet either.
    #
    # with_hero_foliage goes before the alias step so an alias row inherits
    # the accepted row's shades; it fills only what is null, so a value the
    # model or the form wrote is kept. with_marker_foliage then holds every
    # leaf shade, whoever wrote it, to the lightness a map marker can show.
    #
    # with_wcvp_family goes before the alias step for the same reason: an
    # alias row takes its family from the accepted row. It too fills only
    # what is null, so a family a reviewer typed in the form is kept.
    #
    # purge_unreachable_keys runs *after* with_species_aliases and not before:
    # the alias step is what decides which old spellings are still joined to,
    # and one of its branches re-keys a row rather than dropping it. Ordered
    # the other way it would delete enrichment the table already has.
    # with_packed_shades last: its palettes span every shade the table holds.
    return with_packed_shades(with_sentinel_rows(
        purge_unreachable_keys(
            with_species_aliases(
                with_wcvp_family(with_marker_foliage(with_hero_season(with_hero_foliage(with_normalized_common_names(purge_non_taxa(table))))))
            ),
            published=published_species_keys(),
        )
    ))


def merge_with_existing(existing: pa.Table | None, new_rows: list[dict]) -> pa.Table:
    """Merge *new_rows* into *existing*, adding only new species (no replacements expected)."""
    new_table = build_table(new_rows)
    existing_count = len(existing) if existing is not None else 0
    print(
        f"[merge] existing={existing_count} | new={len(new_rows)} | expected_total={existing_count + len(new_rows)}",
        file=sys.stderr,
    )
    if existing is None or existing_count == 0:
        return new_table
    re_processed = pa.array([row["species"] for row in new_rows], type=pa.string())
    is_re_processed = pc.fill_null(pc.is_in(existing.column("species"), re_processed), False)
    overlap = pc.sum(is_re_processed).as_py() or 0
    if overlap > 0:
        # A re-enriched species replaces its row rather than joining it.
        # `species` is the grain of this table and the join key from every tree
        # row, so two rows for one species would double every tree carrying it.
        print(f"[merge] replacing {overlap} re-enriched row(s)", file=sys.stderr)
        existing = existing.filter(pc.invert(is_re_processed))
    merged = pa.concat_tables([existing, new_table])
    print(f"[merge] result={len(merged)} rows", file=sys.stderr)
    expected = existing_count - overlap + len(new_rows)
    if len(merged) != expected:
        raise RuntimeError(
            f"merge_with_existing: expected {expected} rows after concat "
            f"({existing_count} existing − {overlap} replaced + {len(new_rows)} new), "
            f"got {len(merged)}"
        )
    return merged


def assert_published_matches(local_path: str) -> None:
    """Read the object back and check it is what we just wrote.

    This table is the join target for every tree row in fourteen cities, and an
    upload that lands short is invisible: the script reports the row count it
    *wrote*, the run exits 0, and the damage only shows up as null common names
    on the map. It has already happened once -- a run that wrote 7,485 rows
    published 7,481, dropping exactly the four sentinels, which is the one class
    of row nothing else would re-create.

    Row count and the sentinel set, because those are the two invariants the
    rest of the pipeline depends on and both are cheap to check.
    """
    published = ENRICHMENT_GCS_URI.replace(
        "gs://", "https://storage.googleapis.com/"
    ) + f"?cb={randint(0, 2**32)}"
    conn = duckdb.connect()
    try:
        local_rows, local_sentinels = _shape(conn, local_path)
        remote_rows, remote_sentinels = _shape(conn, published)
    finally:
        conn.close()

    if (local_rows, local_sentinels) == (remote_rows, remote_sentinels):
        print(f"[verify] published {remote_rows} rows, sentinels intact", file=sys.stderr)
        return
    raise RuntimeError(
        f"published object does not match what was written: "
        f"{local_rows} rows / sentinels {sorted(local_sentinels)} locally, "
        f"{remote_rows} rows / sentinels {sorted(remote_sentinels)} published. "
        f"The local file at {local_path} is the good copy - re-upload it."
    )


def _shape(conn, source: str) -> tuple[int, set[str]]:
    rows = conn.execute("SELECT count(*) FROM read_parquet(?)", [source]).fetchone()[0]
    sentinels = {
        row[0]
        for row in conn.execute(
            "SELECT species FROM read_parquet(?) WHERE species IN "
            "(SELECT unnest(?))",
            [source, sorted(SPECIES_SENTINELS)],
        ).fetchall()
    }
    return rows, sentinels


def upload_to_gcs(local_path: str, gcs_uri: str) -> None:
    """Upload *local_path* to *gcs_uri* using the google-cloud-storage Python library."""
    from google.cloud import storage as gcs

    assert_packed_shades(pq.read_table(local_path))
    print(f"[info] uploading {local_path} → {gcs_uri}", file=sys.stderr)
    # Parse gs://bucket/path
    if not gcs_uri.startswith("gs://"):
        raise ValueError(f"expected gs:// URI, got {gcs_uri!r}")
    without_scheme = gcs_uri[len("gs://"):]
    bucket_name, _, blob_name = without_scheme.partition("/")

    client = gcs.Client()
    bucket = client.bucket(bucket_name)
    blob = bucket.blob(blob_name)
    blob.upload_from_filename(local_path)
    print("[info] upload complete", file=sys.stderr)
    assert_published_matches(local_path)


# ── Arrow table ────────────────────────────────────────────────────────────────

SCHEMA = pa.schema([
    ("species",               pa.string()),
    ("genus",                 pa.string()),
    ("species_epithet",       pa.string()),
    ("family",                pa.string()),
    ("synonyms",              pa.list_(pa.string())),
    ("common_names",          pa.list_(pa.string())),
    ("description",           pa.string()),
    ("is_evergreen",          pa.bool_()),
    ("mature_height_min_ft",  pa.float32()),
    ("mature_height_max_ft",  pa.float32()),
    ("canopy_spread_min_ft",  pa.float32()),
    ("canopy_spread_max_ft",  pa.float32()),
    ("growth_rate",           pa.string()),
    ("lifespan_min_years",    pa.int32()),
    ("lifespan_max_years",    pa.int32()),
    ("drought_tolerance",     pa.string()),
    ("water_needs",           pa.string()),
    ("sun_exposure",          pa.list_(pa.string())),
    ("soil_preferences",      pa.list_(pa.string())),
    ("root_behavior",         pa.string()),
    ("coastal_tolerance",     pa.bool_()),
    ("salt_tolerance",        pa.bool_()),
    ("pollution_tolerance",   pa.string()),
    ("bloom_months",          pa.list_(pa.int32())),
    ("wildlife_value",        pa.string()),
    ("fire_risk",             pa.string()),
    ("tree_form",             pa.string()),
    ("usda_zone_min",         pa.int32()),
    ("usda_zone_max",         pa.int32()),
    ("native_ecoregions",     pa.list_(pa.int32())),
    ("photo_url",             pa.string()),
    ("photo_license",         pa.string()),
    ("photo_attribution",     pa.string()),
    ("trunk_photo_url",       pa.string()),
    ("trunk_photo_license",   pa.string()),
    ("trunk_photo_attribution", pa.string()),
    ("foliage_colors",        pa.list_(pa.string())),
    ("fall_foliage_colors",   pa.list_(pa.string())),
    ("trunk_color",           pa.string()),
    ("leaf_drop_timing",      pa.string()),
    ("leaf_out_timing",       pa.string()),
    # Packed from the shades above by every writer (enrichment/_shade_palette.py).
    *PACKED_FIELDS,
    ("is_complete",           pa.bool_()),
    ("enriched_at",           pa.timestamp("us", tz="UTC")),
])


def build_table(rows: list[dict]) -> pa.Table:
    return pa.Table.from_pylist(rows, schema=SCHEMA)


def emit(table: pa.Table) -> None:
    with pa.ipc.new_stream(sys.stdout.buffer, table.schema) as writer:
        writer.write_table(table)


# ── Main ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--debug-species",
        dest="debug_species",
        help="Run standalone parsing debug for a single species, e.g. \"Abutilon hybridum\"",
    )
    parser.add_argument(
        "--print-llm-context",
        action="store_true",
        help="Print full concatenated source text sent to the LLM for each processed species.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help=(
            "Process at most N species. Writes checkpoints to --output and uploads "
            "to GCS at the end. Reads progress from the local file instead of remote."
        ),
    )
    parser.add_argument(
        "--output",
        default="tree_enrichment.parquet",
        metavar="PATH",
        help="Local parquet checkpoint file used with --limit (default: tree_enrichment.parquet).",
    )
    parser.add_argument(
        "--flush-every",
        dest="flush_every",
        type=int,
        default=10,
        metavar="N",
        help="Write a checkpoint to --output every N successfully enriched species (default: 10).",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_INSTRUCTOR_MODEL,
        help=(
            "Instructor model to use for enrichment. Accepts either a full provider "
            f"model name or a Gemini shorthand (default: {DEFAULT_INSTRUCTOR_MODEL})."
        ),
    )
    parser.add_argument(
        "--vertex-project",
        dest="vertex_project",
        default=DEFAULT_VERTEX_PROJECT,
        help=f"Vertex AI project for instructor provider calls (default: {DEFAULT_VERTEX_PROJECT}).",
    )
    parser.add_argument(
        "--vertex-location",
        dest="vertex_location",
        default=DEFAULT_VERTEX_LOCATION,
        help=f"Vertex AI location for instructor provider calls (default: {DEFAULT_VERTEX_LOCATION}).",
    )
    parser.add_argument(
        "--time-budget",
        dest="time_budget",
        type=int,
        default=DEFAULT_TIME_BUDGET_S,
        metavar="SECONDS",
        help=(
            "Stop starting new species after this many seconds and publish what is "
            f"done (default: {DEFAULT_TIME_BUDGET_S}, TREE_ENRICHMENT_TIME_BUDGET_S)."
        ),
    )
    args = parser.parse_args()
    started = _time.monotonic()

    normalized_model = normalize_instructor_model_name(args.model)
    print(
        f"[info] instructor model={normalized_model} | "
        f"vertex_project={args.vertex_project} | vertex_location={args.vertex_location}",
        file=sys.stderr,
    )
    try:
        client = create_instructor_client(
            normalized_model,
            args.vertex_project,
            args.vertex_location,
        )
    except LLMUnavailable as exc:
        raise SystemExit(f"[abort] {exc}")

    if args.debug_species:
        raise SystemExit(run_standalone_debug(args.debug_species, client))

    # In local-refresh mode, read progress from the local checkpoint if it exists;
    # otherwise fall back to the remote parquet.
    local_mode = args.limit is not None
    if local_mode and os.path.exists(args.output):
        enrichment_source = args.output
        print(f"[info] local mode: reading progress from {args.output}", file=sys.stderr)
        assert_checkpoint_is_not_stale(args.output)
    else:
        enrichment_source = ENRICHMENT_PARQUET

    already_enriched = get_already_enriched(enrichment_source)
    # A row that exists but is missing a common name is not done -- it is the
    # reason the freshness probe never reported `true`.  Kept separate from
    # `already_enriched` so the per-species status below stays honest about
    # which of the two this is.
    incomplete = get_incomplete_species(enrichment_source)
    all_species = get_all_species()
    to_process = [
        s
        for s in all_species
        if parse_scientific_name(s) not in already_enriched
        or parse_scientific_name(s) in incomplete
    ]
    if local_mode:
        to_process = to_process[:args.limit]
    # Kew's checklist for the whole queue in a few scans, not one per species.
    prefetch_wcvp(parse_scientific_name(s) for s in to_process if s)

    print(
        f"[info] {len(all_species)} total species | "
        f"{len(already_enriched)} already enriched | "
        f"{len(incomplete)} incomplete | "
        f"{len(to_process)} to process",
        file=sys.stderr,
    )

    # Pre-load existing table once so every checkpoint flush is cheap.
    existing_table = load_existing_table(enrichment_source) if already_enriched else None
    if already_enriched and (existing_table is None or len(existing_table) == 0):
        raise RuntimeError(
            f"existing_table is empty/None but get_already_enriched() returned "
            f"{len(already_enriched)} species from {enrichment_source!r}. "
            f"load_existing_table() silently failed — check schema compatibility or URL reachability."
        )
    
    new_rows: list[dict] = []
    counter = 0
    for position, q_species in enumerate(to_process):
        if not q_species:
            continue
        if counter >= MAX_SPECIES_PER_RUN:
            print(
                f"[cap] stopping at {MAX_SPECIES_PER_RUN} species; "
                f"{len(to_process) - position} left in the queue for the next run",
                file=sys.stderr,
            )
            break
        elapsed = _time.monotonic() - started
        if elapsed > args.time_budget:
            print(
                f"[budget] stopping after {elapsed:.0f}s with {counter} species enriched; "
                f"{len(to_process) - position} left in the queue for the next run",
                file=sys.stderr,
            )
            break
        status = "re-enrich" if parse_scientific_name(q_species) in already_enriched else "new"
        print(f"{counter:03d}/{len(to_process):03d}  [{status}] {q_species}", file=sys.stderr)
        try:
            enrichment = enrich_species(q_species, client, print_full_context=args.print_llm_context)
        except LLMUnavailable as exc:
            # Exit non-zero: the platform shows a failed run's stderr and
            # drops a successful one's, so this is the only way it is seen.
            raise SystemExit(f"[abort] {exc}")
        if enrichment is None:
            continue
        counter += 1
        is_complete, missing = compute_is_complete(enrichment)
        if missing:
            print(f"    [incomplete] missing: {', '.join(missing)}", file=sys.stderr)
        else:
            print("    [complete]", file=sys.stderr)
        scientific_name = parse_scientific_name(q_species)
        genus, species_epithet = split_scientific_parts(scientific_name)
        lifespan_min_years, lifespan_max_years = parse_lifespan_range(enrichment.lifespan_years)
        mature_height_min_ft, mature_height_max_ft = convert_length_range_to_feet(
            enrichment.mature_height_min_value,
            enrichment.mature_height_max_value,
            enrichment.mature_height_unit,
        )
        canopy_spread_min_ft, canopy_spread_max_ft = convert_length_range_to_feet(
            enrichment.canopy_spread_min_value,
            enrichment.canopy_spread_max_value,
            enrichment.canopy_spread_unit,
        )
        bloom_months = normalize_bloom_months(enrichment.bloom_months)
        normalized_growth_rate = normalize_growth_rate(
            enrichment.growth_rate_min_value,
            enrichment.growth_rate_max_value,
            enrichment.growth_rate_unit,
            enrichment.growth_rate,
        )
        _, photo_url, photo_license, photo_attribution = fetch_inat_photo(scientific_name)
        _time.sleep(0.3)  # stay well under iNat 100 req/min limit
        new_rows.append({
            "species":              scientific_name,
            "genus":                genus,
            "species_epithet":      species_epithet,
            # Kew's, never the model's: the species' own record, else its
            # genus (wcvp_family). with_wcvp_family names on the next load
            # whatever is still null here.
            "family":               wcvp_family(scientific_name),
            # Filled from SPECIES_SYNONYMS on load (with_species_aliases), or
            # by hand in enrichment/admin/server.py; the model is not asked for it.
            "synonyms":             None,
            "common_names":         normalize_common_names(enrichment.common_names),
            "description":          enrichment.description.strip() if enrichment.description else None,
            "is_evergreen":         enrichment.is_evergreen,
            "mature_height_min_ft": mature_height_min_ft,
            "mature_height_max_ft": mature_height_max_ft,
            "canopy_spread_min_ft": canopy_spread_min_ft,
            "canopy_spread_max_ft": canopy_spread_max_ft,
            "growth_rate":          normalized_growth_rate,
            "lifespan_min_years":   lifespan_min_years,
            "lifespan_max_years":   lifespan_max_years,
            "drought_tolerance":    enrichment.drought_tolerance,
            "water_needs":          enrichment.water_needs,
            "sun_exposure":         enrichment.sun_exposure or None,
            "soil_preferences":     enrichment.soil_preferences or None,
            "root_behavior":        enrichment.root_behavior,
            "coastal_tolerance":    enrichment.coastal_tolerance,
            "salt_tolerance":       enrichment.salt_tolerance,
            "pollution_tolerance":  enrichment.pollution_tolerance,
            "bloom_months":         bloom_months,
            "wildlife_value":       enrichment.wildlife_value,
            "fire_risk":            enrichment.fire_risk,
            "tree_form":            map_tree_form(enrichment.tree_form),
            "usda_zone_min":        enrichment.usda_zone_min,
            "usda_zone_max":        enrichment.usda_zone_max,
            "native_ecoregions":    sorted(set(enrichment.native_ecoregions)) or None,
            "photo_url":            photo_url,
            "photo_license":        photo_license,
            "photo_attribution":    photo_attribution,
            # A full-tree view is hand-picked in enrichment/admin/server.py;
            # the legacy trunk_photo keys are kept for compatibility.
            "trunk_photo_url":      None,
            "trunk_photo_license":  None,
            "trunk_photo_attribution": None,
            # CSS hex, normalised; HERO_FOLIAGE fills any the model left empty on
            # the next load (with_hero_foliage), the leaf photo via backfill.py.
            "foliage_colors":       normalize_hex_colors(enrichment.foliage_colors),
            "fall_foliage_colors":  normalize_hex_colors(enrichment.fall_foliage_colors),
            "trunk_color":          normalize_hex_color(enrichment.trunk_color),
            "leaf_drop_timing":     enrichment.leaf_drop_timing,
            "leaf_out_timing":      enrichment.leaf_out_timing,
            "is_complete":          is_complete,
            "enriched_at":          datetime.now(tz=timezone.utc),
        })

        # Periodic checkpoint flush
        if local_mode and len(new_rows) % args.flush_every == 0:
            checkpoint = with_packed_shades(merge_with_existing(existing_table, new_rows))
            pq.write_table(checkpoint, args.output)
            print(
                f"  [checkpoint] {len(new_rows)} new rows written to {args.output}",
                file=sys.stderr,
            )
    
    merged = with_packed_shades(merge_with_existing(existing_table, new_rows))

    if existing_table is not None and len(existing_table) > 0 and new_rows:
        new_species_set = {row["species"] for row in new_rows}
        overlap = sum(1 for s in existing_table.column("species").to_pylist() if s in new_species_set)
        expected = len(existing_table) - overlap + len(new_rows)
        if len(merged) != expected:
            raise RuntimeError(
                f"Merge validation failed: expected {expected} rows "
                f"({len(existing_table)} existing − {overlap} re-processed + {len(new_rows)} new), "
                f"got {len(merged)}. "
                f"Existing rows were likely dropped due to a silent load failure."
            )

    if local_mode:
        pq.write_table(merged, args.output)
        print(f"[info] wrote {len(merged)} rows to {args.output}", file=sys.stderr)
        upload_to_gcs(args.output, ENRICHMENT_GCS_URI)
    else:
        emit(merged)
