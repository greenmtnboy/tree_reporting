/**
 * The SQL that builds the in-browser tree tables.
 *
 * Kept out of the worker so it can run under native DuckDB in tests. The
 * shapes here are the memory budget: the rows are the largest allocation in
 * the browser, DuckDB-wasm never returns heap to the OS, and iOS Safari
 * reloads a tab that outgrows its process budget (roughly 1 GB on a first
 * visit, a few hundred MB after reloads). Measured 2026-10-23, NYC's 1.16M
 * rows cost 393 MB as a 33-column table and 145 MB in this shape; see
 * docs/MOBILE_LOAD_BUDGET.md.
 *
 * The rows come from the world's block files (worldBlocks.ts), never from a
 * city: `trees_fast` is a view over one table per held cell, and a cell is
 * loaded when the camera nears it and dropped when it is far and the budget
 * is spent (cityWindow.ts). A desktop's cell is a whole block; a phone's is a
 * sixteenth of one.
 *
 * What makes the row narrow:
 * - Low-cardinality strings (species, names, cultivar, source, city) are ENUM
 *   columns: two bytes a row instead of a sixteen-byte string slot plus heap.
 *   The vocabularies are the world's, read once from the manifest's
 *   vocabulary file (a few hundred KB), so every cell shares one set of types
 *   and a value first met in the fiftieth cell is already in its ENUM.
 * - One tile index pair, at z20; coarser zooms shift it (`tileIndexSql`).
 * - The published crown prediction is a column, not a second table.
 * - No per-tree colour table: the base colour is a CASE over `tree_form`, a
 *   lookup in a per-species shade table of a few thousand rows, or a CASE
 *   over the trunk diameter (`colorSql`); a chat override is a sparse table
 *   that exists only while it is active.
 *
 * The `trees` view presents the published schema with ENUMs cast back to
 * VARCHAR, so chat SQL and the URL filters see exactly the types the parquet
 * has. Readers of `trees_fast` inside the app may compare an ENUM column to a
 * string literal directly: a value outside the vocabulary compares unequal
 * rather than erroring (DuckDB 1.4.3, checked).
 */
import { CATEGORY_COLORS as DEFAULT_CATEGORY_COLORS } from '../treeFormColors'
import { seasonColumnsSql, seasonCountsSql, seasonShadeSql, seasonTable, type SeasonCountsSql } from '../lib/foliageSeason'

export const TREES_TABLE = 'trees_fast'
export const TREES_VIEW = 'trees'
export const COLOR_OVERRIDE_TABLE = '__tree_color_override'
/**
 * (species VARCHAR, shades VARCHAR[]): the leaf-shade scheme's colours, one
 * row per species that has any, on the overview tiles' few merged colours
 * (lib/foliageSeason fittedShadeMap, OVERVIEW_SHADE_COUNT).
 */
export const SPECIES_SHADE_TABLE = '__species_shade'
/** The same on the fine palette (lib/foliageSeason fineShadeMap): the tree tiles, the desktop's dots and the crowns. */
export const SPECIES_SHADE_FINE_TABLE = '__species_shade_fine'
/**
 * Which palette a colour read paints leaf shades from: the overview tiles'
 * few merged colours (z11 to z14), or the fine one for everything that draws
 * any colour from one layer.
 */
export type ShadeTier = 'overview' | 'fine'
export const SHADE_TABLES: Record<ShadeTier, string> = {
  overview: SPECIES_SHADE_TABLE,
  fine: SPECIES_SHADE_FINE_TABLE,
}
/** The leaf-shade scheme's colour for a tree whose species has no recorded shade. */
export const UNKNOWN_SHADE_COLOR = '#9e9e9e'
export const TILE_INDEX_ZOOM = 20

export const WEB_MERCATOR_MAX = 20037508.342789244
export const WEB_MERCATOR_WORLD = WEB_MERCATOR_MAX * 2

/** The icon categories; `default` is every form the atlas has no icon for. */
export const TREE_FORMS = ['default', 'palm', 'broadleaf', 'conifer', 'spreading', 'columnar', 'ornamental', 'weeping', 'multi_trunk', 'shrub'] as const

/** ENUM types the tree tables declare, in creation order; dropped in reverse. */
export const CITY_ENUM_TYPES = {
  form: 'tree_form_t',
  city: 'tree_city_t',
  source: 'tree_source_t',
  species: 'tree_species_t',
  name: 'tree_name_t',
  cultivar: 'tree_cultivar_t',
} as const

