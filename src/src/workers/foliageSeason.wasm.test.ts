import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { rmSync } from 'node:fs'
import { FIXTURE_DIR, fixtureParquetUrls, writeCityProjection, writeWorld } from './wasm/fixtures'
import { createNodeDuckDB } from './wasm/nodeDuckDB'
import { startWorker, type WorkerHarness } from './wasm/workerHarness'
import { isBare, seasonTable, speciesShadeSql } from '../lib/foliageSeason'
import { chunkKeySql, type PointChunkBatch, type PointChunkColors, type PointKeys } from './cityPoints'
import { colorSql } from './cityTables'
import { blockAt, blockKey } from './worldBlocks'

vi.mock('@duckdb/duckdb-wasm', () => import('./wasm/nodeDuckDB'))
vi.mock('../duckdbAssetUrls', () => ({ DUCKDB_ASSET_URLS: { mvp: { mainModule: '', mainWorker: '' }, eh: { mainModule: '', mainWorker: '' } } }))
vi.mock('./parquetUrls', async () => (await import('./wasm/fixtures')).fixtureParquetUrls)

const CITY = 'USBOS'
const CENTER: [number, number] = [-71.06, 42.36]
const BARK = '#101010'
const AUTUMN = ['#c62828', '#e65100', '#f2c233', '#b4432a']

/** The enrichment table the worker loads, its four fixture species deciduous, one bark for all. */
async function writeEnrichment() {
  const db = await createNodeDuckDB()
  const conn = db.connect()
  const rows = [
    ['Acer rubrum', AUTUMN[0], 'NULL'],
    ['Quercus palustris', AUTUMN[3], "'marcescent'"],
    ['Gleditsia triacanthos', AUTUMN[2], "'early'"],
    ['Platanus x acerifolia', AUTUMN[1], "'late'"],
  ].map(([species, fall, timing]) => `SELECT '${species}' AS species, ${timing} AS leaf_drop_timing, ['${fall}'] AS fall_foliage_colors`)
  conn.query(`COPY (
    SELECT species, split_part(species, ' ', 1) AS genus, ['x'] AS common_names, NULL::VARCHAR AS description, 'broadleaf' AS tree_form,
      NULL::INTEGER[] AS native_ecoregions, false AS is_evergreen, NULL::FLOAT AS mature_height_min_ft, NULL::FLOAT AS mature_height_max_ft,
      NULL::FLOAT AS canopy_spread_min_ft, NULL::FLOAT AS canopy_spread_max_ft, NULL::VARCHAR AS growth_rate,
      NULL::INTEGER AS lifespan_min_years, NULL::INTEGER AS lifespan_max_years, NULL::VARCHAR AS drought_tolerance,
      NULL::VARCHAR AS water_needs, NULL::VARCHAR[] AS sun_exposure, NULL::INTEGER[] AS bloom_months, NULL::VARCHAR AS wildlife_value,
      NULL::VARCHAR AS fire_risk, NULL::INTEGER AS usda_zone_min, NULL::INTEGER AS usda_zone_max, NULL::VARCHAR AS photo_url,
      NULL::VARCHAR AS photo_license, NULL::VARCHAR AS photo_attribution, ['#3e7a3a'] AS foliage_colors, fall_foliage_colors,
      '${BARK}' AS trunk_color, leaf_drop_timing, NULL::VARCHAR AS leaf_out_timing
    FROM (${rows.join(' UNION ALL ')})
  ) TO '${fixtureParquetUrls.REMOTE_SPECIES_PARQUET_URL}' (FORMAT parquet)`)
  conn.close()
}

