import { afterAll, beforeAll, describe, expect, test } from 'vitest'
import { DuckDBInstance, type DuckDBConnection } from '@duckdb/node-api'
import { crownQuery } from './crownQuery'
import { colorSql } from './cityTables'
import { CATEGORY_COLORS } from '../treeFormColors'
import {
  CROWN_DISTANCE_MAX, MAX_CROWNS, MAX_SPRITE_ASPECT, MAX_TREE_SPRITES, MIN_SPRITE_ASPECT,
  crownZoomOpacity, spriteAspect, spriteOpacity, spriteViewShape, SPRITE_BASE_OPACITY, SPRITE_CROWN_ZOOM_START, SPRITE_OPAQUE_ZOOM, SPRITE_FULL_OPACITY_ZOOM, validCrownWidth, validTreeHeight,
} from '../lib/treeCrowns'

const BROADLEAF = CATEGORY_COLORS.broadleaf

describe('nearby crown query', () => {
  let conn: DuckDBConnection
  beforeAll(async () => {
    conn = await (await DuckDBInstance.create(':memory:')).connect()
    // The city load folds the published prediction into the row
    // (`predicted_crown_width_m`); a city without a reachable prediction file
    // has the column all null. `wrong-city` stands for a prediction row the
    // load's `WHERE city = ...` already excluded.
    await conn.run(`CREATE TABLE trees_fast (
      tree_id VARCHAR, city VARCHAR, longitude DOUBLE, latitude DOUBLE,
      x_3857 DOUBLE, y_3857 DOUBLE, crown_width_m DOUBLE, predicted_crown_width_m FLOAT);
      CREATE TABLE __tree_color_override (tree_key UBIGINT, display_color VARCHAR);`)
    await conn.run(`INSERT INTO trees_fast VALUES
      ('measured', 'USSFO', 0, 0, 0, 0, 12, 8),
      ('predicted', 'USSFO', 0, 0, 10, 0, NULL, 7),
      ('missing', 'USSFO', 0, 0, 20, 0, NULL, NULL),
      ('invalid', 'USSFO', 0, 0, 30, 0, 'NaN', 9),
      ('huge', 'USSFO', 0, 0, 40, 0, 1000, 'Infinity'),
      ('far', 'USSFO', 0, 0, 10000, 0, 10, NULL),
      ('edge', 'USSFO', 0, 0, 1700, 0, 10, NULL),
      ('wrong-city', 'USSFO', 0, 0, 50, 0, NULL, NULL);
      INSERT INTO __tree_color_override VALUES (hash('predicted'), '#abcdef');`)
    await conn.run(`ALTER TABLE trees_fast ADD COLUMN tree_form VARCHAR DEFAULT 'broadleaf'; ALTER TABLE trees_fast ADD COLUMN dbh DOUBLE DEFAULT 18;
      ALTER TABLE trees_fast ADD COLUMN height_m FLOAT; ALTER TABLE trees_fast ADD COLUMN predicted_height_m FLOAT;
      ALTER TABLE trees_fast ADD COLUMN notable BOOLEAN`)
  })
  afterAll(() => conn.closeSync())
  const camera = { lng: 0, lat: 0, altitude: 800 }
  const color = colorSql('tf', false)
  const run = async (base = 'SELECT tree_id FROM trees_fast', eye = camera, colour = color) =>
    (await conn.runAndReadAll(crownQuery(eye, base, colour))).getRowObjects().map(({ category: _category, dbh: _dbh, height: _height, notable: _notable, species_code: _speciesCode, season_hash: _seasonHash, ...row }) => row)

  test('prefers measurements, uses published predictions, rejects missing and corrupt widths', async () => {
    expect(await run()).toEqual([
      { id: 'measured', lng: 0, lat: 0, width: 12, measured: true, color: BROADLEAF },
      { id: 'predicted', lng: 0, lat: 0, width: 7, measured: false, color: BROADLEAF },
      { id: 'invalid', lng: 0, lat: 0, width: 9, measured: false, color: BROADLEAF },
    ])
  })

  test('an active colour override wins where it has a row and falls back elsewhere', async () => {
    const rows = await run(undefined, camera, colorSql('tf', true))
    expect(rows.map(row => [row.id, row.color])).toEqual([
      ['measured', BROADLEAF], ['predicted', '#abcdef'], ['invalid', BROADLEAF],
    ])
  })

  test('honors the visible query and deduplicates tree IDs', async () => {
    const rows = await run("SELECT 'predicted' AS tree_id UNION ALL SELECT 'predicted'")
    expect(rows.map(row => row.id)).toEqual(['predicted'])
  })

  test('bounds by 3D camera distance, not distance from the target or viewport extent', async () => {
    expect((await run(undefined, { ...camera, altitude: 0 })).map(row => row.id)).toContain('edge')
    expect(await run(undefined, { ...camera, altitude: CROWN_DISTANCE_MAX })).toEqual([])
  })

  test('measured crowns survive an absent prediction publication', async () => {
    // A load with no reachable prediction file leaves the column null.
    await conn.run(`CREATE TABLE saved AS SELECT tree_id, predicted_crown_width_m FROM trees_fast;
      UPDATE trees_fast SET predicted_crown_width_m = NULL`)
    try {
      expect((await run()).map(row => row.id)).toEqual(['measured'])
    } finally {
      await conn.run(`UPDATE trees_fast SET predicted_crown_width_m = s.predicted_crown_width_m FROM saved s WHERE trees_fast.tree_id = s.tree_id;
        DROP TABLE saved`)
    }
  })

  test('a valid measured height wins, then the prediction; corrupt ones are dropped', async () => {
    await conn.run(`UPDATE trees_fast SET height_m = 18, predicted_height_m = 11 WHERE tree_id = 'measured';
      UPDATE trees_fast SET predicted_height_m = 9 WHERE tree_id = 'predicted';
      UPDATE trees_fast SET height_m = 'NaN', predicted_height_m = 500 WHERE tree_id = 'invalid'`)
    try {
      const rows = (await conn.runAndReadAll(crownQuery(camera, 'SELECT tree_id FROM trees_fast', color))).getRowObjects()
      expect(Object.fromEntries(rows.map(row => [row.id, row.height]))).toEqual({ measured: 18, predicted: 9, invalid: null })
    } finally {
      await conn.run(`UPDATE trees_fast SET height_m = NULL, predicted_height_m = NULL`)
    }
  })

  test('the unfiltered query skips the filter and returns what a filter over every tree does', async () => {
    const view = { ...camera, altitude: 3000, bounds: { west: -1, east: 1, south: -1, north: 1 } }
    const ids = async (base: string | null) => (await conn.runAndReadAll(crownQuery(view, base, color))).getRowObjects().map(row => row.id)
    const sql = crownQuery(view, null, color)
    expect(sql).not.toMatch(/\bbase\b/)
    expect(await ids(null)).toEqual(await ids('SELECT tree_id FROM trees_fast'))
    expect(await ids("SELECT tree_id FROM trees_fast WHERE tree_id = 'measured'")).toEqual(['measured'])
  })

  test('desktop first batches include missing widths and distant markers with sizing already resolved', async () => {
    const rows = (await conn.runAndReadAll(crownQuery({ ...camera, altitude: 3000,
      bounds: { west: -1, east: 1, south: -1, north: 1 } }, 'SELECT tree_id FROM trees_fast', color))).getRowObjects()
    expect(rows.find(row => row.id === 'measured')?.width).toBe(12)
    expect(rows.find(row => row.id === 'predicted')?.width).toBe(7)
    expect(rows.find(row => row.id === 'missing')?.width).toBeNull()
    expect(rows.some(row => row.id === 'far')).toBe(true)
    const empty = (await conn.runAndReadAll(crownQuery({ ...camera,
      bounds: { west: 1, east: 2, south: 1, north: 2 } }, 'SELECT tree_id FROM trees_fast', color))).getRowObjects()
    expect(empty).toEqual([])
  })

  test('desktop density budget is finite even for flat viewports', async () => {
    await conn.run(`INSERT INTO trees_fast SELECT 'view-' || i, 'USSFO', 0, 0, i, 0, NULL, NULL, 'broadleaf', 18, NULL, NULL, NULL FROM range(${MAX_TREE_SPRITES + 50}) t(i)`)
    const rows = (await conn.runAndReadAll(crownQuery({ ...camera,
      bounds: { west: -180, east: 180, south: -85, north: 85 } }, "SELECT tree_id FROM trees_fast WHERE tree_id LIKE 'view-%'", color))).getRowObjects()
    expect(rows).toHaveLength(MAX_TREE_SPRITES)
    expect(rows[0].id).toBe('view-0')
    expect(rows[rows.length - 1]?.id).toBe(`view-${MAX_TREE_SPRITES - 1}`)
  })

  test('desktop queries spend the budget only inside the view footprint', async () => {
    await conn.run(`INSERT INTO trees_fast VALUES
      ('visible-far', 'USSFO', 0.5, 0, 55659, 0, 12, NULL, 'broadleaf', 18, NULL, NULL, NULL)`)
    // The bounds hold every view- tree too; the footprint polygon holds only visible-far.
    const rows = (await conn.runAndReadAll(crownQuery({ ...camera,
      bounds: { west: -1, east: 1, south: -1, north: 1 },
      footprint: [[50000, -1000], [60000, -1000], [60000, 1000], [50000, 1000]],
    }, "SELECT tree_id FROM trees_fast WHERE tree_id LIKE 'view-%' OR tree_id = 'visible-far'", color))).getRowObjects()
    expect(rows.map(row => row.id)).toEqual(['visible-far'])
  })

  test('the optional distance cull drops desktop sprites past that ground distance', async () => {
    await conn.run(`INSERT INTO trees_fast VALUES
      ('cull-near', 'USSFO', 0.005, 0, 556, 0, 12, NULL, 'broadleaf', 18, NULL, NULL, NULL),
      ('cull-far', 'USSFO', 0.02, 0, 2226, 0, 12, NULL, 'broadleaf', 18, NULL, NULL, NULL)`)
    const view = { ...camera, altitude: 3000, bounds: { west: -1, east: 1, south: -1, north: 1 } }
    const base = "SELECT tree_id FROM trees_fast WHERE tree_id LIKE 'cull-%'"
    const ids = async (eye: typeof view & { spriteDistance?: number }) =>
      (await conn.runAndReadAll(crownQuery(eye, base, color))).getRowObjects().map(row => row.id)
    expect(await ids(view)).toEqual(['cull-near', 'cull-far'])
    // Ground metres, not 3D: the camera's 3 km of height does not count against it.
    expect(await ids({ ...view, spriteDistance: 1000 })).toEqual(['cull-near'])
    expect(() => crownQuery({ ...view, spriteDistance: 0 }, base, color)).toThrow('Invalid sprite distance')
  })

  test('dense neighborhoods return only the nearest bounded batch', async () => {
    await conn.run(`INSERT INTO trees_fast SELECT 'dense-' || i, 'USSFO', 0, 0, i / 10.0, 0, 5, NULL, 'broadleaf', 18, NULL, NULL, NULL FROM range(5000) t(i)`)
    const rows = await run("SELECT tree_id FROM trees_fast WHERE tree_id LIKE 'dense-%'")
    expect(rows).toHaveLength(MAX_CROWNS)
    expect(rows[0].id).toBe('dense-0')
    expect(rows[rows.length - 1]?.id).toBe(`dense-${MAX_CROWNS - 1}`)
  })

  test('latitude correction preserves the metre cutoff', async () => {
    // At latitude 60, a Mercator metre is half a ground metre.
    await conn.run(`INSERT INTO trees_fast VALUES
      ('north', 'USSFO', 0, 60, 2000, 8399737.889818357, 10, NULL, 'broadleaf', 18, NULL, NULL, NULL)`)
    expect((await run("SELECT 'north' AS tree_id", { lng: 0, lat: 60, altitude: 500 })).map(row => row.id)).toEqual(['north'])
  })
})

