/**
 * The shade a species' tree is painted for the time of year.
 *
 * The enrichment table carries three CSS hex columns per species
 * (data/raw/tree_enrichment.preql): `foliage_colors`, the growing-season leaf;
 * `fall_foliage_colors`, the autumn leaf, empty for an evergreen; and
 * `trunk_color`, the bark. The map's default "Leaf shade" colour scheme
 * reads them as a per-species table the worker joins on every colour read
 * (`colorSql` in workers/cityTables.ts), not as a per-tree override: a few
 * thousand rows rather than one per tree in the city. A species with no
 * shade is grey (`UNKNOWN_SHADE_COLOR`).
 *
 * Each tree's phase is its own: the per-species table carries all three
 * shade lists, and the colour SQL picks one per tree from the day's season
 * table (`seasonTable`) and the tree's ranks. A list with more than one shade
 * is spread across the species' trees by tree id, so a red maple's trees
 * come up red and orange rather than all one hex.
 *
 * ## The season, gradual
 *
 * Each latitude has three windows (`SEASON_WINDOWS`, shifted by distance
 * from the equator; the south six months out): autumn colour, leaf drop and
 * leaf-out. A tree takes its turn in each at its rank, from its species'
 * timing and its id hash (`dropRank`, `leafOutRank`), so on 1 December in
 * Washington most trees are bare and the willow oaks and pears still hold
 * on. The day's table, a few hundred bytes, is what changes with the date:
 * the worker joins it as SQL for colour, and the desktop's dots and the
 * crowns read each tree's two-byte `leafCode` against it (`isBare`).
 *
 * ## Which trees drop their leaves
 *
 * A binomial with a known `is_evergreen` answers for itself. A tree recorded
 * only to its genus ('Quercus'), or of a species whose habit the enrichment
 * left unknown, takes the share of its genus's identified trees that are
 * deciduous where it stands: published per 1-degree cell, with region and
 * world fallbacks, by data/raw/foliage_defaults.preql. So a generic oak in
 * Boston (every identified oak there deciduous) is bare in winter and one in
 * Naples, Florida (every one a live oak) is not. Where there is no published
 * share the enrichment's own answer stands, and an unknown one stays in leaf.
 */

export type FoliagePhase = 'growing' | 'autumn' | 'bare'

/**
 * How a deciduous tree's turn is placed in its local window: each window is
 * cut in RANKS steps and a tree goes at its rank. The rank comes from the
 * species' timing (`leaf_drop_timing`, `leaf_out_timing`) and four bits of
 * the tree's id hash (`seasonHashSql`), so a street turns over weeks rather
 * than on one night, and a willow oak still drops after a ginkgo.
 */
export const RANKS = 16

/**
 * The windows at 40° north as days of the year (0 is 1 January): autumn
 * colour, leaf drop and leaf-out. Every tree has coloured by the end of the
 * first, dropped by the end of the second and leafed out by the end of the
 * third. Washington, DC is a degree south of the reference.
 */
export const SEASON_WINDOWS = { colour: [272, 305], drop: [288, 345], leafOut: [85, 125] } as const
/** Inside it there is no calendar autumn: deciduous trees there drop leaves on rain. */
export const TROPICS = 24

/**
 * Days later autumn comes, and earlier spring, at `distance` degrees from the
 * equator than at 40: about three a degree toward the tropics (Houston drops
 * in December, leafs out in March), a degree and a half poleward (Helsinki
 * in October, May).
 */
function autumnShift(distance: number): number {
  return distance <= 40 ? (40 - distance) * 3 : -(Math.min(distance, 65) - 40) * 1.5
}
function springShift(distance: number): number {
  return distance <= 40 ? -(40 - distance) * 3.5 : (Math.min(distance, 65) - 40) * 1.5
}

const mod = (n: number, m: number) => ((n % m) + m) % m

/**
 * How far into each window a day is, at `distance` degrees from the equator,
 * as counts of RANKS: a tree whose drop rank is under `drop` is bare (unless
 * its leaf-out rank is under `leafOut`), one whose drop rank is under
 * `colour` is in autumn colour. The year is read from leaf-out start, so a
 * drop window crossing New Year (Houston, Taipei) needs no special case.
 */
