import { DuckDBInstance, type DuckDBConnection } from '@duckdb/node-api'
import { applySqlParameters } from '../composables/sqlParameters'
import { isSpeciesSentinel } from '../data/species'
import {
  FIXTURE_ECOREGIONS,
  FIXTURE_SPECIES,
  FIXTURE_TREES,
  canopyArea,
  crownClass,
  dbhClass,
  fixtureFieldValue,
  nativeLocalityBucket,
  plantYear,
  sourceKind,
  type FixtureTree,
} from './dashboardFixtures'
import { cityContext, type DashboardQueryCase, type QueryState } from './dashboardQueryCatalog'

/**
 * Runs a compiled dashboard query against the fixtures.
 *
 * The resolver hands back SQL that reads the published Parquets over HTTPS. To
 * execute it locally the reads are repointed at seeded tables — the table is
 * created from the real Parquet's schema (`LIMIT 0`, which reads only the
 * footer) so a column the query selects can never be missing, then filled with
 * the fixture rows.
 *
 * This is the half that compiling cannot do: it proves the SQL parses and binds
 * in DuckDB, and that the filters actually restrict the rows rather than
 * evaluating against a fanned-out join.
 */

const PARQUET_READ = /read_parquet\('([^']+)'\)/g

type SeedKind = 'trees' | 'species' | 'ecoregions' | 'rollup' | 'city' | 'native_range' | 'empty'

type Seed = { kind: SeedKind; city?: string; grain?: string }

/**
 * Which fixture rows belong in the table standing in for this Parquet.
 *
 * A per-city Parquet gets only that city's trees. This is not tidiness: each
 * city's datasource asserts `complete where city = 'X'`, so the planner is
 * entitled to leave the city predicate out of the SQL entirely. Seeding another
 * city's rows into it would make a correct plan look like a dropped filter.
 */
function seedFor(url: string): Seed {
  const name = url.split('/').pop() ?? url
  if (name.includes('tree_enrichment')) return { kind: 'species' }
  if (name.includes('ecoregion_info')) return { kind: 'ecoregions' }
  if (name.includes('species_native_range')) return { kind: 'native_range' }
  if (name.includes('tree_rollup_city')) return { kind: 'city' }
  const summary = /^tree_rollup_([a-z_]+)_v\d+/.exec(name)
  if (summary) return { kind: 'rollup', grain: summary[1] }
  if (name.includes('full_tree_info')) return { kind: 'trees' }
  const perCity = /^([a-z]{5})_tree_info/.exec(name)
  if (perCity) return { kind: 'trees', city: perCity[1].toUpperCase() }
  if (name.includes('tree_info')) return { kind: 'trees' }
  return { kind: 'empty' }
}

function tableNameFor(url: string): string {
  const name = (url.split('/').pop() ?? url).replace(/\.parquet$/, '')
  return `seed_${name.replace(/[^A-Za-z0-9_]/g, '_')}`
}

function sqlLiteral(value: unknown): string {
  if (value == null) return 'NULL'
  if (typeof value === 'number') return String(value)
  if (typeof value === 'boolean') return value ? 'TRUE' : 'FALSE'
  if (Array.isArray(value)) return `[${value.map(sqlLiteral).join(', ')}]`
  return `'${String(value).replace(/'/g, "''")}'`
}

function rowsForSeed(seed: Seed): Array<Record<string, unknown>> {
  switch (seed.kind) {
    case 'trees':
      // Every published row is its own cluster's survivor and not reported
      // gone -- the city targets carry
      // `where tree_id = cluster_id and reported_missing = false`, so both
      // columns are tautologies in the parquet and the fixtures have to agree.
      // Seeding either null instead makes its half of the gate never true, and
      // every query in the suite returns zero rows rather than a wrong number.
      return FIXTURE_TREES
        .filter((tree) => !seed.city || tree.city === seed.city)
        .map((tree) => ({ ...tree, cluster_id: tree.tree_id, reported_missing: false }))
    case 'species':
      return FIXTURE_SPECIES as unknown as Array<Record<string, unknown>>
    case 'ecoregions':
      return FIXTURE_ECOREGIONS as unknown as Array<Record<string, unknown>>
    case 'rollup':
      // Each summary is the published trees grouped (data/raw/tree_rollups.preql),
      // so it is the fixture trees grouped: a chart the planner answers from it
      // must agree with one that counts.
      return rollupRows(seed.grain ?? 'species')
    case 'city':
      return cityRows()
    case 'native_range':
      return nativeRangeRows()
    case 'empty':
      return []
  }
}

