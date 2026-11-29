import { CROWN_BYTE_PER_M } from './treeDots'
import { MAX_CROWN_WIDTH, validCrownWidth, validTreeHeight } from './treeCrowns'

/**
 * A species' typical mature size, for the trees the map has no size for: no recorded crown or
 * height and nothing to predict one from (no trunk diameter). The midpoint of the enrichment
 * table's mature ranges, in metres, keyed by the world's species ENUM code, so the crown and dot
 * reads fill it in after their query with an array lookup rather than a join.
 *
 * A tree drawn from its species stays unmeasured (a dashed ring on the phone, `~` on the card).
 */

const FT = 0.3048

/** One row per species code: its mature spread and height midpoints in metres, null where unknown. */
export function speciesSizeSql(enumType: string, enrichment = 'species_enrichment'): string {
  const mid = (lo: string, hi: string) => `CASE
      WHEN ${lo} > 0 AND ${hi} > 0 THEN (${lo} + ${hi}) / 2
      WHEN ${hi} > 0 THEN ${hi} WHEN ${lo} > 0 THEN ${lo} END * ${FT}`
  return `SELECT CAST(enum_code(v.s) AS INTEGER) AS code, ss.spread_m, ss.height_m
  FROM (SELECT CAST(unnest(enum_range(NULL::${enumType})) AS ${enumType}) AS s) v
  JOIN (
    SELECT species,
      any_value(${mid('canopy_spread_min_ft', 'canopy_spread_max_ft')}) AS spread_m,
      any_value(${mid('mature_height_min_ft', 'mature_height_max_ft')}) AS height_m
    FROM ${enrichment} WHERE species IS NOT NULL GROUP BY species
  ) ss ON CAST(v.s AS VARCHAR) = ss.species`
}

export class SpeciesSizeLookup {
  private constructor(private readonly spread: Float32Array, private readonly tall: Float32Array) {}

  static none(): SpeciesSizeLookup {
    return new SpeciesSizeLookup(new Float32Array(0), new Float32Array(0))
  }

  /** From `speciesSizeSql`'s rows; a size outside what the map draws is dropped, not clamped. */
  static fromRows(rows: { code: number; spread_m: number | null; height_m: number | null }[]): SpeciesSizeLookup {
    const n = rows.reduce((m, r) => Math.max(m, r.code + 1), 0)
    const spread = new Float32Array(n).fill(NaN), tall = new Float32Array(n).fill(NaN)
    for (const r of rows) {
      if (!(r.code >= 0)) continue
      if (validCrownWidth(r.spread_m)) spread[r.code] = r.spread_m
      if (validTreeHeight(r.height_m)) tall[r.code] = r.height_m
    }
    return new SpeciesSizeLookup(spread, tall)
  }

  /** Metres, NaN for an unknown species or one with no mature spread. */
  width(code: number): number {
    return code >= 0 && code < this.spread.length ? this.spread[code] : NaN
  }

  height(code: number): number {
    return code >= 0 && code < this.tall.length ? this.tall[code] : NaN
  }

  /** Fill each NaN width and height from its tree's species, in place. */
  fillCrowns(width: Float64Array, height: Float64Array, codes: (i: number) => number): void {
    for (let i = 0; i < width.length; i++) {
      if (Number.isNaN(width[i])) width[i] = this.width(codes(i))
      if (Number.isNaN(height[i])) height[i] = this.height(codes(i))
    }
  }

  /** Fill each 0 (unknown) crown byte from its tree's species, in place (cityPoints crownByteSql's encoding). */
  fillCrownBytes(crown: Uint8Array, species: Int32Array): void {
    for (let i = 0; i < crown.length; i++) {
      if (crown[i] !== 0) continue
      const w = this.width(species[i])
      if (Number.isFinite(w)) crown[i] = Math.min(255, Math.max(1, Math.round(Math.min(w, MAX_CROWN_WIDTH) * CROWN_BYTE_PER_M)))
    }
  }
}