export function seasonCounts(distance: number, day: number): { colour: number; drop: number; leafOut: number } {
  if (distance < TROPICS) return { colour: 0, drop: 0, leafOut: 0 }
  const fall = autumnShift(distance), spring = springShift(distance)
  const { colour, drop, leafOut } = SEASON_WINDOWS
  const start = leafOut[0] + spring
  const u = mod(day - start, 365)
  const colourAt = mod(colour[0] + fall - start, 365), dropAt = mod(drop[0] + fall - start, 365)
  const passed = (t: number, length: number) => Math.max(0, Math.min(RANKS, Math.floor(RANKS * t / length)))
  const coloured = passed(u - colourAt, colour[1] - colour[0])
  if (u < dropAt) return { colour: coloured, drop: RANKS, leafOut: passed(u, leafOut[1] - leafOut[0]) }
  return { colour: coloured, drop: passed(u - dropAt, drop[1] - drop[0]), leafOut: 0 }
}

/** Rows of the season table: whole degrees of latitude, -90 to 90. */
const LATITUDE_ROWS = 181

/** The table row of a latitude: its whole degree, clamped; NaN reads the equator. */
function latitudeRow(latitude: number): number {
  if (!Number.isFinite(latitude)) return 90
  return Math.min(LATITUDE_ROWS - 1, Math.max(0, Math.floor(latitude) + 90))
}

/** A row's distance from the equator: that of its edge nearest it, so [-24, -23) is in the tropics as [23, 24) is. */
function rowDistance(row: number): number {
  const degree = row - 90
  return degree >= 0 ? degree : -(degree + 1)
}

/** The day of the year, 0 to 364: a leap year's 31 December reads as 1 January. */
export function dayOfYear(date: Date): number {
  return mod(Math.round((Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) - Date.UTC(date.getFullYear(), 0, 1)) / 86_400_000), 365)
}

/**
 * The season on one day, by latitude row: `colour`, `drop` and `leafOut`
 * counts (seasonCounts) at `row * 3`. The south reads the northern day six
 * months on. Every renderer asks this one table, the colour SQL through
 * `seasonCountsSql`, so a tree is bare on a phone's tile exactly when
 * the desktop draws it bare.
 */
export type SeasonTable = Uint8Array

const seasonTables = new Map<number, SeasonTable>()

export function seasonTable(date: Date): SeasonTable {
  const day = dayOfYear(date)
  let table = seasonTables.get(day)
  if (table) return table
  table = new Uint8Array(LATITUDE_ROWS * 3)
  for (let row = 0; row < LATITUDE_ROWS; row++) {
    const c = seasonCounts(rowDistance(row), row < 90 ? mod(day + 182, 365) : day)
    table[row * 3] = c.colour
    table[row * 3 + 1] = c.drop
    table[row * 3 + 2] = c.leafOut
  }
  seasonTables.set(day, table)
  return table
}

/** Leaf timing codes, as the species columns' values map to them; 0 is mid or unknown. */
export const TIMING_CODES: Record<string, number> = { early: 1, late: 2, marcescent: 3 }

/** A tree's drop rank from four hash bits and its species' drop timing: early in the first half, late in the second, marcescent in the last quarter. */
export function dropRank(bits: number, timing: number): number {
  return timing === 1 ? bits >> 1 : timing === 2 ? 8 + (bits >> 1) : timing === 3 ? 12 + (bits >> 2) : bits
}

/** A tree's leaf-out rank, likewise. */
export function leafOutRank(bits: number, timing: number): number {
  return timing === 1 ? bits >> 1 : timing === 2 ? 8 + (bits >> 1) : bits
}

/** The phase of a tree of these ranks on row `row` of `table`. */
function rankPhase(table: SeasonTable, row: number, drop: number, leafOut: number): FoliagePhase {
  const at = row * 3
  if (drop < table[at + 1] && leafOut >= table[at + 2]) return 'bare'
  return drop < table[at] ? 'autumn' : 'growing'
}

/**
 * A deciduous tree's season as the renderers hold it, one Uint16 a tree: 0
 * for one that is never bare, else its latitude row + 1 in the high byte and
 * its drop and leaf-out ranks in the low two nibbles. `isBare` reads it
 * against a day's table, so a date change re-reads two bytes a tree.
 */
export function leafCode(latitude: number, hash: number, dropTiming = 0, leafTiming = 0): number {
  const row = latitudeRow(latitude)
  if (rowDistance(row) < TROPICS) return 0
  return ((row + 1) << 8) | (dropRank(hash & 15, dropTiming) << 4) | leafOutRank(hash >> 4, leafTiming)
}

