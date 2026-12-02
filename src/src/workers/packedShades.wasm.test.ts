import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { rmSync } from 'node:fs'
import { FIXTURE_DIR, fixtureParquetUrls, writeCityProjection, writeWorld } from './wasm/fixtures'
import { createNodeDuckDB } from './wasm/nodeDuckDB'
import { startWorker, type WorkerHarness } from './wasm/workerHarness'
import { speciesShadeSql } from '../lib/foliageSeason'
import type { PointChunkBatch, PointKeys } from './cityPoints'
import { blockAt, blockKey } from './worldBlocks'

vi.mock('@duckdb/duckdb-wasm', () => import('./wasm/nodeDuckDB'))
vi.mock('../duckdbAssetUrls', () => ({ DUCKDB_ASSET_URLS: { mvp: { mainModule: '', mainWorker: '' }, eh: { mainModule: '', mainWorker: '' } } }))
vi.mock('./parquetUrls', async () => (await import('./wasm/fixtures')).fixtureParquetUrls)

const CITY = 'USBOS'
const CENTER: [number, number] = [-71.06, 42.36]
const SPECIES = ['Acer rubrum', 'Quercus palustris', 'Gleditsia triacanthos', 'Platanus x acerifolia']
/** Packed shades no fit of the raw ones would give, so a colour from them can only have been read. */
const FINE = ['#010203', '#040506', '#070809']
const OVERVIEW = ['#0a0b0c', '#0d0e0f', '#101112']

async function writePackedEnrichment() {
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
  ) TO '${fixtureParquetUrls.REMOTE_SPECIES_PARQUET_URL}' (FORMAT parquet)`)
  conn.close()
}

describe('an enrichment table published with its shades packed', () => {
  let worker: WorkerHarness

  beforeAll(async () => {
    await writeCityProjection({ city: CITY, rows: 20_000, bbox: [-71.10, 42.33, -71.02, 42.39] })
    await writeWorld([CITY])
    await writePackedEnrichment()
    worker = await startWorker()
    await worker.call('ensureInit', { city: CITY })
    await worker.call('setCityContext', { city: CITY })
  })
  afterAll(() => {
    rmSync(FIXTURE_DIR, { recursive: true, force: true })
  })

  it('is read as published rather than fitted again', async () => {
    await worker.call('setFoliageDate', { time: new Date(2026, 9, 25).getTime() })
    await worker.call('setSpeciesShadeSql', { sql: speciesShadeSql() })
    const tables = await worker.call<{ rows: { tier: string; shades: string[]; g: number; a: number; b: number; drop_timing: number }[] }>('query', {
      sql: `SELECT 'fine' AS tier, * FROM __species_shade_fine UNION ALL SELECT 'overview', * FROM __species_shade`,
    })
    expect(tables.rows).toHaveLength(SPECIES.length * 2)
    for (const row of tables.rows) {
      expect([...row.shades]).toEqual(row.tier === 'fine' ? FINE : OVERVIEW)
      expect([row.g, row.a, row.b].map(Number)).toEqual([1, 1, 1])
      expect(Number(row.drop_timing)).toBe(2)
    }
    const { rowsKey } = await worker.call<PointKeys>('getPointKeys')
    const b = blockAt(CENTER[0], CENTER[1])
    const batch = await worker.call<PointChunkBatch>('getPointChunks', { rowsKey, keys: [blockKey(b.x, b.y)] })
    const drawn = new Set(Array.from(batch.color, (c) => batch.palette[c]))
    expect(batch.color.length).toBeGreaterThan(1_000)
    for (const color of drawn) expect([...FINE, '#9e9e9e']).toContain(color)
    expect(drawn.has(FINE[0]) && drawn.has(FINE[1])).toBe(true)
  })
})
