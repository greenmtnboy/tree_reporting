import { ref } from 'vue'

/**
 * The date the map is drawn for: today, unless the map's route names one (`?date=2027-01-15`,
 * which the debug panel also sets). It decides the season: which deciduous trees are drawn bare
 * (lib/crownBatch) and the "Leaf shade" colours' phase (lib/foliageSeason).
 */
export const MAP_DATE_PARAM = 'date'
const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/

/** A `YYYY-MM-DD` as a local date, or null for anything else. */
export function parseMapDate(value: unknown): Date | null {
  const m = typeof value === 'string' ? ISO_DATE.exec(value.trim()) : null
  if (!m) return null
  const date = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]))
  return date.getMonth() === Number(m[2]) - 1 ? date : null
}

/** The chosen `YYYY-MM-DD`, null for today; TreeMap keeps it in step with the route. */
export const mapDateChoice = ref<string | null>(null)

export function mapDate(): Date {
  return parseMapDate(mapDateChoice.value) ?? new Date()
}

/**
 * True while the chat's colours are on the map (TreeMap keeps it in step): every tree is then
 * drawn in leaf, whatever the date, because a bare tree's sprite is its brown branches and its
 * dot a faint wash, and neither would show the colour the chat published.
 */
export const mapCustomColors = ref(false)

/** The date the renderers draw bare trees for, or null when every tree is drawn in leaf. */
export function mapSeasonDate(): Date | null {
  return mapCustomColors.value ? null : mapDate()
}
