import { describe, expect, test } from 'vitest'
import {
  CELL_ZOOM, cellAt, cellFromKey, cellKey, cellsBounds, cellsForTile, chunksToEvict, windowFloorAt, windowFootprintRows,
  type Chunk, type WindowPolicy,
} from './cityWindow'

describe('cells', () => {
  test('a key round-trips to its cell', () => {
    for (const [x, y] of [[0, 0], [4956, 6060], [16383, 16383]]) {
      expect(cellFromKey(cellKey(x, y))).toEqual({ x, y })
    }
  })

  test('a street tile sits in one cell; an overview tile spans its quarter-tree', () => {
    expect(cellsForTile(16, 19826, 24242)).toEqual([cellKey(19826 >> 2, 24242 >> 2)])
    expect(cellsForTile(CELL_ZOOM, 10, 20)).toEqual([cellKey(10, 20)])
    expect(cellsForTile(13, 5, 7).sort((a, b) => a - b)).toEqual(
      [cellKey(10, 14), cellKey(10, 15), cellKey(11, 14), cellKey(11, 15)].sort((a, b) => a - b))
  })

  test("a cell's box contains the points that fall in it", () => {
    const point = { lng: -71.0948, lat: 42.2341 }
    const cell = cellAt(point.lng, point.lat)
    const box = cellsBounds([cellKey(cell.x, cell.y)])
    expect(point.lng).toBeGreaterThanOrEqual(box.west)
    expect(point.lng).toBeLessThan(box.east)
    expect(point.lat).toBeGreaterThan(box.south)
    expect(point.lat).toBeLessThanOrEqual(box.north)
    // About 1.8 km across at Boston's latitude.
    expect((box.east - box.west) * 111.32 * Math.cos((point.lat * Math.PI) / 180)).toBeCloseTo(1.8, 1)
  })
})

describe('eviction', () => {
  const at = (x: number, rows: number): Chunk => ({ table: `t${x}`, cells: [cellKey(x, 100)], rows })
  const camera = { x: 0, y: 100 }

  test('holds everything under the budget', () => {
    expect(chunksToEvict([at(1, 10), at(9, 10)], camera, 100, 2)).toEqual([])
  })

  test('drops the farthest first, only as many as the budget needs', () => {
    expect(chunksToEvict([at(1, 50), at(5, 50), at(9, 50)], camera, 100, 2)).toEqual(['t9'])
    expect(chunksToEvict([at(1, 50), at(5, 50), at(9, 50)], camera, 40, 2)).toEqual(['t9', 't5'])
  })

  test('never drops what is near the camera, even over budget', () => {
    expect(chunksToEvict([at(0, 500), at(2, 500)], camera, 100, 2)).toEqual([])
  })

  test('drops nothing before the camera is known', () => {
    expect(chunksToEvict([at(9, 500)], null, 100, 2)).toEqual([])
  })
})

describe('the floor follows the ground', () => {
  // The middle of a z14 cell, as a longitude and latitude.
  const cellCentre = (x: number, y: number) => {
    const n = 2 ** CELL_ZOOM
    return {
      lng: ((x + 0.5) / n) * 360 - 180,
      lat: (Math.atan(Math.sinh(Math.PI * (1 - (2 * (y + 0.5)) / n))) * 180) / Math.PI,
    }
  }
  // A cell one in from the north-west corner of its z12 block (4x4 cells).
  const camera = cellCentre(1239 * 4 + 1, 1515 * 4 + 1)
  const PHONE = { width: 375, height: 812 }
  const policy: WindowPolicy = { floorZoom: 13, budgetRows: 450_000, radiusCells: 3, adaptive: { minZoom: 11, ...PHONE } }
  const everywhere = (rows: number) => () => rows

  test('a view counts every block under the tiles that cover its screen and margin', () => {
    // z12 tiles are blocks: the screen and its margin reach one block west and north and one south.
    expect(windowFootprintRows(everywhere(1), camera.lng, camera.lat, 12, PHONE.width, PHONE.height)).toBe(6)
    // A z13 tile is a quarter block, counted whole.
    expect(windowFootprintRows(everywhere(1), camera.lng, camera.lat, 13, PHONE.width, PHONE.height)).toBeLessThanOrEqual(6)
    // Further out covers more ground.
    expect(windowFootprintRows(everywhere(1), camera.lng, camera.lat, 11, PHONE.width, PHONE.height)).toBeGreaterThan(6)
  })

  test('sparse ground goes out to the adaptive floor, dense ground keeps the tier floor', () => {
    expect(windowFloorAt(policy, everywhere(5_000), camera.lng, camera.lat)).toBe(11)
    expect(windowFloorAt(policy, everywhere(50_000), camera.lng, camera.lat)).toBe(12)
    expect(windowFloorAt(policy, everywhere(200_000), camera.lng, camera.lat)).toBe(13)
    expect(windowFloorAt(policy, everywhere(0), camera.lng, camera.lat)).toBe(11)
  })

  test('a policy without an adaptive floor, or holding blocks, keeps its own', () => {
    expect(windowFloorAt({ ...policy, adaptive: undefined }, everywhere(0), camera.lng, camera.lat)).toBe(13)
    expect(windowFloorAt({ ...policy, cellZoom: 12 }, everywhere(0), camera.lng, camera.lat)).toBe(13)
  })

  test('one dense block in view decides it', () => {
    const home = cellAt(camera.lng, camera.lat, 12)
    const dense = (bx: number, by: number) => (bx === home.x && by === home.y + 1 ? 400_000 : 10_000)
    // z12 touches the dense block and five sparse ones: 450k fits; z11 adds more sparse ground.
    expect(windowFloorAt(policy, dense, camera.lng, camera.lat)).toBe(12)
  })
})
