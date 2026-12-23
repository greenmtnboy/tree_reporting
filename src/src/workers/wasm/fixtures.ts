/**
 * Local stand-ins for the published files the worker reads. `fixtureParquetUrls`
 * replaces `../parquetUrls` (`vi.mock`), pointing every URL into one temporary
 * directory; a file a test does not write is simply missing, which the worker
 * already tolerates for everything but the city's trees (species enrichment,
 * ecoregions and landmarks each load in their own try).
 */
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createNodeDuckDB } from './nodeDuckDB'
import { WORLD_BLOCK_COLUMNS, VOCAB_KINDS } from '../cityTables'
import { BLOCK_ZOOM } from '../worldBlocks'

export const FIXTURE_DIR = mkdtempSync(join(tmpdir(), 'tree-worker-wasm-')).replace(/\\/g, '/')

const lower = (city: string) => city.toLowerCase()

const WORLD_DIR = `${FIXTURE_DIR}/world/v1`

/** The worker's own error for a world file that is not there (parquetUrls.ts). */
export class WorldFileError extends Error {
  constructor(readonly file: string, readonly status: number) {
    super(`World file ${file}: HTTP ${status}`)
  }
}

/** Every world file the worker has fetched, oldest first, for tests that count them. */
export const fetchedWorldFiles: string[] = []
/** Every part of a world file the worker has fetched, oldest first, with its length. */
export const fetchedWorldRanges: { name: string; start: number; bytes: number }[] = []
/**
 * What a test makes a partial fetch do wrong: `refuse` fails the request,
 * `garble` answers a row group's bytes with noise of the right length (a
 * footer is still answered truly), as a buffer the engine read past would be.
 */
export const rangeFault: { mode: 'none' | 'refuse' | 'garble' } = { mode: 'none' }

/**
 * Published files whose cached copy is unreadable, as Chrome's was after a
 * republish: the pages garbled, the footer (and so the schema) intact.
 * `cached` heals on a fetch past the cache, `always` never does.
 */
export const publishedFault: { url: string | null; mode: 'cached' | 'always' } = { url: null, mode: 'cached' }

/** Same exports as `../parquetUrls`, all under FIXTURE_DIR. */
export const fixtureParquetUrls = {
  REMOTE_TREES_BASE_URL: FIXTURE_DIR,
  TREE_DATA_VERSION: 2,
  REMOTE_TREES_PARQUET_URL: `${FIXTURE_DIR}/full_tree_info_v2.parquet`,
  REMOTE_SPECIES_PARQUET_URL: `${FIXTURE_DIR}/tree_enrichment_v2.parquet`,
  REMOTE_FOLIAGE_DEFAULTS_PARQUET_URL: `${FIXTURE_DIR}/foliage_defaults_v2.parquet`,
  REMOTE_ECOREGION_PARQUET_URL: `${FIXTURE_DIR}/ecoregion_info_v2.parquet`,
  REMOTE_ECOREGION_BROWSER_PARQUET_URL: `${FIXTURE_DIR}/ecoregion_browser_v2.parquet`,
  REMOTE_LANDMARKS_PARQUET_URL: `${FIXTURE_DIR}/full_landmark_info_v2.parquet`,
  WORLD_BASE_URL: WORLD_DIR,
  WORLD_MANIFEST_URL: `${WORLD_DIR}/manifest.json`,
  worldFileUrl: (name: string) => `${WORLD_DIR}/${name}`,
  WorldFileError,
  // Under Node the engine reads its extensions itself; nothing is asked for ahead.
  DUCKDB_EXTENSION_VERSION: '',
  parquetExtensionUrl: (): string | null => null,
  // The start's small files, whole, as the worker fetches them beside the engine.
  fetchPublishedFile: async (url: string, cache: RequestCache = 'default'): Promise<Uint8Array | null> => {
    if (!existsSync(url)) return null
    const bytes = new Uint8Array(readFileSync(url))
    if (publishedFault.url === url && (publishedFault.mode === 'always' || cache !== 'reload')) {
      const footer = new DataView(bytes.buffer, bytes.byteOffset).getUint32(bytes.length - 8, true)
      bytes.fill(0xff, 4, bytes.length - 8 - footer)
    }
    return bytes
  },
  fetchWorldManifest: async (): Promise<unknown> => JSON.parse(readFileSync(`${WORLD_DIR}/manifest.json`, 'utf-8')),
  fetchWorldFile: async (name: string): Promise<Uint8Array> => {
    const path = `${WORLD_DIR}/${name}`
    if (!existsSync(path)) throw new WorldFileError(name, 404)
    fetchedWorldFiles.push(name)
    return new Uint8Array(readFileSync(path))
  },
  fetchWorldRange: async (name: string, range: { start: number; end: number } | { suffix: number }) => {
    const path = `${WORLD_DIR}/${name}`
    if (!existsSync(path)) throw new WorldFileError(name, 404)
    const file = new Uint8Array(readFileSync(path))
    if (rangeFault.mode === 'refuse') throw new Error('range requests are refused')
    const start = 'suffix' in range ? Math.max(0, file.length - range.suffix) : range.start
    const bytes = file.slice(start, 'suffix' in range ? file.length : range.end)
    if (rangeFault.mode === 'garble' && !('suffix' in range)) bytes.fill(0xff)
    fetchedWorldRanges.push({ name, start, bytes: bytes.length })
    return { bytes, start, total: file.length }
  },
  cityTreeParquetUrl: (city: string) => `${FIXTURE_DIR}/${lower(city)}_tree_info_v2.parquet`,
  cityBrowserParquetUrl: (city: string) => `${FIXTURE_DIR}/${lower(city)}_tree_browser_v2.parquet`,
  cityLandmarkParquetUrl: (city: string) => `${FIXTURE_DIR}/${lower(city)}_landmark_info_v2.parquet`,
}

