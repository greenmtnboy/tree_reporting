import { afterAll, beforeAll, describe, expect, test } from 'vitest'
import { DuckDBInstance, type DuckDBConnection } from '@duckdb/node-api'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import {
  anyBare, BARE_BRANCH_COLOR, dayOfYear, FINE_SHADE_BUDGET, fineShadeMap, FoliageLookup, foliageCell, foliageDefaultsSql, foliagePhase,
  foliageSpeciesSql, latitudeRowSql, packedShadeSql, seasonColumnsSql, seasonCountsSql, fittedShadeMap, isBare, leafCode, localMonth, localMonths, seasonHashSql, seasonTable,
  speciesCodeSql, speciesShadeSql, TIMING_CODES, treePhase, type FoliagePhase,
} from './foliageSeason'
import { formatBloomMonths } from './dashboardFormat'
import { colorSql, SPECIES_SHADE_TABLE, UNKNOWN_SHADE_COLOR } from '../workers/cityTables'

describe('foliage phase', () => {
  const BOSTON = 42.36, MELBOURNE = -37.81, TAIPEI = 25.03, SINGAPORE = 1.35
  const at = (month: number) => new Date(2026, month - 1, 15)

  test('follows the northern calendar north of the tropics', () => {
    expect(foliagePhase(at(7), BOSTON)).toBe('growing')
    expect(foliagePhase(at(10), BOSTON)).toBe('autumn')
    expect(foliagePhase(at(1), BOSTON)).toBe('bare')
    expect(foliagePhase(at(4), TAIPEI)).toBe('growing')
    expect(foliagePhase(at(12), TAIPEI)).toBe('autumn')
  })

  test('is six months out in the south and has no autumn in the tropics', () => {
    expect(foliagePhase(at(4), MELBOURNE)).toBe('autumn')
    expect(foliagePhase(at(7), MELBOURNE)).toBe('bare')
    expect(foliagePhase(at(12), MELBOURNE)).toBe('growing')
    expect(foliagePhase(at(10), SINGAPORE)).toBe('growing')
    expect(foliagePhase(at(1), SINGAPORE)).toBe('growing')
    expect(anyBare(at(1), 23.4)).toBe(false)
    expect(anyBare(at(7), -23.4)).toBe(false)
  })
})

describe('gradual season', () => {
  const WASHINGTON = 38.9
  const hashes = [...Array(256).keys()]
  const share = (date: Date, latitude: number, phase: FoliagePhase, drop = 0, leaf = 0) =>
    hashes.filter(h => treePhase(date, latitude, h, drop, leaf) === phase).length / hashes.length

  test('turns tree by tree through the autumn', () => {
    expect(share(new Date(2026, 7, 1), WASHINGTON, 'growing')).toBe(1)
    const november = share(new Date(2026, 10, 1), WASHINGTON, 'bare')
    const december = share(new Date(2026, 11, 1), WASHINGTON, 'bare')
    expect(november).toBeGreaterThan(0)
    expect(november).toBeLessThan(0.3)
    expect(share(new Date(2026, 10, 1), WASHINGTON, 'autumn')).toBeGreaterThan(0.5)
    expect(december).toBeGreaterThan(0.6)
    expect(december).toBeLessThan(1)
    expect(share(new Date(2027, 0, 15), WASHINGTON, 'bare')).toBe(1)
  })

  test('leafs out tree by tree in spring', () => {
    const april = share(new Date(2027, 3, 10), WASHINGTON, 'bare')
    expect(april).toBeGreaterThan(0.2)
    expect(april).toBeLessThan(0.8)
    expect(share(new Date(2027, 4, 15), WASHINGTON, 'growing')).toBe(1)
  })

  test('a late species holds its leaves after an early one has dropped', () => {
    const december = new Date(2026, 11, 1)
    const { early, late, marcescent } = TIMING_CODES
    expect(share(december, WASHINGTON, 'bare', early)).toBe(1)
    expect(share(december, WASHINGTON, 'bare', late)).toBeLessThan(0.5)
    expect(share(december, WASHINGTON, 'bare', marcescent)).toBe(0)
    expect(share(new Date(2027, 3, 10), WASHINGTON, 'bare', 0, late)).toBe(1)
    expect(share(new Date(2027, 3, 10), WASHINGTON, 'bare', 0, early)).toBe(0)
  })

  test('comes later toward the equator and earlier poleward', () => {
    const november = new Date(2026, 10, 15)
    expect(share(november, 29.76, 'bare')).toBeLessThan(share(november, WASHINGTON, 'bare'))
    expect(share(november, WASHINGTON, 'bare')).toBeLessThan(share(november, 60.2, 'bare'))
    expect(share(new Date(2027, 4, 15), -37.81, 'bare')).toBe(share(new Date(2026, 10, 15), 37.81, 'bare'))
  })

  test('a leaf code is bare exactly when the tree is', () => {
    for (const latitude of [-37.8, 23.6, 29.76, WASHINGTON, 60.2]) {
      for (let month = 0; month < 12; month++) {
        const date = new Date(2027, month, 1), table = seasonTable(date)
        for (const h of hashes) {
          for (const timing of [0, 1, 2, 3]) {
            expect(isBare(leafCode(latitude, h, timing, timing & 2), table)).toBe(treePhase(date, latitude, h, timing, timing & 2) === 'bare')
          }
        }
      }
    }
  })

  test('the day of the year ignores leap days and the clock', () => {
    expect(dayOfYear(new Date(2026, 0, 1, 23, 59))).toBe(0)
    expect(dayOfYear(new Date(2026, 11, 31))).toBe(364)
    expect(dayOfYear(new Date(2028, 11, 31))).toBe(0)
  })
})