export function isBare(code: number, table: SeasonTable): boolean {
  if (!code) return false
  const at = ((code >> 8) - 1) * 3
  return ((code >> 4) & 15) < table[at + 1] && (code & 15) >= table[at + 2]
}

/** The share of a latitude's mid-timed deciduous trees that are bare: drop and leaf-out ranks are independent. */
function bareShare(table: SeasonTable, at: number): number {
  return (table[at + 1] / RANKS) * ((RANKS - table[at + 2]) / RANKS)
}

/**
 * The phase most of a latitude's deciduous trees are in, for the legend:
 * bare when more than half are, autumn while any show colour.
 */
export function foliagePhase(date: Date, latitude: number): FoliagePhase {
  const table = seasonTable(date), at = latitudeRow(latitude) * 3
  if (bareShare(table, at) > 0.5) return 'bare'
  return table[at] > 0 ? 'autumn' : 'growing'
}

/** Whether any deciduous tree at this latitude can be bare on this date. */
export function anyBare(date: Date, latitude: number): boolean {
  return bareShare(seasonTable(date), latitudeRow(latitude) * 3) > 0
}

/** The phase of one tree, by its hash byte and its species' timings (as `leafCode` and the colour SQL read them). */
export function treePhase(date: Date, latitude: number, hash: number, dropTiming = 0, leafTiming = 0): FoliagePhase {
  return rankPhase(seasonTable(date), latitudeRow(latitude), dropRank(hash & 15, dropTiming), leafOutRank(hash >> 4, leafTiming))
}

/** A day's counts at a latitude, as SQL expressions. */
export type SeasonCountsSql = { coloured: string; dropped: string; leafed: string }

/** Whole degrees either side of `near` whose counts the colour SQL spells out. */
const NEAR_DEGREES = 2

/**
 * A day's season table at each row's latitude row (`row`), as SQL: the degrees around
 * `near` (the camera's latitude, where nearly every row a read touches
 * stands) as constants, anything else read from the whole table. On
 * DuckDB-WASM a read from a constant list costs a list a row, 150 ms on a
 * Boston overview batch; the CASE over a few degrees costs nothing to speak
 * of, and the answer is the table's either way.
 */
export function seasonCountsSql(table: SeasonTable, row: string, near: number | null = null): SeasonCountsSql {
  const nearRows: number[] = []
  if (near !== null && Number.isFinite(near)) {
    const centre = latitudeRow(near)
    for (let r = Math.max(0, centre - NEAR_DEGREES); r <= Math.min(LATITUDE_ROWS - 1, centre + NEAR_DEGREES); r++) nearRows.push(r)
  }
  const column = (offset: number) => {
    const values: number[] = []
    for (let r = 0; r < LATITUDE_ROWS; r++) values.push(table[r * 3 + offset])
    const whole = `list_extract([${values.join(', ')}], 1 + ${row})`
    if (!nearRows.length) return whole
    return `(CASE ${row} ${nearRows.map((r) => `WHEN ${r} THEN ${values[r]}`).join(' ')} ELSE ${whole} END)`
  }
  return { coloured: column(0), dropped: column(1), leafed: column(2) }
}

/**
 * The season columns each block table carries, worked out once as a block
 * loads rather than in every colour read: eight bits of the tree id's hash
 * for its ranks (two nibbles, drop and leaf-out), eight more that pick among
 * a species' shades, and the latitude row.
 */
export function seasonColumnsSql(treeId: string, latitude: string): string {
  return `CAST((hash(${treeId}) >> 8) & 255 AS UTINYINT) AS season_bits,
      CAST(hash(${treeId}) & 255 AS UTINYINT) AS shade_bits,
      CAST(${latitudeRowSql(latitude)} AS UTINYINT) AS season_row`
}

/** A tree's season bits as a read hands them over. */
export function seasonHashSql(alias: string): string {
  return `${alias}.season_bits`
}

/** A latitude's season table row, as `latitudeRow` reads it. */
export function latitudeRowSql(latitude: string): string {
  return `CAST(LEAST(${LATITUDE_ROWS - 1}, GREATEST(0, floor(${latitude}) + 90)) AS INTEGER)`
}