/** Each ENUM's `kind` in the world's vocabulary file (VOCAB_COLUMNS in data/world/publish_blocks.py). */
export const VOCAB_KINDS: Record<Exclude<keyof typeof CITY_ENUM_TYPES, 'form'>, string> = {
  city: 'city',
  source: 'data_source',
  species: 'species',
  name: 'display_name',
  cultivar: 'cultivar',
}

/**
 * The block columns the worker reads, by name. Every one must be in COLUMNS
 * in data/world/publish_blocks.py (data/raw/tests/test_publish_world_blocks.py
 * holds it); the blocks may carry more, which is how a column is added before
 * the map reads it.
 */
export const WORLD_BLOCK_COLUMNS = [
  'tree_id', 'city', 'data_source', 'species', 'cultivar', 'display_name', 'tree_form', 'notable', 'plant_date',
  'diameter_at_breast_height', 'crown_width_m', 'predicted_crown_width_m', 'height_m', 'predicted_height_m',
  'latitude_e7', 'longitude_e7', 'submission_photo_url',
] as const

/**
 * A block's position, in whole units of this many per degree (`latitude_e7`,
 * `longitude_e7`; COORDINATE_SCALE in data/world/publish_blocks.py). Every
 * read below turns them back into degrees, so nothing past the scan sees them.
 */
export const COORDINATE_SCALE = 10_000_000

/**
 * How the blocks of the manifest in hand store a position: `e7` from format 2,
 * `degrees` (doubles named `latitude`, `longitude`) from format 1. Set by the
 * worker as it loads a manifest, so a map deployed ahead of the first format-2
 * build still reads the live one; the format-1 path goes once no published
 * manifest is format 1.
 */
export type BlockPositions = 'e7' | 'degrees'
let blockPositions: BlockPositions = 'e7'

export function setBlockPositions(positions: BlockPositions): void {
  blockPositions = positions
}

/** The block columns a scan names, for the manifest in hand. */
function blockScanColumns(): string[] {
  if (blockPositions === 'e7') return [...WORLD_BLOCK_COLUMNS]
  return WORLD_BLOCK_COLUMNS.map((column) => column.replace(/_e7$/, ''))
}

/** A position column as the blocks store it. */
function blockStoredColumn(axis: 'latitude' | 'longitude'): string {
  return blockPositions === 'e7' ? `${axis}_e7` : axis
}

/** A position column of the scan, in degrees. */
function blockPositionSql(axis: 'latitude' | 'longitude'): string {
  return blockPositions === 'e7' ? `(${axis}_e7 / ${COORDINATE_SCALE}.0)` : axis
}

/**
 * A box as the scan's own filter, on the stored columns so the parquet reader
 * prunes row groups by their statistics. Widened to whole units outward: a
 * tree on the box's edge is never dropped.
 */
function blockBoxSql(box: { west: number; east: number; south: number; north: number }): string {
  if (blockPositions === 'degrees') {
    return `AND latitude BETWEEN ${box.south} AND ${box.north} AND longitude BETWEEN ${box.west} AND ${box.east}`
  }
  const lo = (value: number) => Math.floor(value * COORDINATE_SCALE)
  const hi = (value: number) => Math.ceil(value * COORDINATE_SCALE)
  return `AND latitude_e7 BETWEEN ${lo(box.south)} AND ${hi(box.north)} AND longitude_e7 BETWEEN ${lo(box.west)} AND ${hi(box.east)}`
}

const sqlString = (value: string) => `'${value.replace(/'/g, "''")}'`

/** The empty table `trees_fast` always unions in, for its shape. */
export const WINDOW_SHAPE_TABLE = 'trees_window_shape'
/**
 * Every tree of the bookmarked city, for the few reads that are about a city
 * and not the ground in view (a deep-linked tree, a species count): the
 * city's projection file, read in place. Readers use tree_id, species,
 * latitude and longitude.
 */
export const PUBLISHED_TREES_VIEW = 'trees_published'
/**
 * In a `query` sent with a point (`at`), the table of the cell under that
 * point: a read about one tree names this instead of `trees_fast`, and the
 * worker loads the cell and puts its table here.
 */