describe('bloom months', () => {
  test('are the northern calendar, six months out in the south', () => {
    expect(localMonths([3, 4], 42.36)).toEqual([3, 4])
    expect(localMonths([3, 4], -37.81)).toEqual([9, 10])
    expect(localMonths([12, 1], -33.87)).toEqual([6, 7])
    expect(localMonth(5, null)).toBe(5)
    expect(formatBloomMonths([3, 4], -37.81)).toBe('Sep–Oct')
    expect(formatBloomMonths([7, 8], -37.81)).toBe('Jan–Feb')
  })
})

describe('leaf-off lookup', () => {
  let conn: DuckDBConnection
  let dir: string
  const BOSTON = [42.36, -71.06], NAPLES = [26.15, -81.79]
  beforeAll(async () => {
    dir = mkdtempSync(join(tmpdir(), 'foliage-')).split('\\').join('/')
    conn = await (await DuckDBInstance.create(':memory:')).connect()
    // Trees carry their species as the world's ENUM does (workers/cityTables.ts), which holds
    // species the enrichment never saw.
    await conn.run(`CREATE TABLE species_enrichment (species VARCHAR, genus VARCHAR, is_evergreen BOOLEAN, leaf_drop_timing VARCHAR, leaf_out_timing VARCHAR);
      INSERT INTO species_enrichment VALUES
        ('Quercus', 'Quercus', NULL, NULL, NULL),
        ('Quercus virginiana', 'Quercus', true, NULL, NULL),
        ('Quercus rubra', 'Quercus', false, 'late', 'late'),
        ('Acer', 'Acer', false, NULL, NULL),
        ('Ginkgo biloba', 'Ginkgo', NULL, NULL, NULL);
      CREATE TABLE published (cell BIGINT, genus VARCHAR, deciduous_share DOUBLE);
      INSERT INTO published VALUES
        (47628, 'Quercus', 1.0),
        ((26 + 90) * 360 + -82 + 180, 'Quercus', 0.0),
        (47628, 'Ginkgo', NULL);
      COPY published TO '${dir}/foliage_defaults.parquet' (FORMAT PARQUET);
      CREATE TYPE species_t AS ENUM ('Acer', 'Ginkgo biloba', 'Newtaxon alba', 'Quercus', 'Quercus rubra', 'Quercus virginiana');
      CREATE TABLE trees (tree_id VARCHAR, species species_t, latitude DOUBLE, longitude DOUBLE);
      INSERT INTO trees VALUES
        ('boston-oak', 'Quercus', ${BOSTON}),
        ('naples-oak', 'Quercus', ${NAPLES}),
        ('boston-live-oak', 'Quercus virginiana', ${BOSTON}),
        ('naples-red-oak', 'Quercus rubra', ${NAPLES}),
        ('boston-maple', 'Acer', ${BOSTON}),
        ('boston-ginkgo', 'Ginkgo biloba', ${BOSTON}),
        ('mystery', 'Newtaxon alba', ${BOSTON}),
        ('no-species', NULL, ${BOSTON});`)
  })
  afterAll(() => {
    conn.closeSync()
    rmSync(dir, { recursive: true, force: true })
  })

  const speciesRow = (r: Record<string, unknown>) => ({
    code: Number(r.code), deciduous: r.deciduous as boolean | null, open_genus: r.open_genus as string | null,
    drop_timing: Number(r.drop_timing), leaf_timing: Number(r.leaf_timing),
  })
  const H = 0x5a

  /** The lookup as the worker builds it, from the same SQL. */
  const lookup = async () => {
    const species = (await conn.runAndReadAll(foliageSpeciesSql('species_t'))).getRowObjects()
    const defaults = (await conn.runAndReadAll(foliageDefaultsSql(`${dir}/foliage_defaults.parquet`))).getRowObjects()
    return new FoliageLookup(
      species.map(speciesRow),
      defaults.map(r => ({ cell: Number(r.cell), genus: String(r.genus), deciduous: !!r.deciduous })),
    )
  }

  test('keys a tree on the cell the published table is', () => {
    // data/raw/tests/test_foliage_defaults.py pins the same cell from the model's side.
    expect(foliageCell(BOSTON[0], BOSTON[1])).toBe(47628)
  })

  test("a generic oak is bare in Boston's winter and never in Naples", async () => {
    const foliage = await lookup()
    const rows = (await conn.runAndReadAll(`SELECT tree_id, ${speciesCodeSql('t')} AS code, latitude, longitude FROM trees t`)).getRowObjects()
    const codes = Object.fromEntries(rows.map(r => [String(r.tree_id), foliage.leafCode(Number(r.code), Number(r.latitude), Number(r.longitude), H)]))
    expect(codes).toEqual({
      'boston-oak': leafCode(BOSTON[0], H),
      'naples-oak': 0,
      // A binomial keeps its own habit wherever it stands, and turns at its own timing.
      'boston-live-oak': 0,
      'naples-red-oak': leafCode(NAPLES[0], H, TIMING_CODES.late, TIMING_CODES.late),
      // No published share for the genus here: the enrichment's answer for the genus row stands.
      'boston-maple': leafCode(BOSTON[0], H),
      // A null share (too few identified trees) and an unknown habit: in leaf.
      'boston-ginkgo': 0,
      mystery: 0,
      'no-species': 0,
    })
    expect(leafCode(BOSTON[0], H)).not.toBe(0)
    expect(leafCode(NAPLES[0], H)).not.toBe(0)
  })

  test('without the published shares a generic tree keeps the enrichment answer', async () => {
    const species = (await conn.runAndReadAll(foliageSpeciesSql('species_t'))).getRowObjects()
    const foliage = new FoliageLookup(species.map(speciesRow), [])
    // An ENUM's codes are its values' places in the order the type lists them.
    const code = (name: string) => ['Acer', 'Ginkgo biloba', 'Newtaxon alba', 'Quercus', 'Quercus rubra', 'Quercus virginiana'].indexOf(name)
    expect(foliage.leafCode(code('Quercus'), BOSTON[0], BOSTON[1], H)).toBe(0)
    expect(foliage.leafCode(code('Acer'), BOSTON[0], BOSTON[1], H)).toBe(leafCode(BOSTON[0], H))
    expect(FoliageLookup.none().leafCode(0, BOSTON[0], BOSTON[1], H)).toBe(0)
  })
})

