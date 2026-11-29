import type { TreeForm } from '../types'
import { treeArtwork } from './treeArtwork'
import { validCrownWidth, validTreeHeight } from './treeCrowns'

/**
 * The size a tree card's scale figure draws a tree at, beside a person: the tree's own measure where
 * it has one, else the estimate the map draws it at, else the species' typical mature size. A
 * dimension with none of those takes the other's and the form's drawn proportions.
 */

/** Where a dimension came from, most trusted first. */
export type ScaleSource = 'measured' | 'estimated' | 'species' | 'drawn'

export interface TreeScale {
  form: TreeForm
  widthM: number
  heightM: number
  widthSource: ScaleSource
  heightSource: ScaleSource
}

export interface TreeScaleInput {
  tree_form: string | null
  crown_width_m: number | null
  predicted_crown_width_m?: number | null
  height_m: number | null
  predicted_height_m: number | null
  mature_height_min_ft: number | null
  mature_height_max_ft: number | null
  canopy_spread_min_ft: number | null
  canopy_spread_max_ft: number | null
}

/** The height a person stands in the figure, in metres. */
export const PERSON_HEIGHT_M = 1.75

const FT = 0.3048
const FORMS: readonly TreeForm[] = ['broadleaf', 'conifer', 'palm', 'columnar', 'ornamental', 'spreading', 'weeping', 'multi_trunk', 'shrub', 'default']

export function scaleForm(value: string | null): TreeForm {
  return FORMS.includes(value as TreeForm) ? (value as TreeForm) : 'default'
}

/** Where the drawing's foot is, as a y in its cell (the sprite atlas's `base`). */
export function artworkBase(form: TreeForm): number {
  return form === 'multi_trunk' ? 0.9 : 0.95
}

/** The form's drawn height over its drawn crown width. */
export function artworkRatio(form: TreeForm): number {
  const art = treeArtwork(form)
  return (artworkBase(form) - art.crownTop) / art.crownFraction
}

function midpointFt(min: number | null, max: number | null): number | null {
  const values = [min, max].filter((v): v is number => typeof v === 'number' && Number.isFinite(v) && v > 0)
  return values.length ? (values.reduce((a, b) => a + b, 0) / values.length) * FT : null
}

export function resolveTreeScale(tree: TreeScaleInput): TreeScale | null {
  const form = scaleForm(tree.tree_form)
  const width: [number, ScaleSource] | null = validCrownWidth(tree.crown_width_m) ? [tree.crown_width_m, 'measured']
    : validCrownWidth(tree.predicted_crown_width_m) ? [tree.predicted_crown_width_m, 'estimated']
    : (() => { const m = midpointFt(tree.canopy_spread_min_ft, tree.canopy_spread_max_ft); return m && validCrownWidth(m) ? [m, 'species'] as [number, ScaleSource] : null })()
  const height: [number, ScaleSource] | null = validTreeHeight(tree.height_m) ? [tree.height_m, 'measured']
    : validTreeHeight(tree.predicted_height_m) ? [tree.predicted_height_m, 'estimated']
    : (() => { const m = midpointFt(tree.mature_height_min_ft, tree.mature_height_max_ft); return m && validTreeHeight(m) ? [m, 'species'] as [number, ScaleSource] : null })()
  if (!width && !height) return null
  const ratio = artworkRatio(form)
  const [widthM, widthSource] = width ?? [height![0] / ratio, 'drawn' as ScaleSource]
  const [heightM, heightSource] = height ?? [width![0] * ratio, 'drawn' as ScaleSource]
  return { form, widthM, heightM, widthSource, heightSource }
}

/** A length for the figure's labels: one decimal under 10 m, `~` for anything not measured. */
export function formatScaleLength(metres: number, source: ScaleSource): string {
  const value = metres < 10 ? metres.toFixed(1) : String(Math.round(metres))
  return `${source === 'measured' ? '' : '~'}${value} m`
}

/** The figure's footnote: what the unmeasured dimensions rest on. */
export function scaleNote(scale: TreeScale): string | null {
  const why: Record<Exclude<ScaleSource, 'measured'>, string> = {
    estimated: 'estimated from trunk diameter',
    species: 'typical mature size for the species',
    drawn: 'from the form’s proportions',
  }
  const { widthSource: w, heightSource: h } = scale
  if (w === h) return w === 'measured' ? null : `${why[w][0].toUpperCase()}${why[w].slice(1)}.`
  const parts = [h !== 'measured' ? `height ${why[h]}` : null, w !== 'measured' ? `spread ${why[w]}` : null].filter(Boolean) as string[]
  return `${parts.join('; ')[0].toUpperCase()}${parts.join('; ').slice(1)}.`
}