export const TREES_AT_TOKEN = '__trees_at__'
/**
 * In a `query`, one city's notable file (one row per tree with the block bit
 * `notable` set: tree_id, city, tree_name, significance,
 * significance_source). The worker reads it from the manifest's URL only when
 * a query names it, so a map that never opens a notable tree's card never
 * fetches one, and a card fetches only its own city's.
 */
export function notableToken(city: string): string {
  return `__notable_${city.replace(/[^A-Za-z0-9]/g, '')}__`
}
export const NOTABLE_TOKEN_PATTERN = /__notable_([A-Za-z0-9]+)__/g

/** What NOTABLE_TOKEN becomes: the file at `url`, or no rows where the manifest names none. */
export function notableRelationSql(url: string | null): string {
  if (url) return `read_parquet(${sqlString(url)})`
  return `(SELECT CAST(NULL AS VARCHAR) AS tree_id, CAST(NULL AS VARCHAR) AS city, CAST(NULL AS VARCHAR) AS tree_name,
    CAST(NULL AS VARCHAR) AS significance, CAST(NULL AS VARCHAR) AS significance_source WHERE false)`
}

/** Statements that remove the world's tables, in dependency order. */
export function dropWorldTablesSql(cellTables: string[]): string[] {
  return [
    `DROP VIEW IF EXISTS ${TREES_VIEW}`,
    `DROP VIEW IF EXISTS ${PUBLISHED_TREES_VIEW}`,
    `DROP TABLE IF EXISTS ${COLOR_OVERRIDE_TABLE}`,
    `DROP VIEW IF EXISTS ${TREES_TABLE}`,
    ...cellTables.map((table) => `DROP TABLE IF EXISTS ${table}`),
    `DROP TABLE IF EXISTS ${WINDOW_SHAPE_TABLE}`,
    ...Object.values(CITY_ENUM_TYPES).reverse().map((type) => `DROP TYPE IF EXISTS ${type}`),
  ]
}

/**
 * Statements that set the world up, to run once the vocabulary file is
 * readable at `vocabFile`: the ENUM types over the world's vocabulary, an
 * empty `trees_fast` of the right shape, and the `trees` view over it. Rows
 * arrive later, a cell at a time.
 */
export function worldTablesSql(vocabFile: string): string[] {
  const kinds = Object.entries(VOCAB_KINDS) as [keyof typeof VOCAB_KINDS, string][]
  return [
    `CREATE TYPE ${CITY_ENUM_TYPES.form} AS ENUM (${TREE_FORMS.map(sqlString).join(', ')})`,
    ...kinds.map(([key, kind]) => `CREATE TYPE ${CITY_ENUM_TYPES[key]} AS ENUM (
      SELECT value FROM read_parquet(${sqlString(vocabFile)}) WHERE kind = ${sqlString(kind)} AND value IS NOT NULL ORDER BY value)`),
    `CREATE TABLE ${WINDOW_SHAPE_TABLE} AS ${worldRowsSql(null, '')} LIMIT 0`,
    windowViewSql([]),
    treesViewSql(),
  ]
}

/** `trees_published` over a city's projection file; with no city it reads no rows. */
export function publishedTreesViewSql(projectionUrl: string | null): string {
  return `CREATE OR REPLACE VIEW ${PUBLISHED_TREES_VIEW} AS ${projectionUrl
    ? `SELECT * FROM read_parquet(${sqlString(projectionUrl)})`
    : `SELECT * FROM ${TREES_TABLE} LIMIT 0`}`
}

/** A row's cell at `cellZoom` as one integer (cityWindow.ts `cellKey`), from its stored z20 index. */
export function windowCellSql(alias: string, cellZoom: number): string {
  const shift = TILE_INDEX_ZOOM - cellZoom
  return `((${alias}.xtile_z${TILE_INDEX_ZOOM} >> ${shift}) * ${2 ** cellZoom} + (${alias}.ytile_z${TILE_INDEX_ZOOM} >> ${shift}))`
}

/** The table one loaded cell is held in. */
export function windowCellTable(cellKey: number): string {
  return `trees_cell_${cellKey}`
}

/** A cell that is a whole block: its table straight from the block's file. */
export function blockCellSql(cellKey: number, file: string): string {
  return `CREATE TABLE ${windowCellTable(cellKey)} AS ${worldRowsSql([file], '')}`
}