/**
 * The species shade table as the colour SQL reads it, from the three phase
 * lists `source` returns (speciesShadeSql, or the worker's snapped tiers):
 * one list, growing then autumn then bare, and each part's length, so a
 * tree's shade is one integer offset into it rather than a list picked per row.
 */
export function packedShadeSql(source: string): string {
  const parts = SHADE_PHASES.map((phase) => `COALESCE(${phase}, [])`)
  return `SELECT species, ${parts.join(' || ')} AS shades,
  CAST(len(${parts[0]}) AS INTEGER) AS g, CAST(len(${parts[1]}) AS INTEGER) AS a, CAST(len(${parts[2]}) AS INTEGER) AS b,
  drop_timing, leaf_timing
FROM (${source}) __phases`
}

/**
 * A tree's phase, 0 growing, 1 autumn, 2 bare: `ss` the packed shade
 * table's row, `fs` the day's counts at the tree's latitude. The
 * ranks are `dropRank` and `leafOutRank` over the bits `seasonHashSql` hands
 * the desktop, so the two agree tree by tree. `aggregated` reads every tree
 * at its species' middle rank: an overview cell draws a species in one
 * colour, and a mix of phases there would split it into three.
 */
export function seasonPhaseSql(alias: string, ss: string, fs: SeasonCountsSql, aggregated = false): string {
  const h = `CAST(${alias}.season_bits AS INTEGER)`
  const j = aggregated ? '8' : `(${h} & 15)`, k = aggregated ? '8' : `(${h} >> 4)`
  const drop = `(CASE ${ss}.drop_timing WHEN 1 THEN ${j} >> 1 WHEN 2 THEN 8 + (${j} >> 1) WHEN 3 THEN 12 + (${j} >> 2) ELSE ${j} END)`
  const leaf = `(CASE ${ss}.leaf_timing WHEN 1 THEN ${k} >> 1 WHEN 2 THEN 8 + (${k} >> 1) ELSE ${k} END)`
  return `(CASE WHEN ${drop} < ${fs.dropped} AND ${leaf} >= ${fs.leafed} THEN 2 WHEN ${drop} < ${fs.coloured} THEN 1 ELSE 0 END)`
}

/**
 * A tree's shade for its phase, NULL where the species has none for it: a
 * shade of that phase's part of the packed list, spread by tree id, or its
 * first in an overview cell.
 */
export function seasonShadeSql(alias: string, ss: string, fs: SeasonCountsSql, aggregated = false): string {
  const pick = (length: string) => aggregated
    ? `NULLIF(${length}, 0) * 0`
    : `CAST(${alias}.shade_bits AS INTEGER) % NULLIF(${length}, 0)`
  return `list_extract(${ss}.shades, 1 + CASE ${seasonPhaseSql(alias, ss, fs, aggregated)}
    WHEN 2 THEN ${ss}.g + ${ss}.a + ${pick(`${ss}.b`)}
    WHEN 1 THEN ${ss}.g + ${pick(`${ss}.a`)}
    ELSE ${pick(`${ss}.g`)} END)`
}

/** One species' row of the packed fine shade table, keyed by its code in the world's species ENUM. */
export type ShadeRow = { code: number; shades: readonly string[]; g: number; a: number; b: number; drop_timing: number; leaf_timing: number }

/**
 * The packed fine shade table as the worker colours the desktop's dots from
 * it, without a colour read: a dot's shade is its species' part of the list
 * for its phase, picked by its `shade_bits`, exactly as `seasonShadeSql`
 * picks it for the crowns and the tiles. Built once a world and shade table.
 */
export class ShadeLookup {
  /** By species code: where its shades start in `shades`, -1 for none. */
  private readonly start: Int32Array
  /** By species code: its growing, autumn and bare lengths, then its drop and leaf-out timing. */
  private readonly parts: Uint8Array
  readonly shades: string[] = []

  constructor(rows: Iterable<ShadeRow>) {
    const list = [...rows].filter((r) => r.code >= 0)
    const size = list.reduce((max, r) => Math.max(max, r.code + 1), 0)
    this.start = new Int32Array(size).fill(-1)
    this.parts = new Uint8Array(size * 5)
    for (const r of list) {
      this.start[r.code] = this.shades.length
      this.shades.push(...r.shades)
      this.parts.set([r.g, r.a, r.b, r.drop_timing, r.leaf_timing], r.code * 5)
    }
  }

  static none(): ShadeLookup {
    return new ShadeLookup([])
  }

