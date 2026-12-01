import { describe, expect, it } from 'vitest'
import { DuckDBInstance } from '@duckdb/node-api'
import {
  CHUNK_SIZE_M, CHUNK_ZOOM, MAX_POINT_PALETTE, POINT_FALLBACK_COLOR, bucketByChunk, gridOrderChunks, chunkFromKey, chunkKey, chunkLeafOff, chunkOrigin,
  chunksInBox, paletteIndexSql, pointChunkColorsSql, pointChunksSql, pointPalette,
} from './cityPoints'
import { CELL_ZOOM } from './cityWindow'
import { WEB_MERCATOR_MAX, WEB_MERCATOR_WORLD } from './cityTables'
import { FoliageLookup, foliageCell, leafCode } from '../lib/foliageSeason'
import { lngLatFrom3857 } from '../lib/treeDots'

const toX = (lng: number) => (lng * WEB_MERCATOR_MAX) / 180
const toY = (lat: number) => 6378137 * Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360))
const tile = (lng: number, lat: number, z: number) => {
  const n = 2 ** z
  const r = (lat * Math.PI) / 180
  return [Math.floor(((lng + 180) / 360) * n), Math.floor(((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n)]
}

describe('chunk grid', () => {
  it('is one global grid that nests the phone window cells', () => {
    expect(CHUNK_SIZE_M).toBeCloseTo(WEB_MERCATOR_WORLD / 4096, 6)
    expect(CELL_ZOOM - CHUNK_ZOOM).toBe(2)
    for (const [lng, lat] of [[-71.06, 42.36], [151.2, -33.87], [-0.1, 51.5], [139.7, 35.7]]) {
      const [tx, ty] = tile(lng, lat, CHUNK_ZOOM)
      const key = chunkKey(tx, ty)
      expect(chunkFromKey(key)).toEqual({ x: tx, y: ty })
      const [ox, oy] = chunkOrigin(key)
      const x = toX(lng), y = toY(lat)
      expect(x - ox).toBeGreaterThanOrEqual(0)
      expect(x - ox).toBeLessThan(CHUNK_SIZE_M)
      expect(y - oy).toBeGreaterThanOrEqual(0)
      expect(y - oy).toBeLessThan(CHUNK_SIZE_M)
    }
  })

  it('lists a box’s chunks nearest its centre first', () => {
    const [x, y] = [toX(-71.06), toY(42.36)]
    const keys = chunksInBox(x - CHUNK_SIZE_M, y - CHUNK_SIZE_M, x + CHUNK_SIZE_M, y + CHUNK_SIZE_M)
    expect(keys.length).toBe(9)
    const [tx, ty] = tile(-71.06, 42.36, CHUNK_ZOOM)
    expect(keys[0]).toBe(chunkKey(tx, ty))
  })
})

describe('chunkLeafOff', () => {
  // Species code 0 an open 'Quercus' (its genus share decides it), 1 a deciduous binomial, 2 an evergreen.
  const species = [
    { code: 0, deciduous: null, open_genus: 'Quercus' },
    { code: 1, deciduous: true, open_genus: null },
    { code: 2, deciduous: false, open_genus: null },
  ]
  const chunkOf = (lng: number, lat: number) => { const [x, y] = tile(lng, lat, CHUNK_ZOOM); return chunkKey(x, y) }
  /** Metres off a chunk's origin for a point in it. */
  const offset = (key: number, lng: number, lat: number) => { const [ox, oy] = chunkOrigin(key); return [toX(lng) - ox, toY(lat) - oy] }

  it('gives every tree of a chunk inside one degree cell its centre answer, at its own rank', () => {
    const key = chunkOf(-71.06, 42.36)
    const lookup = new FoliageLookup(species, [{ cell: foliageCell(42.36, -71.06), genus: 'Quercus', deciduous: true }])
    const points = [[-71.06, 42.36], [-71.061, 42.361], [-71.059, 42.359], [-71.06, 42.36]].map(([lng, lat]) => offset(key, lng, lat))
    const out = chunkLeafOff(lookup, [key], Uint32Array.of(0, 4), Float32Array.from(points, p => p[0]), Float32Array.from(points, p => p[1]), Int32Array.of(0, 1, 2, -1), Uint8Array.of(1, 2, 3, 4))
    expect(Array.from(out)).toEqual([leafCode(42.36, 1), leafCode(42.36, 2), 0, 0])
  })

  it('works out each tree in a chunk across a degree line', () => {
    const key = chunkOf(-71.5, 42.0005)
    const [ox, oy] = chunkOrigin(key)
    const [, south] = lngLatFrom3857(ox, oy)
    const [, north] = lngLatFrom3857(ox + CHUNK_SIZE_M, oy + CHUNK_SIZE_M)
    expect(Math.floor(south)).toBe(41)
    expect(Math.floor(north)).toBe(42)
    // Generic oaks drop their leaves north of the line and keep them south of it.
    const lookup = new FoliageLookup(species, [
      { cell: foliageCell(42.01, -71.5), genus: 'Quercus', deciduous: true },
      { cell: foliageCell(41.99, -71.5), genus: 'Quercus', deciduous: false },
    ])
    const points = [offset(key, -71.5, 42.001), offset(key, -71.5, 41.999)]
    const out = chunkLeafOff(lookup, [key], Uint32Array.of(0, 2), Float32Array.from(points, p => p[0]), Float32Array.from(points, p => p[1]), Int32Array.of(0, 0), Uint8Array.of(9, 9))
    expect(Array.from(out)).toEqual([leafCode(42.001, 9), 0])
  })
})

describe('pointPalette', () => {
  it('puts the fallback first, once, and caps at one byte', () => {
    expect(pointPalette(['#111111', POINT_FALLBACK_COLOR, '#111111', '#222222'])).toEqual([POINT_FALLBACK_COLOR, '#111111', '#222222'])
    const many = Array.from({ length: 400 }, (_, i) => `#${i.toString(16).padStart(6, '0')}`)
    expect(pointPalette(many)).toHaveLength(MAX_POINT_PALETTE + 1)
    expect(paletteIndexSql('tf.c', [POINT_FALLBACK_COLOR])).toEqual({ join: '', expr: 'CAST(0 AS UTINYINT)' })
  })
})

describe('bucketByChunk', () => {
  it('groups rows by chunk in the order asked, without losing any', () => {
    const { offsets, columns } = bucketByChunk([7, 3, 7, 9, 3, 7], [3, 7, 5], { v: new Uint32Array([0, 1, 2, 3, 4, 5]) })
    expect([...offsets]).toEqual([0, 2, 5, 5])
    expect([...columns.v]).toEqual([1, 4, 0, 2, 5])
  })
})

describe('gridOrderChunks', () => {
  it('stores each chunk’s rows in its draw grid’s cell order, columns kept together', () => {
    let seed = 7
    const rnd = () => { seed = (Math.imul(seed, 1103515245) + 12345) >>> 0; return seed / 2 ** 32 }
    const n = [3000, 0, 1200]
    const offsets = new Uint32Array([0, n[0], n[0], n[0] + n[2]])
    const total = n[0] + n[2]
    const x = Float32Array.from({ length: total }, () => rnd() * CHUNK_SIZE_M)
    const y = Float32Array.from({ length: total }, () => rnd() * CHUNK_SIZE_M)
    const id = Uint32Array.from({ length: total }, (_, i) => i)
    const before = new Map([...id].map((i) => [i, [x[i], y[i]]]))
    const grids = gridOrderChunks(offsets, x, y, { id })
    expect(grids).toHaveLength(3)
    for (let s = 0; s < 3; s++) {
      const g = grids[s]
      expect(g.start[g.cols * g.rows]).toBe(offsets[s + 1] - offsets[s])
      for (let c = 0; c < g.cols * g.rows; c++) {
        for (let k = g.start[c]; k < g.start[c + 1]; k++) {
          const i = offsets[s] + k
          expect(Math.min(g.cols - 1, Math.floor(x[i] / g.cell)) + Math.min(g.rows - 1, Math.floor(y[i] / g.cell)) * g.cols).toBe(c)
          expect(before.get(id[i])).toEqual([x[i], y[i]])
        }
      }
    }
  })
})

describe('point chunk SQL', () => {
  it('reads the chunks’ points from their origins, and their colours, by their place in the block file', async () => {
    const db = await DuckDBInstance.create(':memory:')
    const conn = await db.connect()
    // Two trees in one Boston chunk, one in the chunk east of it, one in Sydney.
    const trees: [string, number, number, number | null, string][] = [
      ['a', -71.0600, 42.3600, 3, '#111111'], ['b', -71.0601, 42.3601, 400, '#222222'],
      ['c', -71.0600 + 360 / 4096, 42.3600, null, '#999999'], ['d', 151.2, -33.87, 10, '#111111'],
    ]
    const values = trees.map(([id, lng, lat, dbh, c]) => {
      const [x20, y20] = tile(lng, lat, 20)
      return `('${id}', ${toX(lng)}, ${toY(lat)}, ${x20}, ${y20}, ${dbh ?? 'NULL'}, '${c}')`
    })
    await conn.run(`CREATE TABLE trees_fast (tree_id VARCHAR, x_3857 DOUBLE, y_3857 DOUBLE, xtile_z20 INTEGER, ytile_z20 INTEGER, dbh DOUBLE, c VARCHAR, rn UINTEGER)`)
    await conn.run(`INSERT INTO trees_fast SELECT v.*, row_number() OVER () - 1 FROM (VALUES ${values.join(', ')}) v`)
    // Crowns as the sprites take them: a measured one, a predicted one under an invalid measurement, and none valid.
    await conn.run(`ALTER TABLE trees_fast ADD COLUMN crown_width_m DOUBLE; ALTER TABLE trees_fast ADD COLUMN predicted_crown_width_m FLOAT;
      UPDATE trees_fast SET crown_width_m = 12.3 WHERE tree_id = 'a';
      UPDATE trees_fast SET crown_width_m = 'NaN', predicted_crown_width_m = 7 WHERE tree_id = 'b';
      UPDATE trees_fast SET crown_width_m = 90 WHERE tree_id = 'c';
      ALTER TABLE trees_fast ADD COLUMN notable BOOLEAN; UPDATE trees_fast SET notable = true WHERE tree_id = 'a';`)
    const src = { prelude: 'WITH', from: 'trees_fast tf', where: '', dbh: 'COALESCE(tf.dbh, 3)' }
    const keyOf = (lng: number, lat: number) => { const [x, y] = tile(lng, lat, CHUNK_ZOOM); return chunkKey(x, y) }
    const boston = keyOf(-71.06, 42.36), east = keyOf(-71.06 + 360 / 4096, 42.36), sydney = keyOf(151.2, -33.87)

    const palette = pointPalette(['#111111', '#222222'])
    const rows = (await conn.runAndReadAll(pointChunksSql(src, [boston, east], 'tf.c', palette))).getRowObjectsJS()
    expect(rows).toHaveLength(3)
    for (const r of rows) {
      const [ox, oy] = chunkOrigin(Number(r.chunk))
      const tree = trees[Number(r.rowid)]
      expect(Number(r.x)).toBeCloseTo(toX(tree[1]) - ox, 1)
      expect(Number(r.y)).toBeCloseTo(toY(tree[2]) - oy, 1)
    }
    expect(rows.map((r) => [r.rowid, r.dbh, r.color]).sort()).toEqual([[0, 3, 1], [1, 255, 2], [2, 3, 0]])
    expect(rows.map((r) => [r.rowid, r.crown]).sort()).toEqual([[0, 49], [1, 28], [2, 0]])

    const colors = (await conn.runAndReadAll(pointChunkColorsSql(src, [sydney], 'tf.c', palette))).getRowObjectsJS()
    expect(colors.map((r) => [Number(r.chunk), r.rowid, r.color])).toEqual([[sydney, 3, 1]])
  })
})