/**
 * One load of cells finer than a block, as three steps: the rows of
 * `cellKeys` out of the block `files` that hold them into `staging` in one
 * scan, a count per cell, and then `windowCellSplitSql` per cell with rows.
 * The box is what the parquet reader prunes row groups on (a block's rows
 * are in Morton order, so a cell is a few adjacent groups); the cell list is
 * what makes the load exact. Each cell gets its own table because a cell is
 * what the window drops.
 */
export function windowStagingSql(
  staging: string,
  files: string[],
  cellKeys: number[],
  box: { west: number; east: number; south: number; north: number },
  cellZoom: number,
): { create: string; counts: string } {
  const where = blockBoxSql(box)
  return {
    create: `CREATE TABLE ${staging} AS
    SELECT * FROM (${worldRowsSql(files, where)}) chunk
    WHERE ${windowCellSql('chunk', cellZoom)} IN (${cellKeys.join(', ')})`,
    counts: `SELECT ${windowCellSql('s', cellZoom)} AS cell, count(*) AS n FROM ${staging} s GROUP BY 1`,
  }
}

export function windowCellSplitSql(staging: string, cellKey: number, cellZoom: number): string {
  return `CREATE TABLE ${windowCellTable(cellKey)} AS SELECT * FROM ${staging} s WHERE ${windowCellSql('s', cellZoom)} = ${cellKey}`
}

/** `trees_fast`: the empty shape and every cell held. */
export function windowViewSql(cellTables: string[]): string {
  return `CREATE OR REPLACE VIEW ${TREES_TABLE} AS ${scopeSelectSql(cellTables)}`
}

function scopeSelectSql(cellTables: string[]): string {
  return [WINDOW_SHAPE_TABLE, ...cellTables].map((table) => `SELECT * FROM ${table}`).join('\n    UNION ALL ')
}

/**
 * `trees_fast` narrowed to some held cells, as a relation to put in a FROM
 * clause. DuckDB plans a union one branch at a time, about a third of a
 * millisecond each, so a read over the whole view costs a desktop holding
 * four hundred blocks over a hundred milliseconds before it touches a row; a
 * read that knows the ground it is about names only those cells.
 */
export function scopeSql(cellTables: string[]): string {
  if (cellTables.length === 0) return WINDOW_SHAPE_TABLE
  return cellTables.length === 1 ? cellTables[0] : `(${cellTables.map((table) => `SELECT * FROM ${table}`).join(' UNION ALL ')})`
}

/**
 * The rows of block files in `trees_fast`'s shape; `files` null is the shape
 * alone, cast from nulls. `where` is appended to the scan's own filter, so it
 * reaches the parquet reader. `rn` is the row's position in its block file:
 * with the block's key it names a tree for as long as the manifest lasts,
 * whether or not the cell is still held, which is what the resident layer
 * keeps instead of a tree id.
 */