  /** Each of `shades`' palette index in `palette`, `missing` for one it does not list. */
  paletteIndices(palette: readonly string[], missing: number): Uint8Array {
    const at = new Map(palette.map((color, i) => [color, i]))
    return Uint8Array.from(this.shades, (shade) => at.get(shade) ?? missing)
  }

  /** A tree's palette index on `table`'s day; `unknown` where its species has no shade for its phase. */
  colorIndex(code: number, row: number, seasonBits: number, shadeBits: number, table: SeasonTable, indices: Uint8Array, unknown: number): number {
    const start = code >= 0 && code < this.start.length ? this.start[code] : -1
    if (start < 0) return unknown
    const p = code * 5, parts = this.parts
    const phase = rankPhase(table, row, dropRank(seasonBits & 15, parts[p + 3]), leafOutRank(seasonBits >> 4, parts[p + 4]))
    const part = phase === 'growing' ? 0 : phase === 'autumn' ? 1 : 2
    const offset = part === 0 ? 0 : part === 1 ? parts[p] : parts[p] + parts[p + 1]
    const length = parts[p + part]
    return length ? indices[start + offset + (shadeBits % length)] : unknown
  }
}

/** The fine shade table's rows by species code, as `ShadeLookup` takes them; `enumType` the world's species type. */
export function shadeLookupSql(table: string, enumType: string): string {
  return `SELECT CAST(enum_code(TRY_CAST(species AS ${enumType})) AS INTEGER) AS code, shades, g, a, b, drop_timing, leaf_timing
  FROM ${table} WHERE TRY_CAST(species AS ${enumType}) IS NOT NULL`
}

/** A month of the Northern Hemisphere calendar the enrichment stores (bloom_months) as it falls at `latitude`. */
export function localMonth(month: number, latitude: number | null | undefined): number {
  return latitude != null && latitude < 0 ? ((month + 5) % 12) + 1 : month
}

/** `localMonth` over a list. */
export function localMonths(months: readonly number[], latitude: number | null | undefined): number[] {
  return months.map((m) => localMonth(m, latitude))
}

/**
 * The 1-degree cell foliage_defaults.preql keys its genus shares on:
 * `(floor(lat) + 90) * 360 + floor(lng) + 180`, as the model computes it. The
 * two tests that pin it (data/raw/tests/test_foliage_defaults.py and
 * foliageSeason.test.ts) agree on Boston's cell.
 */
export function foliageCell(latitude: number, longitude: number): number {
  return (Math.floor(latitude) + 90) * 360 + Math.floor(longitude) + 180
}

/** A timing column's code (TIMING_CODES): 0 for mid or none. */
export function timingCodeSql(column: string): string {
  return `CAST(CASE CAST(${column} AS VARCHAR) ${Object.entries(TIMING_CODES).map(([k, v]) => `WHEN '${k}' THEN ${v}`).join(' ')} ELSE 0 END AS UTINYINT)`
}

/**
 * The species rows the lookup is built from, by the code of the world's
 * species ENUM (`enum_code`): each enriched species' habit, and the genus
 * whose published share decides it instead (`open_genus`), for a species
 * recorded to its genus alone or of an unknown habit, and its two leaf
 * timings (`timingCodeSql`). `enumType` is the
 * world's species type (workers/cityTables.ts CITY_ENUM_TYPES.species).
 */
export function foliageSpeciesSql(enumType: string, enrichment = 'species_enrichment'): string {
  return `SELECT CAST(enum_code(v.s) AS INTEGER) AS code, fs.deciduous, fs.open_genus,
    COALESCE(fs.drop_timing, 0) AS drop_timing, COALESCE(fs.leaf_timing, 0) AS leaf_timing
  FROM (SELECT CAST(unnest(enum_range(NULL::${enumType})) AS ${enumType}) AS s) v
  LEFT JOIN (
    SELECT species,
      any_value(is_evergreen = false) AS deciduous,
      any_value(CASE WHEN is_evergreen IS NULL OR species = genus THEN genus END) AS open_genus,
      any_value(${timingCodeSql('leaf_drop_timing')}) AS drop_timing,
      any_value(${timingCodeSql('leaf_out_timing')}) AS leaf_timing
    FROM ${enrichment} WHERE species IS NOT NULL GROUP BY species
  ) fs ON CAST(v.s AS VARCHAR) = fs.species`
}

