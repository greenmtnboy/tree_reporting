import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { rmSync } from 'node:fs'
import { speciesShadeSql } from '../lib/foliageSeason'
import type { PointChunkBatch, PointKeys } from './cityPoints'
import { blockAt, blockKey } from './worldBlocks'

vi.mock('@duckdb/duckdb-wasm', () => import('./wasm/nodeDuckDB'))
vi.mock('../duckdbAssetUrls', () => ({ DUCKDB_ASSET_URLS: { mvp: { mainModule: '', mainWorker: '' }, eh: { mainModule: '', mainWorker: '' } } }))

const CITY = 'USBOS'
const CENTER: [number, number] = [-71.06, 42.36]
const SPECIES = ['Acer rubrum', 'Quercus palustris', 'Gleditsia triacanthos', 'Platanus x acerifolia']
const FINE = ['#010203', '#040506', '#070809']
const OVERVIEW = ['#0a0b0c', '#0d0e0f', '#101112']

async function writePackedEnrichment(path: string) {
  const { createNodeDuckDB } = await import('./wasm/nodeDuckDB')
  const db = await createNodeDuckDB()
  const conn = db.connect()
  const rows = SPECIES.map((s) => `SELECT '${s}' AS species`).join(' UNION ALL ')
  conn.query(`COPY (
    SELECT species, split_part(species, ' ', 1) AS genus, ['x'] AS common_names, NULL::VARCHAR AS description, 'broadleaf' AS tree_form,
      NULL::INTEGER[] AS native_ecoregions, false AS is_evergreen, NULL::FLOAT AS mature_height_min_ft, NULL::FLOAT AS mature_height_max_ft,
      NULL::FLOAT AS canopy_spread_min_ft, NULL::FLOAT AS canopy_spread_max_ft, NULL::VARCHAR AS growth_rate,
      NULL::INTEGER AS lifespan_min_years, NULL::INTEGER AS lifespan_max_years, NULL::VARCHAR AS drought_tolerance,
      NULL::VARCHAR AS water_needs, NULL::VARCHAR[] AS sun_exposure, NULL::INTEGER[] AS bloom_months, NULL::VARCHAR AS wildlife_value,
      NULL::VARCHAR AS fire_risk, NULL::INTEGER AS usda_zone_min, NULL::INTEGER AS usda_zone_max, NULL::VARCHAR AS photo_url,
      NULL::VARCHAR AS photo_license, NULL::VARCHAR AS photo_attribution, ['#3e7a3a'] AS foliage_colors, ['#c62828'] AS fall_foliage_colors,
      '#5a4a3a' AS trunk_color, 'late' AS leaf_drop_timing, NULL::VARCHAR AS leaf_out_timing,
      ${`[${FINE.map((c) => `'${c}'`).join(', ')}]`} AS leaf_shades, ${`[${OVERVIEW.map((c) => `'${c}'`).join(', ')}]`} AS leaf_shades_overview,
      [1, 1, 1] AS leaf_shade_counts
    FROM (${rows})
  ) TO '${path}' (FORMAT parquet)`)
  conn.close()
}

describe('an enrichment file whose cached copy cannot be read', () => {
  let fixtures: typeof import('./wasm/fixtures')
  // The worker is a module with one engine in it: each test takes a new one, and the fixtures it reads.
  beforeEach(async () => {
    vi.resetModules()
    fixtures = await import('./wasm/fixtures')
    // Not vi.mock: its module outlives the reset, with the first test's files.
    vi.doMock('./parquetUrls', () => fixtures.fixtureParquetUrls)
    await fixtures.writeCityProjection({ city: CITY, rows: 5_000, bbox: [-71.10, 42.33, -71.02, 42.39] })
    await fixtures.writeWorld([CITY])
    await writePackedEnrichment(fixtures.fixtureParquetUrls.REMOTE_SPECIES_PARQUET_URL)
  })
  afterEach(() => {
    rmSync(fixtures.FIXTURE_DIR, { recursive: true, force: true })
  })

  async function open(mode: 'cached' | 'always') {
    fixtures.publishedFault.url = fixtures.fixtureParquetUrls.REMOTE_SPECIES_PARQUET_URL
    fixtures.publishedFault.mode = mode
    const { registeredFiles } = await import('./wasm/nodeDuckDB')
    const { startWorker } = await import('./wasm/workerHarness')
    const worker = await startWorker()
    await worker.call('ensureInit', { city: CITY })
    await worker.call('setCityContext', { city: CITY })
    await worker.call('setSpeciesShadeSql', { sql: speciesShadeSql() })
    const { rows } = await worker.call<{ rows: { n: number }[] }>('query', { sql: 'SELECT count(*) AS n FROM species_enrichment' })
    const { rowsKey } = await worker.call<PointKeys>('getPointKeys')
    const b = blockAt(CENTER[0], CENTER[1])
    const batch = await worker.call<PointChunkBatch>('getPointChunks', { rowsKey, keys: [blockKey(b.x, b.y)] })
    expect([...registeredFiles]).toEqual([])
    return { species: Number(rows[0].n), drawn: batch.color.length }
  }

  it('is fetched again past the cache', async () => {
    const { species, drawn } = await open('cached')
    expect(species).toBe(SPECIES.length)
    expect(drawn).toBeGreaterThan(100)
  })

  it('leaves the map drawing without the species guide when the fresh copy fails too', async () => {
    const { species, drawn } = await open('always')
    expect(species).toBe(0)
    expect(drawn).toBeGreaterThan(100)
  })
})