function worldRowsSql(files: string[] | null, where: string): string {
  const clampedLat = 'LEAST(GREATEST(CAST(t.latitude AS DOUBLE), -85.05112878), 85.05112878)'
  const lng = 'CAST(t.longitude AS DOUBLE)'
  const n = 2 ** TILE_INDEX_ZOOM
  // The scan's columns with the position in degrees, under the names the
  // rest of the read uses whichever way the blocks store it.
  const others = WORLD_BLOCK_COLUMNS.filter((column) => !column.endsWith('_e7'))
  const scanned = blockScanColumns().filter((column) => !/^(latitude|longitude)(_e7)?$/.test(column))
  const source = files === null
    ? `SELECT ${[...others, 'latitude', 'longitude'].map((column) => `NULL AS ${column}`).join(', ')}, CAST(0 AS BIGINT) AS file_row_number`
    : `SELECT ${scanned.join(', ')}, ${blockPositionSql('latitude')} AS latitude, ${blockPositionSql('longitude')} AS longitude, file_row_number
      FROM read_parquet([${files.map(sqlString).join(', ')}], file_row_number = true)
      WHERE ${blockStoredColumn('latitude')} IS NOT NULL AND ${blockStoredColumn('longitude')} IS NOT NULL ${where}`
  return `
    WITH source AS (
      ${source}
    )
    SELECT
      CAST(t.tree_id AS VARCHAR) AS tree_id,
      CAST(t.city AS ${CITY_ENUM_TYPES.city}) AS city,
      CAST(t.data_source AS ${CITY_ENUM_TYPES.source}) AS data_source,
      CAST(t.submission_photo_url AS VARCHAR) AS submission_photo_url,
      CAST(t.display_name AS ${CITY_ENUM_TYPES.name}) AS display_name,
      -- True on a tree with a proper name or a significance blurb, null
      -- otherwise; the text is in the world's notable file, read on click.
      CAST(t.notable AS BOOLEAN) AS notable,
      CAST(t.plant_date AS DATE) AS plant_date,
      CAST(t.species AS ${CITY_ENUM_TYPES.species}) AS species,
      CAST(t.cultivar AS ${CITY_ENUM_TYPES.cultivar}) AS cultivar,
      CAST(t.crown_width_m AS DOUBLE) AS crown_width_m,
      CAST(t.predicted_crown_width_m AS FLOAT) AS predicted_crown_width_m,
      CAST(t.height_m AS FLOAT) AS height_m,
      CAST(t.predicted_height_m AS FLOAT) AS predicted_height_m,
      CAST(t.latitude AS DOUBLE) AS latitude,
      ${lng} AS longitude,
      CAST(t.diameter_at_breast_height AS DOUBLE) AS diameter_at_breast_height,
      COALESCE(CAST(t.diameter_at_breast_height AS DOUBLE), 3) AS dbh,
      -- A form outside the vocabulary (a drifted enrichment value) is 'default'
      -- rather than a cast error that fails the whole load.
      CAST(CASE lower(trim(CAST(t.tree_form AS VARCHAR)))
        ${TREE_FORMS.filter((form) => form !== 'default').map((form) => `WHEN '${form}' THEN '${form}'`).join('\n        ')}
        ELSE 'default'
      END AS ${CITY_ENUM_TYPES.form}) AS tree_form,
      ((${lng} * ${WEB_MERCATOR_MAX}) / 180.0) AS x_3857,
      (6378137.0 * ln(tan(pi() / 4.0 + radians(${clampedLat}) / 2.0))) AS y_3857,
      CAST(floor(((${lng} + 180.0) / 360.0) * ${n}) AS INTEGER) AS xtile_z${TILE_INDEX_ZOOM},
      CAST(floor((1.0 - ln(tan(radians(${clampedLat})) + 1.0 / cos(radians(${clampedLat}))) / pi()) / 2.0 * ${n}) AS INTEGER) AS ytile_z${TILE_INDEX_ZOOM},
      CAST(t.file_row_number AS UINTEGER) AS rn,
      ${seasonColumnsSql('CAST(t.tree_id AS VARCHAR)', 'CAST(t.latitude AS DOUBLE)')}
    FROM source t`
}

/**
 * The published schema, as the chat, the URL filters and the default map
 * query address it. A view costs nothing per row; the casts run only for
 * the columns a query actually reads.
 */
function treesViewSql(): string {
  return `CREATE VIEW ${TREES_VIEW} AS ${treesSelectSql(TREES_TABLE)}`
}

/**
 * The published schema over any relation of `trees_fast`'s shape. A read
 * scoped to the ground it is about (`scopeSql`) names this as a CTE called
 * `trees`, which a query's own `FROM trees` then resolves to: a filter
 * written against the published schema runs over a few blocks, not the world.
 */
export function treesSelectSql(from: string): string {
  return `
  SELECT
    tree_id,
    CAST(city AS VARCHAR) AS city,
    CAST(data_source AS VARCHAR) AS data_source,
    plant_date,
    CAST(species AS VARCHAR) AS species,
    CAST(cultivar AS VARCHAR) AS cultivar,
    crown_width_m,
    latitude,
    longitude,
    diameter_at_breast_height,
    submission_photo_url
  FROM ${from}`
}

/**
 * The tile index of a row at zoom `z`, from its stored z20 index. Every zoom
 * up to 20 is a right shift of the stored pair; beyond it the index is
 * recomputed from the row's mercator coordinates.
 */
export function tileIndexSql(alias: string, axis: 'x' | 'y', z: number): string {
  if (z <= TILE_INDEX_ZOOM) return `(${alias}.${axis}tile_z${TILE_INDEX_ZOOM} >> ${TILE_INDEX_ZOOM - z})`
  const span = `(${WEB_MERCATOR_WORLD} / pow(2, ${z}))`
  return axis === 'x'
    ? `CAST(floor(((${alias}.x_3857) + ${WEB_MERCATOR_MAX}) / ${span}) AS INTEGER)`
    : `CAST(floor((${WEB_MERCATOR_MAX} - (${alias}.y_3857)) / ${span}) AS INTEGER)`
}