describe('leaf-shade colour scheme', () => {
  let conn: DuckDBConnection
  beforeAll(async () => {
    conn = await (await DuckDBInstance.create(':memory:')).connect()
    await conn.run(`CREATE TABLE trees_in (tree_id VARCHAR, species VARCHAR, latitude DOUBLE);
      INSERT INTO trees_in SELECT 'maple-' || i, 'Acer rubrum', 38.9 FROM range(40) t(i);
      INSERT INTO trees_in VALUES
        ('pine', 'Pinus strobus', 38.9),
        ('ginkgo', 'Ginkgo biloba', 38.9),
        ('mystery', 'Newtaxon alba', 38.9),
        ('bare-oak', 'Quercus nulla', 38.9),
        ('unknown-leaf', 'Unknown', 38.9);
      CREATE TABLE species_enrichment (species VARCHAR, is_evergreen BOOLEAN, foliage_colors VARCHAR[], fall_foliage_colors VARCHAR[], trunk_color VARCHAR, leaf_drop_timing VARCHAR, leaf_out_timing VARCHAR);
      INSERT INTO species_enrichment VALUES
        ('Acer rubrum', false, ['#3e7a3a'], ['#c62828', '#e65100'], '#7d7367', NULL, NULL),
        ('Pinus strobus', true, ['#3b6b4a'], NULL, '#6b5a4b', NULL, NULL),
        -- evergreen-ness never answered: autumn colour still applies, winter never bares it
        ('Ginkgo biloba', NULL, ['#5d9b3c'], ['#f4d03f'], NULL, 'late', NULL),
        -- deciduous with no shades at all: bare branches in winter, nothing otherwise
        ('Quercus nulla', false, NULL, NULL, NULL, 'late', 'late'),
        ('Unknown', NULL, NULL, NULL, NULL, NULL, NULL);`)
    await conn.run(`CREATE OR REPLACE TABLE ${SPECIES_SHADE_TABLE} AS ${packedShadeSql(speciesShadeSql())}`)
    await conn.run(`CREATE TABLE many AS SELECT *, ${seasonColumnsSql('tree_id', 'latitude')} FROM (
      SELECT 'm' || i AS tree_id, s AS species, 38.9 AS latitude FROM range(400) t(i), (VALUES ('Acer rubrum'), ('Quercus nulla')) v(s))`)
    await conn.run(`CREATE TABLE trees AS SELECT *, ${seasonColumnsSql('tree_id', 'latitude')} FROM trees_in`)
  })
  afterAll(() => conn.closeSync())

  /** Every tree in one phase: a season table with the same counts on every row. */
  const colors = async (phase: FoliagePhase) => {
    const [coloured, dropped] = { growing: [0, 0], autumn: [16, 0], bare: [16, 16] }[phase]
    const color = colorSql('t', false, true, { season: { coloured: `${coloured}`, dropped: `${dropped}`, leafed: '0' } })
    const rows = (await conn.runAndReadAll(`SELECT t.tree_id, ${color.expr} AS c FROM trees t ${color.join}`)).getRowObjects()
    expect(rows).toHaveLength(45)
    return Object.fromEntries(rows.map(row => [String(row.tree_id), row.c as string]))
  }

  test('growing season paints the leaf and greys a species without one', async () => {
    const c = await colors('growing')
    expect(c['maple-0']).toBe('#3e7a3a')
    expect(c.pine).toBe('#3b6b4a')
    expect(c.ginkgo).toBe('#5d9b3c')
    // No enrichment row, or a row with no shade: grey, not a special case.
    expect(c.mystery).toBe(UNKNOWN_SHADE_COLOR)
    expect(c['bare-oak']).toBe(UNKNOWN_SHADE_COLOR)
    expect(c['unknown-leaf']).toBe(UNKNOWN_SHADE_COLOR)
  })

  test('autumn spreads a two-shade species across its trees and keeps evergreens green', async () => {
    const c = await colors('autumn')
    const mapleShades = new Set(Object.entries(c).filter(([id]) => id.startsWith('maple-')).map(([, color]) => color))
    expect(mapleShades).toEqual(new Set(['#c62828', '#e65100']))
    expect(c.pine).toBe('#3b6b4a')
    expect(c.ginkgo).toBe('#f4d03f')
    expect(c['bare-oak']).toBe(UNKNOWN_SHADE_COLOR)
  })

  test('winter shows a deciduous tree by its bark and never bares an unknown', async () => {
    const c = await colors('bare')
    expect(c['maple-0']).toBe('#7d7367')
    expect(c.pine).toBe('#3b6b4a')
    expect(c.ginkgo).toBe('#5d9b3c')
    expect(c['bare-oak']).toBe(BARE_BRANCH_COLOR)
    expect(c['unknown-leaf']).toBe(UNKNOWN_SHADE_COLOR)
  })

  test("on a day's season table each tree's shade is its own phase, as the desktop works it out", async () => {
    const date = new Date(2026, 10, 1)
    const color = colorSql('t', false, true, { season: { date, near: 38.9 } })
    const rows = (await conn.runAndReadAll(`SELECT t.species, ${color.expr} AS c, ${seasonHashSql('t')} AS h FROM many t ${color.join}`)).getRowObjects()
    const seen = new Set<FoliagePhase>()
    for (const r of rows) {
      const late = r.species === 'Quercus nulla' ? TIMING_CODES.late : 0
      const phase = treePhase(date, 38.9, Number(r.h), late, late)
      seen.add(phase)
      const expected = r.species === 'Acer rubrum'
        ? { growing: ['#3e7a3a'], autumn: ['#c62828', '#e65100'], bare: ['#7d7367'] }[phase]
        : { growing: [UNKNOWN_SHADE_COLOR], autumn: [UNKNOWN_SHADE_COLOR], bare: [BARE_BRANCH_COLOR] }[phase]
      expect(expected).toContain(r.c)
    }
    expect(seen).toEqual(new Set(['growing', 'autumn', 'bare']))
  })

  test('an overview cell draws each species in one colour, at its timing, whatever the mix of its trees', async () => {
    const date = new Date(2026, 10, 1)
    const color = colorSql('t', false, true, { aggregated: true, season: { date } })
    const rows = (await conn.runAndReadAll(`SELECT t.species, list(DISTINCT ${color.expr}) AS c FROM many t ${color.join} GROUP BY 1 ORDER BY 1`)).getRowObjects()
    const late = TIMING_CODES.late
    expect(rows.map(r => [r.species, (r.c as { items: unknown[] }).items ?? r.c])).toEqual([
      ['Acer rubrum', [{ growing: '#3e7a3a', autumn: '#c62828', bare: '#7d7367' }[treePhase(date, 38.9, 0x88)]]],
      ['Quercus nulla', [{ growing: UNKNOWN_SHADE_COLOR, autumn: UNKNOWN_SHADE_COLOR, bare: BARE_BRANCH_COLOR }[treePhase(date, 38.9, 0x88, late, late)]]],
    ])
  })

  test('the SQL works out the same season as the table, every latitude row on every day', async () => {
    for (let day = 0; day < 365; day++) {
      const c = seasonCountsSql(seasonTable(new Date(2026, 0, 1 + day)), latitudeRowSql('lat'), day % 2 ? (day % 181) - 90 : null)
      const rows = (await conn.runAndReadAll(`SELECT lat, ${c.coloured} AS c, ${c.dropped} AS d, ${c.leafed} AS l
        FROM (SELECT CAST(range AS DOUBLE) - 90.5 AS lat FROM range(182))`)).getRowObjects()
      const table = seasonTable(new Date(2026, 0, 1 + day))
      for (const r of rows) {
        const at = Math.min(180, Math.max(0, Math.floor(Number(r.lat)) + 90)) * 3
        expect([Number(r.c), Number(r.d), Number(r.l)], `latitude ${r.lat}, day ${day}`).toEqual([table[at], table[at + 1], table[at + 2]])
      }
    }
  }, 60_000)

  test('a tree keeps the same shade from one query to the next', async () => {
    const first = await colors('autumn')
    const second = await colors('autumn')
    expect(second).toEqual(first)
  })
})