/** The published genus shares as the lookup reads them: deciduous when most identified trees there are. */
export function foliageDefaultsSql(file: string): string {
  return `SELECT CAST(cell AS INTEGER) AS cell, genus, deciduous_share >= 0.5 AS deciduous
  FROM read_parquet('${file}') WHERE deciduous_share IS NOT NULL AND genus IS NOT NULL`
}

/** A tree's species as a query hands it over: its code in the world's species ENUM, -1 for none. */
export function speciesCodeSql(alias: string): string {
  return `COALESCE(CAST(enum_code(${alias}.species) AS INTEGER), -1)`
}

/** A species that keeps its leaves, or whose habit nothing answers. */
const KEEPS = -1
/** A species that drops them, wherever it stands. */
const DROPS = -2

/**
 * Whether a tree drops its leaves, and when, by its species code and where
 * it stands: built once a world (the species ENUM is the world's), read per
 * tree as typed-array and map lookups instead of a join in every query. A
 * crown read and a chunk of dots each ask it once per tree.
 */
export class FoliageLookup {
  /** By species code: KEEPS, DROPS, or the index of the genus whose share decides it. */
  private readonly habit: Int32Array
  /** By species code: the enrichment's own answer for an open species, where its genus has no share here. */
  private readonly fallback: Uint8Array
  /** By species code: drop timing in the low two bits, leaf-out timing in the next two. */
  private readonly timing: Uint8Array
  /** Deciduous by `cell * genera + genus index`, for the cells with a published share. */
  private readonly shares = new Map<number, boolean>()
  private readonly genera: number

  constructor(
    species: Iterable<{ code: number; deciduous: boolean | null; open_genus: string | null; drop_timing?: number; leaf_timing?: number }>,
    defaults: Iterable<{ cell: number; genus: string; deciduous: boolean }>,
  ) {
    const rows = [...species]
    const size = rows.reduce((max, r) => Math.max(max, r.code + 1), 0)
    this.habit = new Int32Array(size).fill(KEEPS)
    this.fallback = new Uint8Array(size)
    this.timing = new Uint8Array(size)
    const genusIndex = new Map<string, number>()
    for (const r of rows) {
      if (r.code < 0) continue
      this.timing[r.code] = ((r.drop_timing ?? 0) & 3) | (((r.leaf_timing ?? 0) & 3) << 2)
      if (r.open_genus) {
        let g = genusIndex.get(r.open_genus)
        if (g === undefined) genusIndex.set(r.open_genus, g = genusIndex.size)
        this.habit[r.code] = g
        this.fallback[r.code] = r.deciduous ? 1 : 0
      } else if (r.deciduous) {
        this.habit[r.code] = DROPS
      }
    }
    this.genera = Math.max(1, genusIndex.size)
    for (const d of defaults) {
      const g = genusIndex.get(d.genus)
      if (g !== undefined) this.shares.set(d.cell * this.genera + g, !!d.deciduous)
    }
  }

  /** An empty lookup: every tree keeps its leaves. */
  static none(): FoliageLookup {
    return new FoliageLookup([], [])
  }

  /** Whether the tree's species may be bare somewhere: a tree that never is needs no position. */
  mayDrop(code: number): boolean {
    return code >= 0 && code < this.habit.length && this.habit[code] !== KEEPS
  }

  /** The tree's `leafCode` from its species, where it stands and its season hash byte; 0 for one that keeps its leaves. */
  leafCode(code: number, latitude: number, longitude: number, hash: number): number {
    if (!this.mayDrop(code)) return 0
    const h = this.habit[code]
    const drops = h === DROPS
      || (this.shares.get(foliageCell(latitude, longitude) * this.genera + h) ?? this.fallback[code] === 1)
    const t = this.timing[code]
    return drops ? leafCode(latitude, hash, t & 3, t >> 2) : 0
  }
}

export const FOLIAGE_PHASE_LABEL: Record<FoliagePhase, string> = {
  growing: 'Leaf shade by species · growing season',
  autumn: 'Leaf shade by species · autumn colour',
  bare: 'Leaf shade by species · winter, deciduous trees shown by bark',
}

export const FOLIAGE_LEGEND_NOTE = 'No recorded shade yet'

/** A deciduous tree with no bark shade recorded, in winter: bare branches. */
export const BARE_BRANCH_COLOR = '#8a7f73'