/** The category colour of a tree form, as SQL over a `tree_form` expression. */
export function defaultColorSql(formExpr: string, colors: Record<string, string> = DEFAULT_CATEGORY_COLORS): string {
  const branches = TREE_FORMS.filter((form) => form !== 'default' && colors[form])
    .map((form) => `WHEN '${form}' THEN '${colors[form]}'`)
  return `CASE ${formExpr} ${branches.join(' ')} ELSE '${colors.default}' END`
}

/**
 * The trunk-diameter scheme: a colour per size band, grey where the diameter
 * is not recorded. Published diameters are inches. An expression over the
 * row, like the tree-form colours, so a tree paged in a minute from now is
 * coloured by the same rule; as a per-tree table it covered only the trees
 * held when it was built.
 */
export const DBH_COLORS = {
  unknown: '#9a9a9a',
  under6: '#c7e9b4',
  under12: '#7fcdbb',
  under24: '#41b6c4',
  over24: '#225ea8',
} as const

export function dbhColorSql(dbhExpr: string): string {
  return `CASE
    WHEN ${dbhExpr} IS NULL OR NOT isfinite(${dbhExpr}) OR ${dbhExpr} <= 0 THEN '${DBH_COLORS.unknown}'
    WHEN ${dbhExpr} < 6 THEN '${DBH_COLORS.under6}'
    WHEN ${dbhExpr} < 12 THEN '${DBH_COLORS.under12}'
    WHEN ${dbhExpr} < 24 THEN '${DBH_COLORS.under24}'
    ELSE '${DBH_COLORS.over24}' END`
}

/**
 * A tree id as the chat's published tables hold it: a 64-bit hash, not the
 * string. The chat's ids come from a whole city's file, not the cells held,
 * so a publish can hold every tree in the city: 11 MB for Boston's 1.4M as
 * hashes. Two ids sharing a hash among a city's 1.6M has odds near 1 in
 * 10^7, and would mark one extra tree.
 */
export function treeKeySql(expr: string): string {
  return `hash(CAST(${expr} AS VARCHAR))`
}

/** Which rule gives a tree its colour before any chat override. */
export type BaseColorScheme = 'form' | 'shade' | 'dbh'

/**
 * How a query reads a tree's display colour. The base colour is the tree-form
 * CASE; with the leaf-shade scheme on, one of the species' shades picked by
 * tree id (a two-shade species renders mixed) and grey where the species has
 * none; with the trunk scheme on, the diameter's band. With a chat override
 * active its table is joined and wins where it has a row. `join` goes after
 * the `trees_fast` alias in the FROM clause.
 *
 * `aggregated` is for the overview zooms, where rows are grid cells grouped
 * by colour: the species' first shade for every tree, so a two-shade species
 * does not split each cell in two (the hash split is a point-zoom effect).
 *
 * `shades` picks the palette the leaf shades are read from (ShadeTier): the
 * overview tiles' few merged colours, or the fine palette for the renderers
 * that draw any colour from one layer (the tree tiles, the desktop's dots,
 * the crowns).
 */
export function colorSql(
  alias: string, overrideActive: boolean, scheme: BaseColorScheme | boolean = 'form',
  { aggregated = false, shades = 'overview' as ShadeTier, season = null as { date: Date; near?: number | null } | SeasonCountsSql | null } = {},
): { join: string; expr: string } {
  const joins: string[] = []
  // The scheme was a `shadeActive` flag before the trunk scheme became one.
  const baseScheme: BaseColorScheme = scheme === true ? 'shade' : scheme === false ? 'form' : scheme
  let base = defaultColorSql(`${alias}.tree_form`)
  if (baseScheme === 'shade') {
    joins.push(`LEFT JOIN ${SHADE_TABLES[shades]} __ss ON CAST(${alias}.species AS VARCHAR) = __ss.species`)
    // The day whose season picks each tree's phase (lib/foliageSeason), today's unless given; `near` the camera's latitude.
    const counts = season && 'coloured' in season ? season : seasonCountsSql(seasonTable(season?.date ?? new Date()), `${alias}.season_row`, season?.near ?? null)
    base = `COALESCE(${seasonShadeSql(alias, '__ss', counts, aggregated)}, '${UNKNOWN_SHADE_COLOR}')`
  } else if (baseScheme === 'dbh') {
    base = dbhColorSql(`${alias}.diameter_at_breast_height`)
  }
  if (!overrideActive) return { join: joins.join('\n  '), expr: base }
  joins.push(`LEFT JOIN ${COLOR_OVERRIDE_TABLE} __co ON ${treeKeySql(`${alias}.tree_id`)} = __co.tree_key`)
  return { join: joins.join('\n  '), expr: `COALESCE(__co.display_color, ${base})` }
}