describe('fitted shade map', () => {
  // A spread of leaf, autumn and bark shades as the enrichment table records them.
  const recorded = [
    '#4b732f', '#a8d572', '#2b330c', '#8e924c', '#3e7a3a', '#5d9b3c', '#7d9cae', '#6f8f7a',
    '#c62828', '#e65100', '#f4d03f', '#b5651d', '#9b2d30', '#7d7367', '#6f665d', '#c8b8a2',
    // Pinus parviflora, Pinus sylvestris, Abies sibirica, Araucaria heterophylla.
    '#778e68', '#303016', '#70714c', '#50502d',
  ]
  const greenLed = (hex: string) => {
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16))
    return g >= r && g >= b
  }

  test('paints every shade from no more than the colours asked for', () => {
    for (const count of [1, 4, 8]) {
      const map = fittedShadeMap(recorded, count)
      expect(map.size).toBe(recorded.length)
      expect(new Set(map.values()).size).toBeLessThanOrEqual(count)
    }
  })

  test('keeps every shade while there are colours enough', () => {
    const map = fittedShadeMap(recorded, recorded.length)
    for (const hex of recorded) expect(map.get(hex)).toBe(hex)
  })

  test('the same shades always give the same colours', () => {
    expect([...fittedShadeMap(recorded, 6)]).toEqual([...fittedShadeMap([...recorded].reverse(), 6)].sort((x, y) => recorded.indexOf(x[0]) - recorded.indexOf(y[0])))
  })

  test('the pipeline packs the same palettes (data/raw/enrichment/_shade_palette.py)', () => {
    const fixture = JSON.parse(readFileSync(join(__dirname, '../../../data/raw/tests/fixtures/shade_palette.json'), 'utf8'))
    expect(Object.fromEntries(fittedShadeMap(fixture.input, fixture.overview_count))).toEqual(fixture.overview)
    expect(Object.fromEntries(fineShadeMap(fixture.input, fixture.fine_budget))).toEqual(fixture.fine)
  })

  test('keeps a green leaf on a green colour', () => {
    const map = fittedShadeMap(recorded, 6)
    for (const hex of recorded.filter(greenLed)) expect(greenLed(map.get(hex)!), `${hex} -> ${map.get(hex)}`).toBe(true)
  })

  test('keeps the autumn apart from the leaves', () => {
    const map = fittedShadeMap(recorded, 8)
    for (const hex of ['#c62828', '#e65100', '#f4d03f']) expect(greenLed(map.get(hex)!), hex).toBe(false)
  })

  test('leaves out what is not a colour', () => {
    expect(fittedShadeMap(['red', "#abc'); DROP TABLE x; --", '#778e68'], 4)).toEqual(new Map([['#778e68', '#778e68']]))
    expect(fittedShadeMap([], 4).size).toBe(0)
  })
})