/** The shade list columns of the species shade table, one a phase. */
export const SHADE_PHASES: readonly FoliagePhase[] = ['growing', 'autumn', 'bare']

/**
 * The species shade table: (species, growing, autumn, bare, drop_timing,
 * leaf_timing), a shade list a phase, only species with at least one shade.
 * `is_evergreen` decides whether autumn and winter apply; a species whose
 * evergreen-ness is unknown takes its autumn shade when it has one, and is
 * never bared. The colour SQL picks a tree's list by its own phase
 * (`colorSql` in workers/cityTables.ts).
 */
export function speciesShadeSql(): string {
  const autumn = `CASE WHEN se.is_evergreen OR len(COALESCE(se.fall_foliage_colors, [])) = 0 THEN se.foliage_colors ELSE se.fall_foliage_colors END`
  const bare = `CASE WHEN se.is_evergreen = false THEN [COALESCE(se.trunk_color, '${BARE_BRANCH_COLOR}')] ELSE se.foliage_colors END`
  // One row a species, so the join never multiplies a tree.
  return `SELECT species, any_value(growing) AS growing, any_value(autumn) AS autumn, any_value(bare) AS bare,
  any_value(drop_timing) AS drop_timing, any_value(leaf_timing) AS leaf_timing FROM (
  SELECT se.species, se.foliage_colors AS growing, ${autumn} AS autumn, ${bare} AS bare,
    ${timingCodeSql('se.leaf_drop_timing')} AS drop_timing, ${timingCodeSql('se.leaf_out_timing')} AS leaf_timing
  FROM species_enrichment se
) WHERE len(COALESCE(growing, [])) + len(COALESCE(autumn, [])) + len(COALESCE(bare, [])) > 0
GROUP BY species`
}

/**
 * A packed shade table (packedShadeSql's shape) read straight from the
 * enrichment table, whose writers pack each species' shades on both palettes
 * (data/raw/enrichment/_shade_palette.py): `leaf_shades` for the fine one,
 * `leaf_shades_overview` for the overview tiles'.
 */
export function publishedShadeSql(column: 'leaf_shades' | 'leaf_shades_overview', enrichment = 'species_enrichment'): string {
  return `SELECT species, any_value(${column}) AS shades,
  ${['g', 'a', 'b'].map((name, k) => `any_value(CAST(leaf_shade_counts[${k + 1}] AS INTEGER)) AS ${name}`).join(', ')},
  any_value(${timingCodeSql('leaf_drop_timing')}) AS drop_timing, any_value(${timingCodeSql('leaf_out_timing')}) AS leaf_timing
FROM ${enrichment} WHERE len(${column}) > 0
GROUP BY species`
}

const hex2 = (v: number) => v.toString(16).padStart(2, '0')

function rgb(hex: string): [number, number, number] | null {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim())
  if (!m) return null
  const n = parseInt(m[1], 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}

type Rgb = [number, number, number]

/** "Redmean" weighted RGB distance, squared: cheap, and closer to the eye than plain RGB. */
function shadeDistance(c: Rgb, p: Rgb): number {
  const rMean = (c[0] + p[0]) / 2
  const dr = c[0] - p[0], dg = c[1] - p[1], db = c[2] - p[2]
  return (2 + rMean / 256) * dr * dr + 4 * dg * dg + (2 + (255 - rMean) / 256) * db * db
}

/** A shade whose green channel leads: a leaf, whatever its grey or olive cast. */
const greenLed = (c: Rgb) => c[1] >= c[0] && c[1] >= c[2]

/**
 * How many colours the overview tiles (z11 to z14, grid cells under a
 * heatmap) paint leaf shades with, on a phone or a desktop without WebGL2.
 * Each colour is a heatmap and a circle layer, so the count is their cost.
 * Over the published table's 3,260 growing-season shades the mean redmean
 * error is 42 at eight fitted colours, against 44 for the 17 fixed colours
 * the tiles painted before. The tree tiles (z15 up) carry their colour on
 * each feature and take the fine palette (fineShadeMap).
 */
export const OVERVIEW_SHADE_COUNT = 8

/**
 * Each recorded shade's paint colour from `count` colours fitted to the
 * shades themselves (k-means under the redmean distance, from the farthest
 * points, so the same shades always give the same colours). A green-led shade
 * takes the nearest green-led colour: the grey- and olive-greens of conifers
 * and glaucous foliage (Pinus parviflora's #778e68) can sit nearer a bark
 * colour, and an evergreen painted bark reads as a bare tree. Something not a
 * colour is left out.
 */
