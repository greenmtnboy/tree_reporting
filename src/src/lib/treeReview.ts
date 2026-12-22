import { useDuckDB } from '../composables/useDuckDB'
import { e2eFixtures } from './e2eFixtures'
import { REMOTE_TREES_BASE_URL, TREE_DATA_VERSION } from '../workers/parquetUrls'

/**
 * Why a tree's recorded values want a second look (data/raw/city_derived.preql,
 * `city_tree_review`). `dbh_outlier`: the diameter is 30"+ and over three
 * times its species' mean in the city.
 */
export type ReviewFlag = 'dbh_outlier'

export interface TreeReview {
  flag: ReviewFlag
  /** The species' mean diameter in the city, in inches, for the card's note. */
  speciesMeanDbh: number | null
}

const quote = (s: string) => `'${s.replace(/'/g, "''")}'`

/** The city's review file: its flagged trees, a few thousand rows at most, and one row with a null flag. */
export function cityReviewParquetUrl(city: string): string | null {
  const lower = city.toLowerCase()
  if (!/^[a-z]{2}[a-z]{3}$/.test(lower)) return null
  return `${REMOTE_TREES_BASE_URL}/${lower}_tree_review_v${TREE_DATA_VERSION}.parquet`
}

/**
 * One tree's review flag, or null. Best-effort: a city whose derived job has
 * not yet published its review file, or any failed read, is "no flag".
 */
export async function loadTreeReview(treeId: string, city: string): Promise<TreeReview | null> {
  const fixture = e2eFixtures()
  if (fixture) return fixture.treeReviews?.[treeId] ?? null
  const url = cityReviewParquetUrl(city)
  if (!url) return null
  try {
    const { rows } = await useDuckDB().query(
      `SELECT review_flag, species_mean_dbh FROM read_parquet(${quote(url)}) WHERE tree_id = ${quote(treeId)} LIMIT 1`,
    )
    const row = rows[0]
    if (!row || row.review_flag !== 'dbh_outlier') return null
    const mean = row.species_mean_dbh == null ? null : Number(row.species_mean_dbh)
    return { flag: 'dbh_outlier', speciesMeanDbh: Number.isFinite(mean) ? mean : null }
  } catch (err) {
    console.warn('[TreeCard] review flag unavailable', err)
    return null
  }
}

/** A flagged tree, as the Second Opinions mission lists it. */
export interface ReviewTarget {
  treeId: string
  city: string
  species: string | null
  dbhInches: number | null
  speciesMeanDbh: number | null
}

/**
 * The city's flagged trees, most out of line first: the Second Opinions
 * mission's targets. Best-effort, like the card: no file means no mission.
 */
export async function loadReviewTargets(city: string, limit = 10): Promise<ReviewTarget[]> {
  const fixture = e2eFixtures()
  if (fixture) return (fixture.reviewTargets ?? []).filter(t => t.city === city).slice(0, limit)
  const url = cityReviewParquetUrl(city)
  if (!url) return []
  try {
    const { rows } = await useDuckDB().query(`
      SELECT tree_id, species, diameter_at_breast_height, species_mean_dbh
      FROM read_parquet(${quote(url)})
      WHERE review_flag = 'dbh_outlier'
      ORDER BY diameter_at_breast_height / nullif(species_mean_dbh, 0) DESC NULLS LAST, tree_id
      LIMIT ${Math.max(1, Math.floor(limit))}
    `)
    const num = (v: unknown) => (v == null || !Number.isFinite(Number(v)) ? null : Number(v))
    return rows.map(row => ({
      treeId: String(row.tree_id),
      city,
      species: row.species == null ? null : String(row.species),
      dbhInches: num(row.diameter_at_breast_height),
      speciesMeanDbh: num(row.species_mean_dbh),
    }))
  } catch (err) {
    console.warn('[Missions] review targets unavailable', err)
    return []
  }
}

/**
 * The card's note: shown while the tree is flagged and nobody has checked in
 * since (a visit is the second look). An unknown check-in count is not
 * evidence that nobody has visited, as for an unconfirmed prediction.
 */
export function reviewNote(
  review: TreeReview | null,
  checkinCount: number | null | undefined,
  dbhInches: number | null | undefined,
): string | null {
  if (!review || checkinCount !== 0) return null
  const dbh = dbhInches != null ? `${Math.round(dbhInches)}″` : 'recorded'
  const mean = review.speciesMeanDbh != null ? ` (about ${Math.round(review.speciesMeanDbh)}″ on average here)` : ''
  return `This tree's ${dbh} trunk diameter is unusually large for its species${mean}. Check in or suggest a correction to give it a second look.`
}