test('a sprite is drawn as tall as its height needs, within bounds', () => {
  for (const height of [null, undefined, 0, -1, NaN, Infinity, 500, '12']) expect(validTreeHeight(height)).toBe(false)
  expect(validTreeHeight(12.5)).toBe(true)
  // Proportions as drawn: an 8 m crown in 0.8 of the cell, a 9 m tree in 0.9 of it.
  expect(spriteAspect(8, 9, 0.8, 0.9)).toBeCloseTo(1)
  expect(spriteAspect(8, 18, 0.8, 0.9)).toBeCloseTo(2)
  expect(spriteAspect(8, 400, 0.8, 0.9)).toBe(1)
  expect(spriteAspect(8, 100, 0.8, 0.9)).toBe(MAX_SPRITE_ASPECT)
  expect(spriteAspect(30, 2, 0.8, 0.9)).toBe(MIN_SPRITE_ASPECT)
  // Without both dimensions, the artwork keeps its own proportions.
  expect(spriteAspect(null, 18, 0.8, 0.9)).toBe(1)
  expect(spriteAspect(8, null, 0.8, 0.9)).toBe(1)
})

test('zoom fades and invalid widths are bounded', () => {
  expect([15, 16.5, 17.25, 18, 22].map(crownZoomOpacity)).toEqual([0, 0, 0.5, 1, 1])
  for (const width of [null, undefined, 0, -1, NaN, Infinity, 1000, '5']) expect(validCrownWidth(width)).toBe(false)
  expect(validCrownWidth(0.5)).toBe(true)
  expect(validCrownWidth(60)).toBe(true)
  expect(spriteOpacity(SPRITE_CROWN_ZOOM_START)).toBe(0)
  expect(spriteOpacity(SPRITE_OPAQUE_ZOOM)).toBeCloseTo(SPRITE_BASE_OPACITY)
  expect(spriteOpacity(SPRITE_FULL_OPACITY_ZOOM)).toBe(1)
  // Seen level a sprite is upright and full height; from 75 degrees up it is a crown disc.
  expect(spriteViewShape(0)).toEqual({ squash: 1, top: 0 })
  expect(spriteViewShape(Math.sin(Math.PI / 6)).squash).toBeCloseTo(Math.cos(Math.PI / 6))
  expect(spriteViewShape(Math.sin(Math.PI / 6)).top).toBe(0)
  expect(spriteViewShape(Math.sin(75 * Math.PI / 180)).top).toBeCloseTo(1)
  expect(spriteViewShape(1).top).toBe(1)
  expect(() => crownQuery({ lng: NaN, lat: 0, altitude: 0 }, '', colorSql('tf', false))).toThrow('Invalid crown camera')
})

test('a desktop query takes its sprite budget from the camera', () => {
  const view = { lng: 0, lat: 0, altitude: 600, bounds: { west: -1, east: 1, south: -1, north: 1 } }
  expect(crownQuery(view, null, colorSql('tf', false))).toMatch(new RegExp(`LIMIT ${MAX_TREE_SPRITES}$`))
  expect(crownQuery({ ...view, spriteLimit: 5000 }, null, colorSql('tf', false))).toMatch(/LIMIT 5000$/)
  expect(() => crownQuery({ ...view, spriteLimit: 0 }, null, colorSql('tf', false))).toThrow('Invalid sprite limit')
})
