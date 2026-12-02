import { afterAll, beforeAll, describe, expect, test } from 'vitest'
import { DuckDBInstance, type DuckDBConnection } from '@duckdb/node-api'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import {
  SHADE_TABLES,
  type ShadeTier,
  SPECIES_SHADE_TABLE,
  UNKNOWN_SHADE_COLOR,
  CITY_ENUM_TYPES,
  COLOR_OVERRIDE_TABLE,
  DBH_COLORS,
  PUBLISHED_TREES_VIEW,
  VOCAB_KINDS,
  WORLD_BLOCK_COLUMNS,
  COORDINATE_SCALE,
  setBlockPositions,
  treeKeySql,
  TILE_INDEX_ZOOM,
  TREES_TABLE,
  TREES_VIEW,
  WEB_MERCATOR_MAX,
  WEB_MERCATOR_WORLD,
  blockCellSql,
  colorSql,
  dropWorldTablesSql,
  publishedTreesViewSql,
  scopeSql,
  tileIndexSql,
  hexLiterals,
  treeRuleApplySql,
  treeRuleForgetSql,
  treeRuleRowsSql,
  treeRuleTablesSql,
  treesSelectSql,
  windowCellSplitSql,
  windowCellSql,
  windowCellTable,
  windowStagingSql,
  windowViewSql,
  worldTablesSql,
} from './cityTables'
import { CELL_ZOOM, cellAt, cellKey, cellsBounds } from './cityWindow'
import { packedShadeSql } from '../lib/foliageSeason'
import { BLOCK_ZOOM, blockAt, blockKey } from './worldBlocks'
import { CATEGORY_COLORS } from '../treeFormColors'

/**
 * The world's tables, run under native DuckDB against fixture files shaped
 * like the pipeline's blocks and vocabulary (data/world/publish_blocks.py).
 * Native and wasm share the storage format and the SQL dialect (both 1.4.x),
 * so what passes here is what the worker runs.
 *
 * Two blocks: one in San Francisco, one in Boston. Nothing in the tables is
 * a city, so the two are held side by side under one set of types.
 */
