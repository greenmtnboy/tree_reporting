import { afterAll, beforeAll, describe, it, vi } from 'vitest'
import { copyFileSync, rmSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { executedSql } from './wasm/nodeDuckDB'
import { FIXTURE_DIR, fixtureParquetUrls, writeWorld } from './wasm/fixtures'
import { startWorker, type WorkerHarness } from './wasm/workerHarness'
import { seasonCountsSql, seasonShadeSql, seasonTable, speciesShadeSql } from '../lib/foliageSeason'

vi.mock('@duckdb/duckdb-wasm', () => import('./wasm/nodeDuckDB'))
vi.mock('../duckdbAssetUrls', () => ({ DUCKDB_ASSET_URLS: { mvp: { mainModule: '', mainWorker: '' }, eh: { mainModule: '', mainWorker: '' } } }))
vi.mock('./parquetUrls', async () => (await import('./wasm/fixtures')).fixtureParquetUrls)

/**
 * Leaf-shade audit bench: the real tile worker on DuckDB-WASM against the
 * real Boston projection and enrichment (SHADE_BENCH_DATA=dir), cut into
 * world blocks as the pipeline cuts them and walked once with the tree-form
 * colours and once with the leaf-shade table. Not a test: it prints a timing
 * table and the feature counts per tile.
 */

const DATA = process.env.SHADE_BENCH_DATA
const CITY = 'USBOS'
const CENTER: [number, number] = [-71.0589, 42.3601]
const OUT = process.env.SHADE_BENCH_OUT
/** A day in Boston's autumn: some trees green, some turned, some bare. */
const BENCH_DATE = new Date(2026, 9, 20)

type TileResult = { tileBuffer: ArrayBuffer; transient: boolean }
type QueryResult = { columns: string[]; rows: Record<string, unknown>[] }
type TileRange = { minX: number; maxX: number; minY: number; maxY: number }

const require = createRequire(require_resolve_base())
function require_resolve_base() { return createRequire(import.meta.url).resolve('maplibre-gl') }
const { VectorTile } = require('@mapbox/vector-tile')
const Pbf = require('pbf')

function lngLatToTile(lng: number, lat: number, z: number) {
  const n = 2 ** z
  const latRad = (lat * Math.PI) / 180
  return {
    x: Math.floor(((lng + 180) / 360) * n),
    y: Math.floor(((1 - Math.log(Math.tan(latRad) + 1 / Math.cos(latRad)) / Math.PI) / 2) * n),
  }
}
function rangeAround(z: number, rx: number, ry: number): TileRange {
  const c = lngLatToTile(CENTER[0], CENTER[1], z)
  return { minX: c.x - rx, maxX: c.x + rx, minY: c.y - ry, maxY: c.y + ry }
}
/** A 1400x900 desktop viewport at integer zoom: tiles across and down, as radii. */
function desktopRange(z: number): TileRange { return rangeAround(z, 3, 2) }

function decode(buf: ArrayBuffer): { features: number; colors: Set<string>; bytes: number } {
  const colors = new Set<string>()
  if (buf.byteLength === 0) return { features: 0, colors, bytes: 0 }
  const tile = new VectorTile(new Pbf(new Uint8Array(buf)))
  // One source layer per colour (pointTiles.ts); a tile from before that has one `trees` layer.
  let features = 0
  for (const [name, layer] of Object.entries(tile.layers) as [string, { length: number; feature(i: number): { properties: Record<string, unknown> } }][]) {
    features += layer.length
    if (name !== 'trees') colors.add(name)
    else for (let i = 0; i < layer.length; i++) colors.add(String(layer.feature(i).properties.display_color))
  }
  return { features, colors, bytes: buf.byteLength }
}

const lines: string[] = []
function log(line: string) { lines.push(line); console.log(line) }

describe.skipIf(!DATA)('leaf-shade tile cost on the real Boston projection', () => {
  let worker: WorkerHarness
  const perfSince = (n: number) => worker.perf.slice(n)
  const now = () => performance.now()

  beforeAll(async () => {
    copyFileSync(`${DATA}/usbos_tree_browser_v2.parquet`, fixtureParquetUrls.cityBrowserParquetUrl(CITY))
    copyFileSync(`${DATA}/tree_enrichment_v2.parquet`, fixtureParquetUrls.REMOTE_SPECIES_PARQUET_URL)
    const world = await writeWorld([CITY])
    log(`world: ${world.trees} trees in ${world.blocks} blocks`)
    worker = await startWorker()
    const t0 = now()
    await worker.call('ensureInit', { city: CITY })
    await worker.call('setCityContext', { city: CITY })
    log(`world load: ${Math.round(now() - t0)} ms`)
  })
  afterAll(() => {
    if (OUT) writeFileSync(OUT, lines.join('\n') + '\n')
    rmSync(FIXTURE_DIR, { recursive: true, force: true })
  })

  async function walk(label: string) {
    log(`\n=== ${label} ===`)
    const perfStart = worker.perf.length
    const sqlStart = executedSql.length
    // Overview zooms: the intro's whole-footprint prefetch, then every tile of the view.
    for (const z of [11, 12, 13, 14]) {
      const range = desktopRange(z)
      await worker.call('setViewportZoom', { zoom: z + 0.3 })
      await worker.call('setViewportCenter', { lng: CENTER[0], lat: CENTER[1] })
      const t0 = now()
      await worker.call('prefetchVisibleTilesAtZoom', { z, range })
      const prefetchMs = Math.round(now() - t0)
      let features = 0, bytes = 0, tiles = 0
      const colors = new Set<string>()
      for (let x = range.minX; x <= range.maxX; x++) for (let y = range.minY; y <= range.maxY; y++) {
        const tile = await worker.call<TileResult>('getTile', { z, x, y })
        const d = decode(tile.tileBuffer)
        features += d.features; bytes += d.bytes; tiles += d.features > 0 ? 1 : 0
        d.colors.forEach((c) => colors.add(c))
      }
      log(`z${z} view ${range.maxX - range.minX + 1}x${range.maxY - range.minY + 1}: prefetch ${prefetchMs} ms; ${tiles} tiles, ${features} features, ${(bytes / 1024).toFixed(0)} KB, ${colors.size} colours`)
    }
    // Detail zooms: the visible range, batched by the worker.
    for (const z of [15, 16, 17, 18]) {
      const range = desktopRange(z)
      await worker.call('setViewportZoom', { zoom: z + 0.3 })
      await worker.call('setViewportCenter', { lng: CENTER[0], lat: CENTER[1] })
      await worker.call('setVisibleTileRange', { z, ...range })
      const c = lngLatToTile(CENTER[0], CENTER[1], z)
      const t0 = now()
      await worker.call<TileResult>('getTile', { z, x: c.x, y: c.y })
      const firstMs = Math.round(now() - t0)
      let features = 0, bytes = 0, tiles = 0
      const colors = new Set<string>()
      for (let x = range.minX; x <= range.maxX; x++) for (let y = range.minY; y <= range.maxY; y++) {
        const tile = await worker.call<TileResult>('getTile', { z, x, y })
        const d = decode(tile.tileBuffer)
        features += d.features; bytes += d.bytes; tiles += d.features > 0 ? 1 : 0
        d.colors.forEach((c) => colors.add(c))
      }
      log(`z${z} view: first tile ${firstMs} ms; ${tiles} tiles, ${features} features, ${(bytes / 1024).toFixed(0)} KB, ${colors.size} colours`)
    }
    // The tile-drawing desktop's prewarm after the intro lands (the tiles around the camera at z15 and z16).
    await worker.call('setViewportZoom', { zoom: 16.3 })
    const t0 = now()
    await worker.call('prewarmLodCaches', {})
    log(`prewarm: ${Math.round(now() - t0)} ms`)
    // The sprite layer's query at a z16 camera.
    const bounds = { west: CENTER[0] - 0.012, east: CENTER[0] + 0.012, south: CENTER[1] - 0.006, north: CENTER[1] + 0.006 }
    const t1 = now()
    const crowns = await worker.call<unknown[]>('getMapTrees', { lng: CENTER[0], lat: CENTER[1], altitude: 600, bounds, visibleBounds: bounds })
    log(`crown query (z16 camera): ${Math.round(now() - t1)} ms, ${crowns.length} trees`)
    const t2 = now()
    await worker.call<unknown[]>('getMapTrees', { lng: CENTER[0] + 0.004, lat: CENTER[1], altitude: 600, bounds, visibleBounds: bounds })
    log(`crown query again (warm): ${Math.round(now() - t2)} ms`)
    for (const p of perfSince(perfStart)) {
      if (/neighborhood-batch|prewarm:done|invalidate/.test(p.label)) log(`  ${p.label.replace('[Perf] duckdb-worker:', '')} ${JSON.stringify(p.detail)}`)
    }
    return executedSql.slice(sqlStart)
  }

  it('walks the city in both colour schemes', async () => {
    const colorsMsg = () => worker.messages.filter((m) => m.type === 'colorMapUpdate').slice(-1)[0] as { distinctColors?: string[] } | undefined
    await worker.call('setSpeciesShadeSql', { sql: null })
    log(`heatmap colours, tree form: ${colorsMsg()?.distinctColors?.length}`)
    await walk('tree form (cold)')

    const t0 = now()
    await worker.call('setFoliageDate', { time: BENCH_DATE.getTime() })
    await worker.call('setSpeciesShadeSql', { sql: speciesShadeSql() })
    log(`\nsetSpeciesShadeSql (20 October): ${Math.round(now() - t0)} ms; heatmap colours: ${colorsMsg()?.distinctColors?.length}`)
    const shadeRows = await worker.call<QueryResult>('query', { sql: 'SELECT count(*) AS n, CAST(sum(len(shades)) AS INTEGER) AS shades FROM __species_shade' })
    log(`__species_shade rows: ${shadeRows.rows[0].n}, shades: ${shadeRows.rows[0].shades}`)
    const foliageSql = await walk('leaf shade (autumn)')

    await worker.call('setSpeciesShadeSql', { sql: null })
    await walk('tree form (again)')

    // --- Alternatives, timed on the worker's own SQL with the colour read swapped ---
    log('\n=== alternatives (worker SQL, colour read swapped) ===')
    const batchZ11 = foliageSql.find((s) => /FROM agg\b/.test(s) && /\(tf\.xtile_z20 >> 9\)/.test(s) && /GROUP BY 1, 2, 3, 4, 5(, 6)?/.test(s))
    const batchZ14 = foliageSql.find((s) => /FROM agg\b/.test(s) && /\(tf\.xtile_z20 >> 6\)/.test(s) && /GROUP BY 1, 2, 3, 4, 5(, 6)?/.test(s))
    const batchZ13 = foliageSql.find((s) => /FROM agg\b/.test(s) && /\(tf\.xtile_z20 >> 7\)/.test(s) && /GROUP BY 1, 2, 3, 4, 5(, 6)?/.test(s))
    const batchZ16 = foliageSql.find((s) => /SELECT \* FROM pts\b/.test(s) && /\(tf\.xtile_z20 >> 4\)/.test(s))
    const time = async (name: string, sql: string | undefined) => {
      if (!sql) { log(`${name}: (sql not captured)`); return }
      // The median of five: one run moves by a hundred milliseconds or more.
      const runs: number[] = []
      let r: QueryResult | undefined
      for (let i = 0; i < 5; i++) {
        const t = now()
        r = await worker.call<QueryResult>('query', { sql })
        runs.push(now() - t)
      }
      runs.sort((a, b) => a - b)
      // One row per feature: the worker encodes the tiles from these (pointTiles.ts).
      log(`${name}: ${Math.round(runs[2])} ms (${runs.map(Math.round).join('/')})${r!.rows.length ? `, ${r!.rows.length} features` : ''}`)
    }
    await worker.call('setSpeciesShadeSql', { sql: speciesShadeSql() })
    const join = "LEFT JOIN __species_shade __ss ON CAST(tf.species AS VARCHAR) = __ss.species"
    const counts = seasonCountsSql(seasonTable(BENCH_DATE), 'tf.season_row', CENTER[1])
    const expr = `COALESCE(${seasonShadeSql('tf', '__ss', counts)}, '#9e9e9e')`
    const aggExpr = `COALESCE(${seasonShadeSql('tf', '__ss', counts, true)}, '#9e9e9e')`
    for (const [name, sql] of [['z11 block', batchZ11], ['z13 block', batchZ13], ['z14 block', batchZ14], ['z16 batch', batchZ16]] as const) {
      if (!sql) continue
      await time(`${name} as shipped`, sql)
      const one = "COALESCE(list_extract(__ss.shades, 1 + CAST(hash(tf.tree_id) % NULLIF(__ss.g, 0) AS INTEGER)), '#9e9e9e')"
      await time(`${name} one phase for every tree`, sql.replace(expr, one).replace(aggExpr, "COALESCE(list_extract(__ss.shades, 1), '#9e9e9e')"))
      await time(`${name} one shade per species (no hash)`, sql.replace(expr, "COALESCE(list_extract(__ss.shades, 1), '#9e9e9e')"))
    }
    // ENUM-keyed shade table: join on the enum, no per-row cast.
    await worker.call('query', { sql: `CREATE OR REPLACE TEMP TABLE __species_shade_enum AS SELECT TRY_CAST(species AS tree_species_t) AS species, * EXCLUDE (species) FROM __species_shade WHERE TRY_CAST(species AS tree_species_t) IS NOT NULL` })
    const enumJoin = (sql: string) => sql.replace(join, 'LEFT JOIN __species_shade_enum __ss ON tf.species = __ss.species')
    for (const [name, sql] of [['z11 block', batchZ11], ['z13 block', batchZ13], ['z14 block', batchZ14], ['z16 batch', batchZ16]] as const) {
      if (sql) await time(`${name} enum-keyed shade table`, enumJoin(sql))
    }
    // The materialised shade column this bench once timed (an UPDATE over the
    // city's table at each scheme change) is not an option any more: the rows
    // are a table per block that come and go with the camera. Its numbers are
    // in docs/MAP_COLOR_PERF_AUDIT.md.
    const held = await worker.call<QueryResult>('query', { sql: 'SELECT count(*) AS n FROM trees_fast' })
    log(`rows held after the walk: ${held.rows[0].n}`)
  }, 1_800_000)
})
