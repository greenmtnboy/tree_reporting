import { describe, expect, test } from 'vitest'
import { artworkRatio, formatScaleLength, resolveTreeScale, scaleNote, type TreeScaleInput } from './treeScale'

const none: TreeScaleInput = {
  tree_form: 'broadleaf', crown_width_m: null, predicted_crown_width_m: null, height_m: null, predicted_height_m: null,
  mature_height_min_ft: null, mature_height_max_ft: null, canopy_spread_min_ft: null, canopy_spread_max_ft: null,
}

describe('the tree card scale figure', () => {
  test('a measure wins over an estimate, an estimate over the species', () => {
    const scale = resolveTreeScale({ ...none, crown_width_m: 8, predicted_crown_width_m: 5, height_m: 12, predicted_height_m: 9, mature_height_max_ft: 60 })!
    expect(scale).toMatchObject({ widthM: 8, heightM: 12, widthSource: 'measured', heightSource: 'measured' })
    expect(resolveTreeScale({ ...none, predicted_crown_width_m: 5, predicted_height_m: 9 })).toMatchObject({ widthSource: 'estimated', heightSource: 'estimated' })
  })

  test('the species mature size is the midpoint of its range, in metres', () => {
    const scale = resolveTreeScale({ ...none, tree_form: 'shrub', mature_height_min_ft: 5, mature_height_max_ft: 15, canopy_spread_min_ft: 10, canopy_spread_max_ft: 10 })!
    expect(scale.heightM).toBeCloseTo(10 * 0.3048)
    expect(scale.widthM).toBeCloseTo(10 * 0.3048)
    expect(scaleNote(scale)).toBe('Typical mature size for the species.')
  })

  test('a missing dimension takes the form’s drawn proportions', () => {
    const scale = resolveTreeScale({ ...none, tree_form: 'conifer', predicted_height_m: 10 })!
    expect(scale.widthSource).toBe('drawn')
    expect(scale.heightM / scale.widthM).toBeCloseTo(artworkRatio('conifer'))
    // A conifer is drawn taller than wide, a shrub about as tall as wide or less.
    expect(artworkRatio('conifer')).toBeGreaterThan(1)
    expect(artworkRatio('shrub')).toBeLessThan(1)
  })

  test('nothing to size from draws no figure', () => {
    expect(resolveTreeScale(none)).toBeNull()
  })

  test('labels mark what was not measured', () => {
    expect(formatScaleLength(4.24, 'measured')).toBe('4.2 m')
    expect(formatScaleLength(14.7, 'estimated')).toBe('~15 m')
  })
})