export function fittedShadeMap(hexes: Iterable<string>, count: number, iterations = 12): Map<string, string> {
  const shades = new Map<string, Rgb>()
  for (const hex of hexes) {
    const c = rgb(hex)
    if (c) shades.set(hex, c)
  }
  const points = [...shades.values()]
  if (!points.length || count < 1) return new Map()
  const mean: Rgb = [0, 1, 2].map((i) => points.reduce((s, c) => s + c[i], 0) / points.length) as Rgb
  let first = points[0]
  for (const c of points) if (shadeDistance(c, mean) < shadeDistance(first, mean)) first = c
  const centres: Rgb[] = [[...first]]
  const nearestSoFar = points.map((c) => shadeDistance(c, first))
  while (centres.length < Math.min(count, points.length)) {
    let far = 0
    for (let i = 1; i < points.length; i++) if (nearestSoFar[i] > nearestSoFar[far]) far = i
    if (nearestSoFar[far] === 0) break
    centres.push([...points[far]])
    for (let i = 0; i < points.length; i++) nearestSoFar[i] = Math.min(nearestSoFar[i], shadeDistance(points[i], points[far]))
  }
  const nearest = (c: Rgb, among: readonly number[]) => {
    let best = among[0], bestDistance = Infinity
    for (const j of among) {
      const d = shadeDistance(c, centres[j])
      if (d < bestDistance) { bestDistance = d; best = j }
    }
    return best
  }
  const all = centres.map((_, j) => j)
  for (let it = 0; it < iterations; it++) {
    const sums = centres.map(() => [0, 0, 0, 0])
    for (const c of points) {
      const s = sums[nearest(c, all)]
      s[0] += c[0]; s[1] += c[1]; s[2] += c[2]; s[3]++
    }
    sums.forEach((s, j) => { if (s[3]) centres[j] = [s[0] / s[3], s[1] / s[3], s[2] / s[3]] })
  }
  const paints = centres.map((c) => '#' + c.map((v) => hex2(Math.round(v))).join(''))
  const greens = all.filter((j) => greenLed(centres[j]))
  const out = new Map<string, string>()
  for (const [hex, c] of shades) out.set(hex, paints[nearest(c, greenLed(c) && greens.length ? greens : all)])
  return out
}

/**
 * Distinct shades the desktop's dots and the crowns may paint. The dots
 * address a palette by one byte (workers/cityPoints.ts MAX_POINT_PALETTE,
 * 255 after the fallback); the rest is left for a chat override's colours
 * and the no-shade grey.
 */
export const FINE_SHADE_BUDGET = 200

/**
 * Each recorded shade's paint colour where a palette of `budget` entries is
 * all the renderer needs: the shades binned on an even RGB grid, each bin
 * painted the mean of the shades in it, the grid's step the finest that
 * leaves no more than `budget` bins. Over the published table (3,260
 * growing-season shades) that is a step of 26 and a mean redmean error of 14.
 * Something not a colour is left out.
 */
export function fineShadeMap(hexes: Iterable<string>, budget = FINE_SHADE_BUDGET): Map<string, string> {
  const colors = new Map<string, [number, number, number]>()
  for (const hex of hexes) {
    const c = rgb(hex)
    if (c) colors.set(hex, c)
  }
  for (let step = 1; step <= 256; step += step < 8 ? 1 : 2) {
    const bins = new Map<string, { sum: [number, number, number]; members: string[] }>()
    for (const [hex, c] of colors) {
      const key = `${Math.floor(c[0] / step)},${Math.floor(c[1] / step)},${Math.floor(c[2] / step)}`
      let bin = bins.get(key)
      if (!bin) bins.set(key, bin = { sum: [0, 0, 0], members: [] })
      bin.sum[0] += c[0]; bin.sum[1] += c[1]; bin.sum[2] += c[2]
      bin.members.push(hex)
    }
    if (bins.size > budget) continue
    const out = new Map<string, string>()
    for (const { sum, members } of bins.values()) {
      const paint = '#' + sum.map((s) => hex2(Math.round(s / members.length))).join('')
      for (const hex of members) out.set(hex, paint)
    }
    return out
  }
  return new Map()
}