export type CityFixture = {
  city: string
  rows: number
  /** Box the trees are scattered over: [west, south, east, north]. */
  bbox: [number, number, number, number]
  /** The four species the trees cycle through; a second city can bring its own. */
  species?: [string, string, string, string]
}

/**
 * A city's browser projection (data/raw/city_derived.preql's `city_tree_browser` columns)
 * with `rows` trees scattered uniformly over `bbox`, the same every run.
 */
export async function writeCityProjection({ city, rows, bbox, species }: CityFixture): Promise<string> {
  const [west, south, east, north] = bbox
  const path = fixtureParquetUrls.cityBrowserParquetUrl(city)
  const db = await createNodeDuckDB()
  const conn = db.connect()
  conn.query('SELECT setseed(0.42)')
  conn.query(`COPY (
    SELECT
      '${lower(city)}-' || i AS tree_id,
      '${city}' AS city,
      'FIXTURE' AS data_source,
      CASE WHEN i % 997 = 0 THEN 'Fixture elm ' || i END AS tree_name,
      CASE WHEN i % 997 IN (0, 500) THEN true END AS notable,
      CASE WHEN i % 997 = 500 THEN 'Planted for the fixture' END AS significance,
      CASE WHEN i % 997 = 500 THEN 'NOTABLE_FIXTURE' END AS significance_source,
      ['Red maple', 'Pin oak', 'Honeylocust', 'London plane'][1 + i % 4] AS display_name,
      ['broadleaf', 'spreading', 'columnar', 'default'][1 + i % 4] AS tree_form,
      CAST(NULL AS DATE) AS plant_date,
      [${(species ?? ['Acer rubrum', 'Quercus palustris', 'Gleditsia triacanthos', 'Platanus x acerifolia']).map((s) => `'${s}'`).join(', ')}][1 + i % 4] AS species,
      CAST(NULL AS VARCHAR) AS cultivar,
      CAST(NULL AS DOUBLE) AS crown_width_m,
      CAST(4 + i % 9 AS DOUBLE) AS predicted_crown_width_m,
      CAST(CASE WHEN i % 5 = 0 THEN 8 + i % 15 END AS FLOAT) AS height_m,
      CAST(6 + i % 12 AS FLOAT) AS predicted_height_m,
      ${south} + random() * ${north - south} AS latitude,
      ${west} + random() * ${east - west} AS longitude,
      CAST(5 + i % 30 AS DOUBLE) AS diameter_at_breast_height,
      CAST(NULL AS VARCHAR) AS submission_photo_url
    FROM range(${rows}) t(i)
  ) TO '${path}' (FORMAT parquet)`)
  conn.close()
  return path
}

/**
 * The world's block files, vocabulary and manifest (data/world/publish_blocks.py's
 * output) cut from the projections of `cities`, which must already be written.
 * The same layout the pipeline publishes: one file per z12 block holding every
 * city's trees in it, rows in cell order, and a manifest that names them.
 * `build` stands in for the content hash, so two worlds in one test differ.
 */