describe('fine shade map', () => {
  const channel = (hex: string, i: number) => parseInt(hex.slice(1 + 2 * i, 3 + 2 * i), 16)
  // Every shade a 4-step grid can make: far more than the budget.
  const many: string[] = []
  for (let r = 0; r < 256; r += 8) for (let g = 0; g < 256; g += 4) for (let b = 0; b < 256; b += 32) {
    many.push('#' + [r, g, b].map((v) => v.toString(16).padStart(2, '0')).join(''))
  }

  test('paints no more distinct colours than the budget', () => {
    const map = fineShadeMap(many)
    expect(map.size).toBe(many.length)
    expect(new Set(map.values()).size).toBeLessThanOrEqual(FINE_SHADE_BUDGET)
    expect(new Set(fineShadeMap(many, 12).values()).size).toBeLessThanOrEqual(12)
  })

  test('keeps a shade exact while the budget allows', () => {
    const map = fineShadeMap(['#778e68', '#303016', '#c0392b'])
    expect([...map.entries()]).toEqual([['#778e68', '#778e68'], ['#303016', '#303016'], ['#c0392b', '#c0392b']])
  })

  test('paints a shade near itself', () => {
    let worst = 0
    for (const [hex, paint] of fineShadeMap(many)) {
      for (let i = 0; i < 3; i++) worst = Math.max(worst, Math.abs(channel(hex, i) - channel(paint, i)))
    }
    expect(worst).toBeLessThan(40)
  })

  test('leaves out what is not a colour', () => {
    expect(fineShadeMap(['red', "#abc'); DROP TABLE x; --", '#778e68']).size).toBe(1)
  })
})
