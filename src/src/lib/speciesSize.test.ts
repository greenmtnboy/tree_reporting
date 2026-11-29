import { describe, expect, test } from 'vitest'
import { DuckDBInstance } from '@duckdb/node-api'
import { SpeciesSizeLookup, speciesSizeSql } from './speciesSize'
import { CROWN_BYTE_PER_M } from './treeDots'

describe('species typical size, for trees with none of their own', () => {
  const lookup = SpeciesSizeLookup.fromRows([
    { code: 0, spread_m: 3, height_m: 2.5 },
    { code: 2, spread_m: null, height_m: 12 },
    { code: 3, spread_m: 500, height_m: -1 },
  ])

  test('a known species answers, an unknown one or an impossible size is NaN', () => {
    expect(lookup.width(0)).toBe(3)
    expect(lookup.height(2)).toBe(12)
    expect(lookup.width(1)).toBeNaN()
    expect(lookup.width(2)).toBeNaN()
    expect(lookup.width(3)).toBeNaN()
    expect(lookup.height(3)).toBeNaN()
    expect(lookup.width(-1)).toBeNaN()
    expect(SpeciesSizeLookup.none().width(0)).toBeNaN()
  })

  test('only a missing width or height is filled; a tree’s own size stays', () => {
    const width = new Float64Array([NaN, 7, NaN]), height = new Float64Array([NaN, NaN, 9])
    lookup.fillCrowns(width, height, (i) => [0, 2, 1][i])
    expect(Array.from(width)).toEqual([3, 7, NaN])
    expect(Array.from(height)).toEqual([2.5, 12, 9])
  })

  test('an unknown crown byte takes the species width, a known one stays', () => {
    const crown = new Uint8Array([0, 20, 0]), species = new Int32Array([0, 0, 1])
    lookup.fillCrownBytes(crown, species)
    expect(Array.from(crown)).toEqual([3 * CROWN_BYTE_PER_M, 20, 0])
  })

  test('the SQL reads the mature range midpoints in metres, by species code', async () => {
    const instance = await DuckDBInstance.create(':memory:')
    const conn = await instance.connect()
    await conn.run(`CREATE TYPE sp AS ENUM ('Nerium oleander', 'Quercus robur', 'Unknown')`)
    await conn.run(`CREATE TABLE species_enrichment AS SELECT * FROM (VALUES
      ('Nerium oleander', 6.0, 20.0, 10.0, 10.0),
      ('Quercus robur', NULL, 80.0, NULL, NULL)
    ) t(species, mature_height_min_ft, mature_height_max_ft, canopy_spread_min_ft, canopy_spread_max_ft)`)
    const rows = (await conn.runAndReadAll(`${speciesSizeSql('sp')} ORDER BY code`)).getRowObjects()
    expect(rows.map((r) => Number(r.code))).toEqual([0, 1])
    expect(Number(rows[0].height_m)).toBeCloseTo(13 * 0.3048)
    expect(Number(rows[0].spread_m)).toBeCloseTo(10 * 0.3048)
    expect(Number(rows[1].height_m)).toBeCloseTo(80 * 0.3048)
    expect(rows[1].spread_m).toBeNull()
  })
})