describe('world tables', () => {
  let conn: DuckDBConnection
  let dir: string
  let vocab: string
  const sql = (path: string) => path.replace(/\\/g, '/')
  const SF = [-122.43, 37.76] as const
  const BOS = [-71.06, 42.36] as const
  const key = ([lng, lat]: readonly [number, number]) => { const b = blockAt(lng, lat); return blockKey(b.x, b.y) }
  const file = (name: string) => sql(join(dir, name))
  let held: string[] = []

  const rows = async (query: string) => (await conn.runAndReadAll(query)).getRowObjects()
  const describeTable = async (table: string) =>
    Object.fromEntries((await rows(`DESCRIBE ${table}`)).map((row) => [String(row.column_name), String(row.column_type)]))

  /** Set the world up and hold both blocks, as a desktop does. */
  const load = async () => {
    for (const statement of dropWorldTablesSql(held)) await conn.run(statement)
    for (const statement of worldTablesSql(vocab)) await conn.run(statement)
    await conn.run(blockCellSql(key(SF), file('sf.parquet')))
    await conn.run(blockCellSql(key(BOS), file('bos.parquet')))
    held = [windowCellTable(key(SF)), windowCellTable(key(BOS))]
    await conn.run(windowViewSql(held))
  }

  beforeAll(async () => {
    conn = await (await DuckDBInstance.create(':memory:')).connect()
    dir = mkdtempSync(join(tmpdir(), 'world-tables-'))
    vocab = file('vocab.parquet')
    const block = (values: string) => `
      SELECT * REPLACE (
        CAST(diameter_at_breast_height AS DOUBLE) AS diameter_at_breast_height,
        -- Written as the pipeline writes it: whole ten-millionths of a degree.
        CAST(round(latitude_e7 * ${COORDINATE_SCALE}) AS INTEGER) AS latitude_e7,
        CAST(round(longitude_e7 * ${COORDINATE_SCALE}) AS INTEGER) AS longitude_e7, CAST(crown_width_m AS DOUBLE) AS crown_width_m,
        CAST(predicted_crown_width_m AS FLOAT) AS predicted_crown_width_m,
        CAST(height_m AS FLOAT) AS height_m, CAST(predicted_height_m AS FLOAT) AS predicted_height_m
      ) FROM (VALUES ${values}) v(${WORLD_BLOCK_COLUMNS.join(', ')})`
    // id, city, source, species, cultivar, display name, form, notable, planted, dbh, crown, predicted crown,
    // height, predicted height, lat, lon, photo
    await conn.run(`COPY (${block(`
      ('sf-1', 'USSFO', 'SF_OPENDATA', 'Quercus agrifolia', NULL, 'Coast live oak', 'spreading', true, DATE '2001-03-04', 12.5, 9.5, 7.0, 14.5, 11.0, 37.760, -122.430, NULL),
      ('sf-2', 'USSFO', 'SF_OPENDATA', 'Washingtonia robusta', NULL, 'Mexican fan palm', 'palm', NULL, NULL, NULL, NULL, 6.0, NULL, 10.0, 37.7601, -122.4301, NULL),
      ('sf-3', 'USSFO', 'COMMUNITY_USSFO', 'Cupressus macrocarpa', 'Goldcrest', 'Monterey cypress', 'default', NULL, NULL, 30, NULL, NULL, NULL, NULL, 37.7602, -122.4302, 'https://p/3.jpg'),
      ('sf-4', 'USSFO', 'OSM_USSFO', 'Palm', NULL, 'Palm (species not recorded)', 'palm', NULL, NULL, 4, NULL, NULL, NULL, NULL, 37.7603, -122.4303, NULL),
      ('sf-5', 'USSFO', 'OSM_USSFO', 'Acer rubrum', 'October Glory', 'Acer rubrum', 'drifted_form', NULL, NULL, 8, NULL, 3.0, NULL, 8.5, 37.7604, -122.4304, NULL),
      ('sf-nowhere', 'USSFO', 'OSM_USSFO', 'Acer rubrum', NULL, 'Acer rubrum', 'default', NULL, NULL, 8, NULL, NULL, NULL, NULL, NULL, NULL, NULL)
    `)}) TO '${file('sf.parquet')}' (FORMAT PARQUET)`)
    await conn.run(`COPY (${block(`
      ('bos-1', 'USBOS', 'BOS_OPENDATA', 'Acer rubrum', NULL, 'Red maple', 'broadleaf', NULL, NULL, 14, NULL, 8.0, 12.0, 11.0, 42.360, -71.060, NULL),
      ('bos-2', 'USBOS', 'PREDICTED_USBOS', 'Unknown', NULL, 'Unknown', 'default', NULL, NULL, NULL, NULL, 5.0, NULL, NULL, 42.361, -71.061, NULL)
    `)}) TO '${file('bos.parquet')}' (FORMAT PARQUET)`)
    // The world's vocabulary: every value of the ENUM columns over every block.
    const both = `read_parquet(['${file('sf.parquet')}', '${file('bos.parquet')}'])`
    await conn.run(`COPY (${Object.values(VOCAB_KINDS).map((column) =>
      `SELECT '${column}' AS kind, ${column} AS value FROM ${both} WHERE ${column} IS NOT NULL GROUP BY 2`).join(' UNION ALL ')}
    ) TO '${vocab}' (FORMAT PARQUET)`)
    await load()
  })
  afterAll(() => {
    conn.closeSync()
    rmSync(dir, { recursive: true, force: true })
  })

  test('the row keeps low-cardinality strings as world ENUMs, one tile index pair, and its place in its block', async () => {
    const columns = await describeTable(TREES_TABLE)
    for (const column of ['species', 'display_name', 'cultivar', 'data_source', 'city']) expect(columns[column]).toMatch(/^ENUM\(/)
    // A tree's own name is not on the row: one bit says it has one, the card reads the text.
    expect(columns.notable).toBe('BOOLEAN')
    expect(columns.tree_name).toBeUndefined()
    expect(columns.tree_form).toMatch(/^ENUM\('default', 'palm'/)
    expect(columns.predicted_crown_width_m).toBe('FLOAT')
    expect(columns.rn).toBe('UINTEGER')
    expect(Object.keys(columns).filter((c) => /tile_z/.test(c)).sort()).toEqual([`xtile_z${TILE_INDEX_ZOOM}`, `ytile_z${TILE_INDEX_ZOOM}`])
    // The measurements the card and the chat print stay decimal (the blocks round a crown to the centimetre).
    expect(columns.diameter_at_breast_height).toBe('DOUBLE')
    expect(columns.crown_width_m).toBe('DOUBLE')
    expect(columns.latitude).toBe('DOUBLE')
    const types = (await rows(`SELECT type_name FROM duckdb_types() WHERE logical_type = 'ENUM' AND NOT internal ORDER BY 1`)).map((row) => String(row.type_name))
    expect(types).toEqual([...Object.values(CITY_ENUM_TYPES)].sort())
    // One vocabulary for the world: both cities are values of one type.
    expect((await rows(`SELECT unnest(enum_range(NULL::${CITY_ENUM_TYPES.city})) AS v ORDER BY 1`)).map((r) => r.v)).toEqual(['USBOS', 'USSFO'])
  })

  test('a row is named by its block and its position in the block file', async () => {
    const sf = await rows(`SELECT tree_id, rn FROM ${windowCellTable(key(SF))} ORDER BY rn`)
    // The file's own order, the unplaced row's slot left out.
    expect(sf.map((r) => [r.tree_id, r.rn])).toEqual([['sf-1', 0], ['sf-2', 1], ['sf-3', 2], ['sf-4', 3], ['sf-5', 4]])
    const bos = await rows(`SELECT tree_id FROM ${windowCellTable(key(BOS))} WHERE rn = 1`)
    expect(bos.map((r) => r.tree_id)).toEqual(['bos-2'])
  })

  test('a format-1 block, its position stored as doubles, reads to the same rows and degrees', async () => {
    await conn.run(`COPY (SELECT * EXCLUDE (latitude_e7, longitude_e7),
        latitude_e7 / ${COORDINATE_SCALE}.0 AS latitude, longitude_e7 / ${COORDINATE_SCALE}.0 AS longitude
      FROM read_parquet('${file('sf.parquet')}')) TO '${file('sf_v1.parquet')}' (FORMAT PARQUET)`)
    const at = cellAt(SF[0], SF[1])
    const cell = cellKey(at.x, at.y)
    const read = async (name: string, table: string) => {
      const staging = windowStagingSql(table, [file(name)], [cell], cellsBounds([cell]), CELL_ZOOM)
      await conn.run(staging.create)
      const out = await rows(`SELECT tree_id, latitude, longitude, rn FROM ${table} ORDER BY rn`)
      await conn.run(`DROP TABLE ${table}`)
      return out
    }
    const scaled = await read('sf.parquet', 'staging_e7')
    setBlockPositions('degrees')
    try {
      const doubles = await read('sf_v1.parquet', 'staging_degrees')
      expect(scaled.length).toBeGreaterThan(0)
      expect(doubles).toEqual(scaled)
      // The degrees are the ones written, to the unit they were stored in.
      expect(Number(scaled[0].latitude)).toBeCloseTo(37.76, 7)
    } finally {
      setBlockPositions('e7')
    }
  })

  test('the trees view presents the published schema as VARCHAR over every block held and drops unplaced rows', async () => {
    expect(await describeTable(TREES_VIEW)).toEqual({
      tree_id: 'VARCHAR', city: 'VARCHAR', data_source: 'VARCHAR', plant_date: 'DATE',
      species: 'VARCHAR', cultivar: 'VARCHAR', crown_width_m: 'DOUBLE', latitude: 'DOUBLE', longitude: 'DOUBLE',
      diameter_at_breast_height: 'DOUBLE', submission_photo_url: 'VARCHAR',
    })
    expect((await rows(`SELECT tree_id FROM ${TREES_VIEW} ORDER BY 1`)).map((r) => r.tree_id))
      .toEqual(['bos-1', 'bos-2', 'sf-1', 'sf-2', 'sf-3', 'sf-4', 'sf-5'])
    // The cultivar is the source's own, as published. tree_name (a tree's own
    // name) is not in the view: the card reads it, the chat does not
    // (docs/NAMED_TREES_AND_CROWN_POSITION.md).
    const names = await rows(`SELECT tree_id, cultivar FROM ${TREES_VIEW} WHERE city = 'USSFO' ORDER BY 1`)
    expect(names.map((r) => [r.tree_id, r.cultivar])).toEqual([
      ['sf-1', null], ['sf-2', null], ['sf-3', 'Goldcrest'], ['sf-4', null], ['sf-5', 'October Glory'],
    ])
  })

  test('display names, forms and predictions are the block\'s columns; a form outside the vocabulary is default', async () => {
    const got = (await rows(
      `SELECT tree_id, CAST(display_name AS VARCHAR) AS name, CAST(tree_form AS VARCHAR) AS form, dbh,
              predicted_crown_width_m AS width, height_m AS h, predicted_height_m AS p
       FROM ${TREES_TABLE} WHERE city = 'USSFO' ORDER BY 1`,
    )).map((r) => [r.tree_id, r.name, r.form, r.dbh, r.width, r.h, r.p])
    expect(got).toEqual([
      ['sf-1', 'Coast live oak', 'spreading', 12.5, 7, 14.5, 11],
      ['sf-2', 'Mexican fan palm', 'palm', 3, 6, null, 10],
      ['sf-3', 'Monterey cypress', 'default', 30, null, null, null],
      ['sf-4', 'Palm (species not recorded)', 'palm', 4, null, null, null],
      ['sf-5', 'Acer rubrum', 'default', 8, 3, null, 8.5],
    ])
  })

  test('the notable bit is true on a notable tree and null on every other', async () => {
    const got = await rows(`SELECT tree_id, notable FROM ${TREES_TABLE} ORDER BY 1`)
    expect(got.filter((r) => r.notable !== null).map((r) => [r.tree_id, r.notable])).toEqual([['sf-1', true]])
  })

  test('every zoom up to 20 shifts the stored index to the value the formula gives', async () => {
    for (const z of [0, 5, 11, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22]) {
      const span = `(${WEB_MERCATOR_WORLD} / pow(2, ${z}))`
      const got = await rows(`
        SELECT
          ${tileIndexSql('tf', 'x', z)} AS x, ${tileIndexSql('tf', 'y', z)} AS y,
          CAST(floor((tf.x_3857 + ${WEB_MERCATOR_MAX}) / ${span}) AS INTEGER) AS fx,
          CAST(floor((${WEB_MERCATOR_MAX} - tf.y_3857) / ${span}) AS INTEGER) AS fy
        FROM ${TREES_TABLE} tf`)
      for (const row of got) expect([z, row.x, row.y]).toEqual([z, row.fx, row.fy])
    }
  })

  test('a row\'s block is the key its file is published under', async () => {
    const got = await rows(`SELECT DISTINCT CAST(city AS VARCHAR) AS city, ${windowCellSql('tf', BLOCK_ZOOM)} AS block FROM ${TREES_TABLE} tf ORDER BY 1`)
    expect(got.map((r) => [r.city, Number(r.block)])).toEqual([['USBOS', key(BOS)], ['USSFO', key(SF)]])
  })

  test('colours are a CASE over the form until an override table exists, which then wins per tree', async () => {
    const plain = colorSql('tf', false)
    expect(plain.join).toBe('')
    const sf = `${windowCellTable(key(SF))} tf`
    const defaults = await rows(`SELECT tree_id, ${plain.expr} AS c FROM ${sf} ORDER BY 1`)
    expect(defaults.map((r) => r.c)).toEqual([
      CATEGORY_COLORS.spreading, CATEGORY_COLORS.palm, CATEGORY_COLORS.default, CATEGORY_COLORS.palm, CATEGORY_COLORS.default,
    ])
    await conn.run(`CREATE TEMP TABLE ${COLOR_OVERRIDE_TABLE} AS SELECT ${treeKeySql("'sf-1'")} AS tree_key, '#ff0000' AS display_color`)
    const over = colorSql('tf', true)
    const colours = await rows(`SELECT tf.tree_id, ${over.expr} AS c FROM ${sf} ${over.join} ORDER BY 1`)
    expect(colours.map((r) => r.c)).toEqual([
      '#ff0000', CATEGORY_COLORS.palm, CATEGORY_COLORS.default, CATEGORY_COLORS.palm, CATEGORY_COLORS.default,
    ])
    await conn.run(`DROP TABLE ${COLOR_OVERRIDE_TABLE}`)
  })

  /** One species' shade table row, the same list in every phase, so the season does not matter here. */
  const shadeRowSql = (list: string) => packedShadeSql(`SELECT 'Washingtonia robusta' AS species, ${list} AS growing, ${list} AS autumn, ${list} AS bare, 0 AS drop_timing, 0 AS leaf_timing`)

  test('the leaf-shade scheme picks a shade by tree id per point and the first shade per overview cell', async () => {
    await conn.run(`CREATE TEMP TABLE ${SPECIES_SHADE_TABLE} AS ${shadeRowSql("['#e8c547', '#c0392b']")}`)
    const sf = `${windowCellTable(key(SF))} tf`
    const points = colorSql('tf', false, 'shade')
    expect(points.join).toContain(SPECIES_SHADE_TABLE)
    const perTree = await rows(`SELECT tf.tree_id, ${points.expr} AS c FROM ${sf} ${points.join} ORDER BY 1`)
    // The one Washingtonia takes one of its two shades; every other tree is grey.
    expect(perTree.filter((r) => ['#e8c547', '#c0392b'].includes(String(r.c)))).toHaveLength(1)
    expect(perTree.filter((r) => r.c === UNKNOWN_SHADE_COLOR)).toHaveLength(4)
    const cells = colorSql('tf', false, 'shade', { aggregated: true })
    const perCell = await rows(`SELECT DISTINCT ${cells.expr} AS c FROM ${sf} ${cells.join} ORDER BY 1`)
    expect(perCell.map((r) => r.c)).toEqual([UNKNOWN_SHADE_COLOR, '#e8c547'])
    await conn.run(`DROP TABLE ${SPECIES_SHADE_TABLE}`)
  })

  test('each palette of leaf shades comes from its own table', async () => {
    const painted: Record<ShadeTier, string> = { overview: '#5a8a3c', fine: '#4e8b39' }
    for (const [tier, table] of Object.entries(SHADE_TABLES) as [ShadeTier, string][]) {
      await conn.run(`CREATE TEMP TABLE ${table} AS ${shadeRowSql(`['${painted[tier]}']`)}`)
    }
    const sf = `${windowCellTable(key(SF))} tf`
    const read = async (shades?: ShadeTier) => {
      const color = colorSql('tf', false, 'shade', shades ? { shades } : {})
      return (await rows(`SELECT DISTINCT ${color.expr} AS c FROM ${sf} ${color.join} ORDER BY 1`)).map((r) => r.c)
    }
    expect(await read()).toEqual([painted.overview, UNKNOWN_SHADE_COLOR])
    for (const tier of Object.keys(SHADE_TABLES) as ShadeTier[]) expect(await read(tier)).toEqual([painted[tier], UNKNOWN_SHADE_COLOR])
    for (const table of Object.values(SHADE_TABLES)) await conn.run(`DROP TABLE ${table}`)
  })

  test('the trunk scheme colours a row by its recorded diameter, and a missing one as unknown, with no table', async () => {
    const scheme = colorSql('tf', false, 'dbh')
    expect(scheme.join).toBe('')
    const got = await rows(`SELECT tree_id, ${scheme.expr} AS c FROM ${TREES_TABLE} tf ORDER BY 1`)
    expect(Object.fromEntries(got.map((r) => [r.tree_id, r.c]))).toEqual({
      'bos-1': DBH_COLORS.under24, 'bos-2': DBH_COLORS.unknown,
      // sf-2 has no recorded diameter: unknown, not the default size's band.
      'sf-1': DBH_COLORS.under24, 'sf-2': DBH_COLORS.unknown, 'sf-3': DBH_COLORS.over24, 'sf-4': DBH_COLORS.under6, 'sf-5': DBH_COLORS.under12,
    })
  })

  test('chat SQL over the view and literal comparisons on the table behave as with VARCHAR', async () => {
    const chat = await rows(`
      SELECT COALESCE(species, 'Unknown') AS s, count(*) AS n FROM ${TREES_VIEW}
      WHERE city = 'USSFO' AND (species LIKE '%a%' OR species IS NULL) GROUP BY 1 ORDER BY 1`)
    expect(chat.map((r) => [r.s, Number(r.n)])).toEqual([
      ['Cupressus macrocarpa', 1], ['Palm', 1], ['Quercus agrifolia', 1], ['Washingtonia robusta', 1],
    ])
    // A species no block has is unequal, not an error.
    expect(Number((await rows(`SELECT count(*) AS n FROM ${TREES_TABLE} WHERE species = 'Ginkgo biloba'`))[0].n)).toBe(0)
    expect(Number((await rows(`SELECT count(*) AS n FROM ${TREES_TABLE} WHERE species = 'Palm' AND city = 'USSFO'`))[0].n)).toBe(1)
  })

  test('a scoped read names only its cells, and a query\'s own FROM trees follows it there', async () => {
    const boston = scopeSql([windowCellTable(key(BOS))])
    expect(boston).toBe(windowCellTable(key(BOS)))
    expect(scopeSql([])).not.toMatch(/trees_cell_/)
    expect(Number((await rows(`SELECT count(*) AS n FROM ${scopeSql(held)} tf`))[0].n)).toBe(7)
    // The URL filter's shape: written against the published schema, run over Boston alone.
    const filtered = await rows(`
      WITH trees AS (${treesSelectSql(boston)}),
      base AS (SELECT * FROM trees WHERE tree_id IN (SELECT tree_id FROM trees WHERE species IN ('Acer rubrum')))
      SELECT tf.tree_id FROM base INNER JOIN ${boston} tf ON base.tree_id = tf.tree_id ORDER BY 1`)
    // sf-5 is an Acer rubrum too, and is not read.
    expect(filtered.map((r) => r.tree_id)).toEqual(['bos-1'])
  })

  // The SQL is the shape the resolver returns for a rule compiled against
  // models/map_trees.preql: its own WITH, quoted identifiers, `"trees"` as
  // the one tree source, the species dimension joined by name.
  describe('the chat\'s standing rule', () => {
    const FILTER = 'rule_filter_test'
    const rule = (where: string, color = '') => `
WITH
highfalutin as (
SELECT "dim"."species" as "species", "dim"."genus" as "genus" FROM rule_species as "dim"
)
SELECT
    "map_trees"."tree_id" as "tree_id"${color}
FROM
    "highfalutin"
    INNER JOIN "trees" as "map_trees" on "highfalutin"."species" = "map_trees"."species"
WHERE ${where};`
    const OAKS_AND_MAPLES = rule(`"highfalutin"."genus" in ('Quercus', 'Acer')`,
      `,\n    CASE WHEN "highfalutin"."genus" = 'Quercus' THEN '#aa5500' ELSE '#cc0000' END as "override_color"`)
    const ask = async (sql: string, table: string, color: boolean) => {
      const apply = treeRuleApplySql(sql, scopeSql([table]), color, FILTER)
      await conn.run(apply.stage)
      for (const statement of apply.add) await conn.run(statement)
      const met = (await rows(apply.colors)).map((r) => String(r.display_color)).sort()
      await conn.run(apply.drop)
      return met
    }
    const matched = async () => (await rows(`
      SELECT tf.tree_id FROM ${TREES_TABLE} tf JOIN ${FILTER} f ON ${treeKeySql('tf.tree_id')} = f.tree_key ORDER BY 1`)).map((r) => r.tree_id)

    beforeAll(async () => {
      await conn.run(`CREATE OR REPLACE TABLE rule_species AS SELECT * FROM (VALUES
        ('Quercus agrifolia', 'Quercus'), ('Acer rubrum', 'Acer'), ('Washingtonia robusta', 'Washingtonia')) v(species, genus)`)
    })

    test('is asked of one cell at a time, and the next city\'s cell answers the same rule', async () => {
      for (const statement of treeRuleTablesSql(FILTER)) await conn.run(statement)
      // San Francisco is held first: its oak and its maple, not Boston's.
      expect(await ask(OAKS_AND_MAPLES, windowCellTable(key(SF)), true)).toEqual(['#aa5500', '#cc0000'])
      expect(await matched()).toEqual(['sf-1', 'sf-5'])
      // The camera reaches Boston: its cell is asked on its own and adds its maple.
      expect(await ask(OAKS_AND_MAPLES, windowCellTable(key(BOS)), true)).toEqual(['#cc0000'])
      expect(await matched()).toEqual(['bos-1', 'sf-1', 'sf-5'])
      const colours = await rows(`
        SELECT tf.tree_id, ${colorSql('tf', true).expr} AS color FROM ${TREES_TABLE} tf ${colorSql('tf', true).join} ORDER BY 1`)
      expect(Object.fromEntries(colours.map((r) => [r.tree_id, r.color]))).toMatchObject({
        'sf-1': '#aa5500', 'sf-5': '#cc0000', 'bos-1': '#cc0000', 'sf-2': CATEGORY_COLORS.palm,
      })
    })

    test('a cell asked twice lists each tree once, and a dropped cell takes its answers with it', async () => {
      await ask(OAKS_AND_MAPLES, windowCellTable(key(SF)), true)
      expect(await matched()).toEqual(['bos-1', 'sf-1', 'sf-5'])
      expect(Number((await rows(`SELECT count(*) AS n FROM ${COLOR_OVERRIDE_TABLE}`))[0].n)).toBe(3)
      for (const statement of treeRuleForgetSql(scopeSql([windowCellTable(key(SF))]), FILTER)) await conn.run(statement)
      expect(await matched()).toEqual(['bos-1'])
      expect(Number((await rows(`SELECT count(*) AS n FROM ${COLOR_OVERRIDE_TABLE}`))[0].n)).toBe(1)
    })

    test('a rule over the tree\'s own columns reads the published schema, and a filter alone keeps no colours', async () => {
      for (const statement of treeRuleTablesSql(FILTER)) await conn.run(statement)
      const big = `SELECT "map_trees"."tree_id" as "tree_id" FROM "trees" as "map_trees" WHERE "map_trees"."city" = 'USSFO' and "map_trees"."diameter_at_breast_height" > 10`
      expect(await ask(big, windowCellTable(key(SF)), false)).toEqual([])
      expect(await ask(big, windowCellTable(key(BOS)), false)).toEqual([])
      expect(await matched()).toEqual(['sf-1', 'sf-3'])
      expect(Number((await rows(`SELECT count(*) AS n FROM ${COLOR_OVERRIDE_TABLE}`))[0].n)).toBe(0)
      // The rows it is asked of are the scope's alone, whatever else is held.
      expect((await rows(treeRuleRowsSql(`SELECT tree_id FROM trees`, windowCellTable(key(BOS)), false))).length).toBe(2)
      await conn.run(`DROP TABLE ${FILTER}`)
      await conn.run(`DROP TABLE ${COLOR_OVERRIDE_TABLE}`)
    })

    test('the colours a rule names are known before a row is read', () => {
      expect(hexLiterals(OAKS_AND_MAPLES)).toEqual(['#aa5500', '#cc0000'])
      expect(hexLiterals(`SELECT tree_id, "dim"."foliage_colors"[1] AS override_color FROM trees`)).toEqual([])
    })
  })

  test('a phone cuts its finer cells out of a block in one scan, each into its own table', async () => {
    const at = cellAt(SF[0], SF[1])
    const cell = cellKey(at.x, at.y)
    const staging = windowStagingSql('staging_test', [file('sf.parquet')], [cell], cellsBounds([cell]), CELL_ZOOM)
    await conn.run(staging.create)
    const counts = await rows(staging.counts)
    const expected = Number((await rows(`SELECT count(*) AS n FROM ${windowCellTable(key(SF))} tf WHERE ${windowCellSql('tf', CELL_ZOOM)} = ${cell}`))[0].n)
    expect(expected).toBeGreaterThan(0)
    expect(counts.map((r) => [Number(r.cell), Number(r.n)])).toEqual([[cell, expected]])
    // The cell's table is the block table's shape; the two cannot coexist under one name, so check it under the staging name.
    expect(await describeTable('staging_test')).toEqual(await describeTable(windowCellTable(key(SF))))
    expect(windowCellSplitSql('staging_test', cell, CELL_ZOOM)).toContain(windowCellTable(cell))
    await conn.run('DROP TABLE staging_test')
  })

  test('the bookmark\'s city-wide reads come from its projection file, or from nothing', async () => {
    await conn.run(publishedTreesViewSql(file('sf.parquet')))
    expect(Number((await rows(`SELECT count(*) AS n FROM ${PUBLISHED_TREES_VIEW}`))[0].n)).toBe(6)
    await conn.run(publishedTreesViewSql(null))
    expect(Number((await rows(`SELECT count(*) AS n FROM ${PUBLISHED_TREES_VIEW}`))[0].n)).toBe(0)
  })

  test('a reset drops and rebuilds every table and type', async () => {
    await load()
    expect(Number((await rows(`SELECT count(*) AS n FROM ${TREES_VIEW}`))[0].n)).toBe(7)
  })
})