/** DuckDB's round(x, digits): half away from zero. */
function roundTo(value: number | null, digits: number): number | null {
  if (value == null) return null
  const scale = 10 ** digits
  return (Math.sign(value) * Math.round(Math.abs(value) * scale)) / scale
}

/** The tree-level bucket columns each summary adds to (city, species); data/raw/tree_summary_grains.preql. */
function summaryGrain(grain: string, tree: FixtureTree): Record<string, unknown> {
  switch (grain) {
    case 'species':
      return {}
    case 'year':
      return { plant_year: plantYear(tree) }
    case 'dbh':
      return { dbh_class: dbhClass(tree) }
    case 'cell':
      return { map_cell_latitude: roundTo(tree.latitude, 3), map_cell_longitude: roundTo(tree.longitude, 3) }
    case 'coarse_cell':
      return { map_coarse_cell_latitude: roundTo(tree.latitude, 2), map_coarse_cell_longitude: roundTo(tree.longitude, 2) }
    case 'origin':
      return { source_kind: sourceKind(tree) }
    case 'crown':
      return { crown_class: crownClass(tree) }
    default:
      throw new Error(`No fixture rows for summary grain ${grain}`)
  }
}

function rollupRows(grain: string): Array<Record<string, unknown>> {
  type SummaryRow = Record<string, unknown> & { rollup_tree_count: number; rollup_canopy_area_m2?: number | null }
  const counts = new Map<string, SummaryRow>()
  for (const tree of FIXTURE_TREES) {
    const bucket = summaryGrain(grain, tree)
    const key = JSON.stringify([tree.city, tree.species, bucket])
    const row = counts.get(key) ?? { city: tree.city, species: tree.species, ...bucket, rollup_tree_count: 0 }
    row.rollup_tree_count += 1
    // The crown summary stores the crown area summed beside the count.
    if (grain === 'crown') {
      const area = canopyArea(tree)
      if (area != null) row.rollup_canopy_area_m2 = (row.rollup_canopy_area_m2 ?? 0) + area
    }
    counts.set(key, row)
  }
  return [...counts.values()]
}

/** `tree_rollup_city`: the mean position of each city's trees. */
function cityRows(): Array<Record<string, unknown>> {
  const sums = new Map<string, { lat: number; lon: number; n: number }>()
  for (const tree of FIXTURE_TREES) {
    if (tree.latitude == null || tree.longitude == null) continue
    const sum = sums.get(tree.city) ?? { lat: 0, lon: 0, n: 0 }
    sum.lat += tree.latitude
    sum.lon += tree.longitude
    sum.n += 1
    sums.set(tree.city, sum)
  }
  return [...sums].map(([city, sum]) => ({
    city,
    city_latitude: sum.lat / sum.n,
    city_longitude: sum.lon / sum.n,
  }))
}

/** `species_native_range`: each species' native ecoregions, and their distinct biomes and realms. */
function nativeRangeRows(): Array<Record<string, unknown>> {
  const ecoregions = new Map(FIXTURE_ECOREGIONS.map((entry) => [entry.ecoregion_id, entry]))
  const distinct = (values: Array<string | null | undefined>) =>
    [...new Set(values.filter((value): value is string => value != null))].sort()
  return FIXTURE_SPECIES.map((species) => {
    const native = species.native_ecoregions ?? null
    const matched = (native ?? []).map((id) => ecoregions.get(id)).filter((entry) => entry != null)
    return {
      species: species.species,
      native_ecoregions: native,
      native_biomes: native ? distinct(matched.map((entry) => entry.biome)) : null,
      native_realms: native ? distinct(matched.map((entry) => entry.realm)) : null,
    }
  })
}