export async function writeWorld(cities: string[], build = '0'): Promise<{ blocks: number; trees: number }> {
  mkdirSync(`${WORLD_DIR}/blocks`, { recursive: true })
  const db = await createNodeDuckDB()
  const conn = db.connect()
  const n = 2 ** 20
  const lat = 'LEAST(GREATEST(latitude, -85.05112878), 85.05112878)'
  const sources = cities.map((city) => `'${fixtureParquetUrls.cityBrowserParquetUrl(city)}'`).join(', ')
  conn.query(`CREATE TABLE world AS
    SELECT ${WORLD_BLOCK_COLUMNS.join(', ')},
      CAST(floor(((longitude + 180.0) / 360.0) * ${n}) AS INTEGER) AS xt,
      CAST(floor((1.0 - ln(tan(radians(${lat})) + 1.0 / cos(radians(${lat}))) / pi()) / 2.0 * ${n}) AS INTEGER) AS yt
    FROM read_parquet([${sources}], union_by_name = true)
    WHERE latitude IS NOT NULL AND longitude IS NOT NULL`)
  const shift = 20 - BLOCK_ZOOM
  const block = `((xt >> ${shift}) * ${2 ** BLOCK_ZOOM} + (yt >> ${shift}))`
  const hash = (key: number) => `${build}${key.toString(16)}`.padStart(16, '0').slice(-16)
  const order = cities.map((city, i) => `WHEN '${city}' THEN ${i}`).join(' ')
  const perBlock = new Map<number, { rows: number; cities: number[] }>()
  for (const row of conn.query(`SELECT ${block} AS block, CASE city ${order} END AS city, count(*) AS n FROM world GROUP BY 1, 2 ORDER BY 1, 2`).toArray()) {
    const entry = perBlock.get(Number(row.block)) ?? { rows: 0, cities: [] }
    entry.rows += Number(row.n)
    entry.cities.push(Number(row.city), Number(row.n))
    perBlock.set(Number(row.block), entry)
  }
  // As publish_blocks.py writes them: the position a DECIMAL (BLOCK_TYPES), Parquet v2.
  const columns = WORLD_BLOCK_COLUMNS.map((column) =>
    column === 'latitude' ? 'CAST(latitude AS DECIMAL(9,7)) AS latitude'
      : column === 'longitude' ? 'CAST(longitude AS DECIMAL(10,7)) AS longitude' : column)
  for (const key of perBlock.keys()) {
    conn.query(`COPY (SELECT ${columns.join(', ')} FROM world WHERE ${block} = ${key} ORDER BY (yt >> 6), (xt >> 6), tree_id)
      TO '${WORLD_DIR}/blocks/${key}-${hash(key)}.parquet' (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 4096, PARQUET_VERSION V2)`)
  }
  const vocab = `vocab-${hash(0)}.parquet`
  conn.query(`COPY (${Object.values(VOCAB_KINDS).map((column) =>
    `SELECT '${column}' AS kind, ${column} AS value FROM world WHERE ${column} IS NOT NULL GROUP BY 2`).join(' UNION ALL ')}
    ) TO '${WORLD_DIR}/${vocab}' (FORMAT parquet, COMPRESSION zstd)`)
  const notable = `notable-${hash(1)}.parquet`
  conn.query(`COPY (SELECT tree_id, city, tree_name, significance, significance_source
    FROM read_parquet([${sources}], union_by_name = true) WHERE notable ORDER BY city, tree_id
    ) TO '${WORLD_DIR}/${notable}' (FORMAT parquet, COMPRESSION zstd)`)
  const perCity = conn.query(`SELECT city, count(*) AS n, count(DISTINCT ${block}) AS blocks FROM world GROUP BY 1`).toArray()
  const trees = [...perBlock.values()].reduce((sum, b) => sum + b.rows, 0)
  conn.close()
  writeFileSync(`${WORLD_DIR}/manifest.json`, JSON.stringify({
    format: 1,
    generated_at: `2026-11-09T06:00:0${build}+00:00`,
    block_zoom: BLOCK_ZOOM,
    columns: WORLD_BLOCK_COLUMNS,
    vocab,
    notable,
    trees,
    cities: cities.map((city) => {
      const row = perCity.find((r) => String(r.city) === city)
      return { code: city, name: city, center: [0, 0], trees: Number(row?.n ?? 0), blocks: Number(row?.blocks ?? 0), generation: 1 }
    }),
    blocks: [...perBlock.entries()].map(([key, b]) => [key, b.rows, hash(key), b.cities]),
  }))
  return { blocks: perBlock.size, trees }
}