describe('the leaf-shade season on DuckDB-WASM', () => {
  let worker: WorkerHarness

  beforeAll(async () => {
    await writeCityProjection({ city: CITY, rows: 40_000, bbox: [-71.10, 42.33, -71.02, 42.39] })
    await writeWorld([CITY])
    await writeEnrichment()
    worker = await startWorker()
    await worker.call('ensureInit', { city: CITY })
    await worker.call('setCityContext', { city: CITY })
  })
  afterAll(() => {
    rmSync(FIXTURE_DIR, { recursive: true, force: true })
  })

  it('paints each tree its own phase, bare exactly where the desktop draws it bare', async () => {
    const date = new Date(2026, 9, 25)
    await worker.call('setFoliageDate', { time: date.getTime() })
    await worker.call('setSpeciesShadeSql', { sql: speciesShadeSql() })
    const { rowsKey } = await worker.call<PointKeys>('getPointKeys')
    const b = blockAt(CENTER[0], CENTER[1])
    const batch = await worker.call<PointChunkBatch>('getPointChunks', { rowsKey, keys: [blockKey(b.x, b.y)] })
    const table = seasonTable(date)
    const phases = { growing: 0, autumn: 0, bare: 0 }
    for (let i = 0; i < batch.color.length; i++) {
      const color = batch.palette[batch.color[i]]
      const bare = isBare(batch.leafOff[i], table)
      expect(color === BARK, `tree ${i}: ${color}`).toBe(bare)
      phases[bare ? 'bare' : AUTUMN.includes(color) ? 'autumn' : 'growing'] += 1
    }
    expect(batch.color.length).toBeGreaterThan(10_000)
    for (const n of Object.values(phases)) expect(n).toBeGreaterThan(500)
  })

  it("the worker's colours for the dots are the colour read's, tree by tree", async () => {
    const date = new Date(2026, 9, 25)
    await worker.call('setFoliageDate', { time: date.getTime() })
    const { rowsKey } = await worker.call<PointKeys>('getPointKeys')
    const b = blockAt(CENTER[0], CENTER[1]), key = blockKey(b.x, b.y)
    const batch = await worker.call<PointChunkBatch>('getPointChunks', { rowsKey, keys: [key] })
    const color = colorSql('tf', false, 'shade', { shades: 'fine', season: { date, near: CENTER[1] } })
    const read = await worker.call<{ rows: { rn: number; c: string }[] }>('query', {
      sql: `SELECT tf.rn, ${color.expr} AS c FROM trees_fast tf ${color.join} WHERE ${chunkKeySql()} = ${key}`,
    })
    const sql = new Map(read.rows.map((r) => [Number(r.rn), String(r.c)]))
    expect(sql.size).toBe(batch.rowid.length)
    for (let i = 0; i < batch.rowid.length; i++) expect(batch.palette[batch.color[i]], `row ${batch.rowid[i]}`).toBe(sql.get(batch.rowid[i]))
    // A refresh after a date change colours the same way.
    await worker.call('setFoliageDate', { time: new Date(2026, 10, 20).getTime() })
    const keys = await worker.call<PointKeys>('getPointKeys')
    const refreshed = await worker.call<PointChunkColors>('getPointChunkColors', { rowsKey: keys.rowsKey, keys: [key] })
    const later = colorSql('tf', false, 'shade', { shades: 'fine', season: { date: new Date(2026, 10, 20) } })
    const laterRead = await worker.call<{ rows: { rn: number; c: string }[] }>('query', {
      sql: `SELECT tf.rn, ${later.expr} AS c FROM trees_fast tf ${later.join} WHERE ${chunkKeySql()} = ${key}`,
    })
    const laterSql = new Map(laterRead.rows.map((r) => [Number(r.rn), String(r.c)]))
    for (let i = 0; i < refreshed.rowid.length; i++) expect(refreshed.palette[refreshed.color[i]]).toBe(laterSql.get(refreshed.rowid[i]))
  })

  it('a later day bares more trees, and midwinter all of them', async () => {
    const bareOn = async (date: Date) => {
      await worker.call('setFoliageDate', { time: date.getTime() })
      const { rowsKey } = await worker.call<PointKeys>('getPointKeys')
      const b = blockAt(CENTER[0], CENTER[1])
      const batch = await worker.call<PointChunkBatch>('getPointChunks', { rowsKey, keys: [blockKey(b.x, b.y)] })
      return batch.color.filter((c) => batch.palette[c] === BARK).length / batch.color.length
    }
    const october = await bareOn(new Date(2026, 9, 25))
    const november = await bareOn(new Date(2026, 10, 15))
    expect(november).toBeGreaterThan(october)
    expect(await bareOn(new Date(2027, 0, 20))).toBe(1)
  })
})