export class FixtureDatabase {
  private constructor(
    private readonly instance: DuckDBInstance,
    private readonly connection: DuckDBConnection,
    // Keyed by URL and holding the in-flight promise, not the finished name:
    // the workers seed concurrently, and two of them racing to CREATE the same
    // table is a catalog error, not a duplicate row.
    private readonly seeded: Map<string, Promise<string>>,
  ) {}

  static async create(): Promise<FixtureDatabase> {
    const instance = await DuckDBInstance.create(':memory:')
    const connection = await instance.connect()
    return new FixtureDatabase(instance, connection, new Map())
  }

  /** Create (once) a seeded table mirroring the schema of the Parquet at `url`. */
  private ensureSeeded(url: string): Promise<string> {
    const existing = this.seeded.get(url)
    if (existing) return existing

    const pending = this.seed(url)
    this.seeded.set(url, pending)
    return pending
  }

  private async seed(url: string): Promise<string> {
    const table = tableNameFor(url)
    await this.connection.run(
      `CREATE TABLE ${table} AS SELECT * FROM read_parquet('${url}') LIMIT 0`,
    )
    const described = await this.connection.runAndReadAll(`DESCRIBE ${table}`)
    const columns = new Set(described.getRowObjects().map((row) => String(row.column_name)))

    for (const row of rowsForSeed(seedFor(url))) {
      const present = Object.keys(row).filter((column) => columns.has(column))
      if (present.length === 0) continue
      await this.connection.run(
        `INSERT INTO ${table} (${present.join(', ')}) VALUES (${present
          .map((column) => sqlLiteral(row[column]))
          .join(', ')})`,
      )
    }

    return table
  }

  /** Repoint every remote Parquet read at its seeded table and run the query. */
  async run(sql: string, parameters: Record<string, unknown>): Promise<Array<Record<string, unknown>>> {
    const urls = [...sql.matchAll(PARQUET_READ)].map((match) => match[1])
    let rewritten = sql
    for (const url of new Set(urls)) {
      const table = await this.ensureSeeded(url)
      rewritten = rewritten.split(`read_parquet('${url}')`).join(table)
    }

    const bound = applySqlParameters(rewritten, normalizeParameters(parameters))
    const result = await this.connection.runAndReadAll(bound)
    return result.getRowObjects() as Array<Record<string, unknown>>
  }

  close() {
    this.connection.closeSync()
    void this.instance
  }
}

/** Cross-filter bind maps arrive keyed with the leading colon; strip it. */
function normalizeParameters(parameters: Record<string, unknown>): Record<string, unknown> {
  const normalized: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(parameters)) {
    normalized[key.startsWith(':') ? key.slice(1) : key] = value
  }
  return normalized
}

/** The first token of a scientific name, matching `split(species, ' ')[1]`. */
function genusOf(species: string): string {
  return species.split(' ')[0] ?? species
}

/**
 * The fixture trees a page in this state should be counting. This is the
 * reference the executed results are checked against — the same question the
 * dashboard asks, answered without the planner.
 */
export function expectedTrees(state: QueryState): FixtureTree[] {
  const context = cityContext(state.city)
  return FIXTURE_TREES.filter((tree) => {
    if (state.city && tree.city !== state.city) return false
    if (state.country && tree.city.slice(0, 2) !== state.country) return false
    if (state.genus && genusOf(tree.species) !== state.genus) return false
    // A species carrying an apostrophe is filtered with LIKE clauses rather than
    // equality (see getSpeciesSqlFilter); the fixtures hold no such species, so
    // either form matches nothing but the exact binomial.
    if (state.species && tree.species !== state.species) return false
    for (const selection of state.crossFilters) {
      if (fixtureFieldValue(tree, selection.field, context) !== selection.value) return false
    }
    return true
  })
}