/**
 * The chat's standing rule (useChat.ts publish_results): SQL over `trees`
 * returning the tree_id of each tree it matches and, when it colours,
 * an override_color. It is compiled against models/map_trees.preql, whose one
 * tree datasource is the `trees` view, so it reads no city's file.
 *
 * The worker asks it of each cell as the cell loads and keeps the answers in
 * the two tables the readers already join (the filter's ids and
 * COLOR_OVERRIDE_TABLE), keyed by tree id. So the rule follows the camera:
 * a cell loaded in the next city is filtered and coloured like the first,
 * and a tile or a chunk read costs what a published id list always did.
 *
 * `trees` inside the rule is the CTE here, not the view over every cell
 * held: the rule runs over `scope` alone.
 */
export const TREE_RULE_STAGE_TABLE = '__tree_rule_stage'

/** One row per tree of `scope` the rule matches: its key and, with `color`, its colour. */
export function treeRuleRowsSql(ruleSql: string, scope: string, color: boolean): string {
  return `WITH ${TREES_VIEW} AS (${treesSelectSql(scope)}
)
SELECT ${treeKeySql('tree_id')} AS tree_key,
  ${color ? 'any_value(CAST(override_color AS VARCHAR))' : 'CAST(NULL AS VARCHAR)'} AS display_color
FROM (
${ruleSql.trim().replace(/;+$/, '')}
) __rule
WHERE tree_id IS NOT NULL
GROUP BY 1`
}

/** The rule's two tables, empty. Replacing them is one statement each, so a reader never finds one missing. */
export function treeRuleTablesSql(filterTable: string): string[] {
  return [
    `CREATE OR REPLACE TEMP TABLE ${filterTable} (tree_key UBIGINT)`,
    `CREATE OR REPLACE TEMP TABLE ${COLOR_OVERRIDE_TABLE} (tree_key UBIGINT, display_color VARCHAR)`,
  ]
}

/**
 * Ask the rule of `scope` and add its answers: `stage` first, then the rows
 * the tables do not already hold (a cell dropped and loaded again must not
 * list a tree twice: the readers join on the key), then `drop`. The stage
 * is left for the caller to read the colours it met (`colors`).
 */
export function treeRuleApplySql(ruleSql: string, scope: string, color: boolean, filterTable: string): { stage: string; add: string[]; colors: string; drop: string } {
  const fresh = (table: string) => `FROM ${TREE_RULE_STAGE_TABLE} s ANTI JOIN ${table} held USING (tree_key)`
  return {
    stage: `CREATE OR REPLACE TEMP TABLE ${TREE_RULE_STAGE_TABLE} AS ${treeRuleRowsSql(ruleSql, scope, color)}`,
    add: [
      `INSERT INTO ${filterTable} SELECT s.tree_key ${fresh(filterTable)}`,
      ...(color ? [`INSERT INTO ${COLOR_OVERRIDE_TABLE} SELECT s.tree_key, s.display_color ${fresh(COLOR_OVERRIDE_TABLE)} WHERE s.display_color IS NOT NULL`] : []),
    ],
    colors: `SELECT DISTINCT display_color FROM ${TREE_RULE_STAGE_TABLE} WHERE display_color IS NOT NULL`,
    drop: `DROP TABLE IF EXISTS ${TREE_RULE_STAGE_TABLE}`,
  }
}

/** Drop the answers for the trees of `scope`: its cells are about to be dropped. */
export function treeRuleForgetSql(scope: string, filterTable: string): string[] {
  return [filterTable, COLOR_OVERRIDE_TABLE].map((table) =>
    `DELETE FROM ${table} WHERE tree_key IN (SELECT ${treeKeySql('tree_id')} FROM ${scope} gone)`)
}

/** The `#rrggbb` literals in a rule's text: the colours a CASE can answer with, known before any row is read. */
export function hexLiterals(sql: string): string[] {
  return [...new Set([...sql.matchAll(/'(#[0-9a-fA-F]{6})'/g)].map((match) => match[1]))]
}
