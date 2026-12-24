import { REMOTE_TREES_BASE_URL, TREE_DATA_VERSION } from '../workers/parquetUrls'

// The files the summary page's charts read whole or nearly so: 5.4 MB between
// them. The dot map's cell summary (36 MB) is not one; its range reads stay.
export const SUMMARY_FILES = [
  'tree_rollup_species',
  'tree_rollup_crown',
  'tree_rollup_origin',
  'tree_rollup_year',
  'tree_rollup_dbh',
  'species_native_range',
  'tree_enrichment',
] as const

let warmed = false

/**
 * Pull the summary files into the HTTP cache while the resolver compiles.
 *
 * DuckDB-WASM reads with blocking requests, one query at a time, so each
 * file's first reader otherwise waits on the network with the others queued
 * behind it. Its range reads are then answered from the cached file. Not for
 * a phone: it is more bytes than the charts read there.
 */
export function warmSummaryFiles(): void {
  if (warmed) return
  warmed = true
  for (const name of SUMMARY_FILES) {
    // Only a warm-up: a file that fails here is read by the query as before.
    void fetch(`${REMOTE_TREES_BASE_URL}/${name}_v${TREE_DATA_VERSION}.parquet`)
      .then((response) => response.arrayBuffer())
      .catch(() => {})
  }
}