function numeric(value: unknown): number | null {
  if (typeof value === 'number') return value
  if (typeof value === 'bigint') return Number(value)
  return null
}

/**
 * Check an executed result against the fixtures. Returns a message when the
 * numbers are wrong, null when they are right.
 *
 * Three things are checked, and between them they cover what compiling cannot:
 * a query that returns more trees than exist has fanned out; a query that
 * returns the unfiltered count under a filter has lost the filter; and the dot
 * map's row count is the one place where the rows themselves, not an aggregate,
 * have to be right.
 */
export function checkResult(
  queryCase: DashboardQueryCase,
  rows: Array<Record<string, unknown>>,
): string | null {
  const expected = expectedTrees(queryCase.state)
  const id = queryCase.id.replace(/ \[.*\]$/, '')

  if (id === 'summary:total-trees' || id === 'species:sp-total-trees') {
    const actual = numeric(rows[0]?.total_trees) ?? 0
    if (actual !== expected.length) {
      return `total_trees = ${actual}, fixtures say ${expected.length}`
    }
  }

  if (id === 'summary:identified-trees') {
    const identified = expected.filter((tree) => !isSpeciesSentinel(tree.species)).length
    const actual = numeric(rows[0]?.identified_trees) ?? 0
    if (actual !== identified) {
      return `identified_trees = ${actual}, fixtures say ${identified}`
    }
  }

  // Crown area is the crowns summed as circles; the sized trees are the ones
  // with a crown width at all.
  if (id === 'summary:canopy-total' || id === 'species:sp-canopy-total') {
    const areas = expected.map(canopyArea).filter((area): area is number => area != null)
    const wanted = areas.reduce((sum, area) => sum + area, 0)
    const actual = numeric(rows[0]?.canopy_area) ?? 0
    if (Math.abs(actual - wanted) > 1e-6) {
      return `canopy_area = ${actual}, fixtures say ${wanted}`
    }
    const sized = numeric(rows[0]?.sized_trees) ?? 0
    if (sized !== areas.length) {
      return `sized_trees = ${sized}, fixtures say ${areas.length}`
    }
  }

  // The source split counts every tree once, and its identified part is the
  // trees whose species is a taxon.
  if (id === 'summary:tree-sources') {
    const identified = expected.filter((tree) => !isSpeciesSentinel(tree.species)).length
    const actual = rows.reduce((sum, row) => sum + (numeric(row.identified_count) ?? 0), 0)
    if (actual !== identified) {
      return `identified_count sums to ${actual}, fixtures say ${identified}`
    }
  }

  if (id === 'summary:unique-species') {
    const distinct = new Set(
      expected.map((tree) => tree.species).filter((species) => !isSpeciesSentinel(species)),
    )
    const actual = numeric(rows[0]?.unique_species) ?? 0
    if (actual !== distinct.size) {
      return `unique_species = ${actual}, fixtures say ${distinct.size}`
    }
  }

  // Of the identified trees, the share whose species' best match is the
  // city's own ecoregion or biome. An unidentified tree has no native range
  // and is in neither the numerator nor the denominator.
  if (id === 'summary:local-native-share') {
    const context = cityContext(queryCase.state.city)
    const identified = expected.filter((tree) => !isSpeciesSentinel(tree.species))
    const fits = identified.filter((tree) =>
      ['Native', 'Same biome, non-native'].includes(nativeLocalityBucket(tree, context) ?? ''),
    ).length
    const wanted = identified.length ? fits / identified.length : null
    const actual = numeric(rows[0]?.biome_fit_pct)
    if (wanted != null && (actual == null || Math.abs(actual - wanted) > 1e-6)) {
      return `biome_fit_pct = ${actual}, fixtures say ${wanted}`
    }
  }

  // One row per map cell, and every positioned tree in exactly one of them.
  if (id === 'summary:tree-dot-map' || id === 'species:tree-dot-map') {
    const digits = queryCase.state.city ? 3 : 2
    const positioned = expected.filter((tree) => tree.latitude != null && tree.longitude != null)
    const cells = new Set(positioned.map((tree) => `${roundTo(tree.latitude, digits)},${roundTo(tree.longitude, digits)}`))
    if (rows.length !== cells.size) {
      return `dot map returned ${rows.length} cells, fixtures say ${cells.size}`
    }
    const counted = rows.reduce((sum, row) => sum + (numeric(row.tree_count) ?? 0), 0)
    if (counted !== positioned.length) {
      return `dot map cells hold ${counted} trees, fixtures say ${positioned.length}`
    }
  }

  for (const row of rows) {
    const count = numeric(row.tree_count)
    if (count != null && count > expected.length) {
      return `tree_count = ${count} exceeds the ${expected.length} tree(s) the fixtures hold — the join fanned out`
    }
  }

  // A bucket chart partitions the trees: every tree lands in exactly one row.
  // Per-row counts under the total do not prove that. Two fixture trees of one
  // species counted 2² = 4 times each still fit under the total, and that is
  // the shape that shipped: a species-grain bucket planned off a tree-grain
  // parent and joined back on species counts every species n² times, which
  // made Bogotá's 1.5M trees a 40-billion-row join. Check each bucket against
  // the fixtures' own derivation instead.
  const bucketField = BUCKET_CHART_FIELDS[id]
  if (bucketField) {
    const context = cityContext(queryCase.state.city)
    const wanted = new Map<string, number>()
    for (const tree of expected) {
      const bucket = fixtureFieldValue(tree, bucketField, context)
      if (bucket == null) continue
      wanted.set(bucket, (wanted.get(bucket) ?? 0) + 1)
    }
    const got = new Map<string, number>()
    for (const row of rows) {
      const bucket = row[bucketField]
      if (bucket == null) continue
      got.set(String(bucket), (got.get(String(bucket)) ?? 0) + (numeric(row.tree_count) ?? 0))
    }
    for (const [bucket, count] of wanted) {
      if (got.get(bucket) !== count) {
        return `${bucketField} = ${bucket}: tree_count ${got.get(bucket) ?? 'missing'}, fixtures say ${count}`
      }
    }
    for (const [bucket, count] of got) {
      if (!wanted.has(bucket) && count > 0) {
        return `${bucketField} = ${bucket}: tree_count ${count}, fixtures hold no such tree`
      }
    }
  }

  return null
}

/**
 * The summary charts that count trees per bucket, by the result column the
 * bucket lands in. The species page renders the same charts under a species
 * or genus filter, so both prefixes map here. The nativeness chart is left
 * out: a species native to several ecoregions reaches several rows through
 * `unnest(native_ecoregions)` and lands in each of their buckets, where the
 * fixtures take the best match. A per-species best match is blocked on
 * trilogy-data/pytrilogy#758.
 */
const BUCKET_CHART_FIELDS: Record<string, string> = {
  'summary:hardiness-fit': 'hardiness_fit_bucket',
  'summary:water-resilience': 'water_resilience_bucket',
  'summary:lifespan-profile': 'lifespan_bucket',
  'summary:sun-exposure': 'sun_exposure_label',
  'summary:tree-form': 'tree_form',
  'summary:wildlife-value': 'wildlife_value',
  'summary:growth-rate': 'growth_rate',
  'summary:fire-risk': 'fire_risk',
  'species:sp-hardiness-fit': 'hardiness_fit_bucket',
  'species:sp-water-resilience': 'water_resilience_bucket',
  'species:sp-lifespan': 'lifespan_bucket',
  'species:sp-tree-form': 'tree_form',
  'species:sp-wildlife-value': 'wildlife_value',
  'species:sp-growth-rate': 'growth_rate',
  'species:sp-fire-risk': 'fire_risk',
  'summary:trunk-size': 'dbh_class_label',
  'summary:crown-size': 'crown_class_label',
  'summary:tree-sources': 'source_kind',
  'species:sp-crown-size': 'crown_class_label',
  'summary:plant-year': 'plant_year',
  'species:sp-age-distribution': 'planted_year',
  'species:sp-size-distribution': 'dbh_class_label',
}
