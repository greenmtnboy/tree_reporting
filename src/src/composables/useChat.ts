import { ref, computed } from 'vue'
import type { ChatMessage as LibChatMessage } from '@trilogy-data/trilogy-studio-components/llm'
import type { ChatMessage } from '../types'
import { attachToolOutputs, toToolCallRecords } from '../lib/chatToolRecords'
import {
  buildCustomTrilogyPrompt,
  runToolLoop,
} from '@trilogy-data/trilogy-studio-components/llm'
import type {
  LLMAdapter,
  MessagePersistence,
  ToolExecutorFactory,
  ExecutionStateUpdater,
} from '@trilogy-data/trilogy-studio-components/llm'
import { useDuckDB } from './useDuckDB'
import { useFlyTo } from './useFlyTo'
import { useLandmarkData } from './useLandmarkData'
import { useMapData, CITY_CONFIG } from './useMapData'
import type { CityCode } from './useMapData'
import { ALL_MODEL_SOURCES } from '../trilogyModels'
import { MAP_CHAT_IMPORTS, MAP_RULE_IMPORTS, MAP_RULE_TREE_CONCEPTS } from './chatModelImports'
import { useTrilogyRuntime } from './useTrilogyRuntime'
import { router } from '../router'
import {
  PROVIDER_DEFAULT_MODELS as CHAT_PROVIDER_DEFAULT_MODELS,
  resolveAppScreen as resolveRouteScreen,
  toolsForScreen as selectToolsForScreen,
} from './chatToolConfig'
import {
  createSafeToolExecutor as wrapSafeToolExecutor,
  describeToolError as describeToolErrorHelper,
  safeJsonStringify as safeJsonStringifyHelper,
  toJsonSafeRows as toJsonSafeRowsHelper,
} from './chatToolExecution'
import { applySqlParameters, type SqlParameterMap } from './sqlParameters'
import { BOUNDS_HELP, queryBounds, ruleBlocker, unboundedQueryError } from '../lib/chatQueryScope'
import { useSummaryFilters, SUMMARY_FILTER_FIELDS, type SummaryFilterField } from './useSummaryFilters'
import { useSummaryDashboardExecution } from './useSummaryDashboardExecution'
import {
  SUMMARY_CHARTS,
  SUMMARY_DASHBOARD_IMPORTS,
  SUMMARY_KPI_CHARTS,
  getSummaryBaseFilters,
  readSummaryRouteCity,
} from './summaryDashboardConfig'
import {
  SPECIES_DASHBOARD_IMPORTS,
  extractGenusFromSpecies,
  getSpeciesViewBaseFilters,
  readSpeciesRouteCity,
} from './speciesDashboardConfig'

const API_KEY_STORAGE = 'sf_trees_api_key'
const API_TYPE_STORAGE = 'sf_trees_provider_type'
const MAX_LOOPS = 10
const LLM_CONNECTION = 'sf-trees'

const SUMMARY_INSPECTABLE_CHARTS = [...SUMMARY_KPI_CHARTS, ...SUMMARY_CHARTS]

const _today = new Date().toLocaleDateString('en-US', {
  year: 'numeric',
  month: 'long',
  day: 'numeric',
})

const _monthNumber = new Date().getMonth() + 1
// bloom_months is the northern calendar: south of the equator this month is the one six months on.
const _southernMonthNumber = ((_monthNumber + 5) % 12) + 1

const _cityNames = Object.values(CITY_CONFIG).map((c) => c.name).join(', ')

/**
 * The species dimension as `tree_enrichment.preql` declares it, shared by the
 * map and summary prompts. The map prompt used to carry its own copy, written
 * against an earlier enrichment table: `bloom_season`, `native_status`,
 * `mature_height_ft`, `lifespan_years` and the `species :: common name`
 * convention none of which exist any more. The chat benchmark found it by
 * "Show me trees in bloom right now!" failing ten rounds out of ten -- the
 * model asked for a concept that was not there, then guessed at array idioms.
 */
const ENRICHMENT_CONCEPTS = `- genus (string) / family (string)
- common_names (string) - comma-separated, most familiar first
- description (string)
- is_evergreen (bool)
- mature_height_min_ft / mature_height_max_ft (float)
- canopy_spread_min_ft / canopy_spread_max_ft (float)
- growth_rate (string) - slow | moderate | fast
- lifespan_min_years / lifespan_max_years (int)
- drought_tolerance (string) - low | moderate | high
- water_needs (string) - low | moderate | high
- sun_exposure (list of full_sun | partial_shade | shade)
- bloom_months (list of month numbers 1-12 in which the species flowers, in the Northern Hemisphere calendar). Test membership with N in bloom_months: trees in bloom this month are WHERE ${_monthNumber} in bloom_months in a city north of the equator, and WHERE ${_southernMonthNumber} in bloom_months in one south of it (latitude < 0), where every bloom month falls six months later. When you report a southern city's bloom months, shift each by six. There is no season concept.
- wildlife_value (string) - low | moderate | high
- fire_risk (string) - low | moderate | high
- tree_form (string) - broadleaf | conifer | palm | columnar | ornamental | spreading | weeping | multi_trunk | shrub | default
- usda_zone_min / usda_zone_max (int)
- native_ecoregions (list of ecoregion ids where the species is native)
- foliage_colors (list of CSS hex strings) - the species' growing-season leaf shade(s), most common first; sparse coverage
- fall_foliage_colors (list of CSS hex strings) - autumn leaf shade(s); empty for an evergreen
- trunk_color (string) - mature bark shade as CSS hex`

function buildSystemPromptForCity(city: CityCode, userLoc?: { lat: number; lng: number } | null): string {
  const cityName = CITY_CONFIG[city].name
  const userLocStr = userLoc
    ? `\nUSER LOCATION: The user's precise device location is lat ${userLoc.lat.toFixed(5)}, lng ${userLoc.lng.toFixed(5)}. When asked about "trees near me" or nearby trees, use a bounding box: WHERE latitude BETWEEN ${(userLoc.lat - 0.009).toFixed(5)} AND ${(userLoc.lat + 0.009).toFixed(5)} AND longitude BETWEEN ${(userLoc.lng - 0.011).toFixed(5)} AND ${(userLoc.lng + 0.011).toFixed(5)} (≈ 1 km radius). Adjust the range based on context.`
    : ''
  return buildCustomTrilogyPrompt(
    ({ rulesInput, aggFunctions, functions, datatypes }) => `You are an assistant for the Tree Explorer map application. You help users explore cities' urban forest datasets of 100k+ trees and visualize the results. A default map is loaded with coloring by tree form. Cities supported include ${_cityNames}.${userLocStr}

ACTIVE CITY: ${cityName} (city code: ${city}): the city under the map's camera. The map is one world of trees and the user can pan or fly into any other city, so "here" means ${cityName} unless they say otherwise.

You have access to tools for querying the tree dataset, displaying query results on the map, navigating the map camera, and looking up landmarks for the active city.

When users ask about trees, write Trilogy SELECT queries using the available concepts. When they want to visualize results on the map, use publish_results with a query that returns tree_id values and optional color map. The website and map are dark themed, so color appropriately. When they mention locations, use lookup_landmark to find coordinates, then navigate there.

SCOPING QUERIES:
- run_query reads the published inventories, so it must be bounded or it is rejected. ${BOUNDS_HELP} Use city = '${city}' unless the user asks about another city or a place.
- publish_results takes a per-tree rule: SELECT tree_id WHERE <conditions on the tree and its species>, with no ORDER BY, LIMIT or aggregate. The map applies the rule to every tile of trees it loads, so "show only oaks" keeps showing only oaks when the user moves to another city. Do not add a city filter to a rule unless the user wants only that city's trees. A rule can use: tree_id, city, species, cultivar, plant_date, crown_width_m, latitude, longitude, diameter_at_breast_height and the species-level enrichment concepts.
- A publish_results query that ranks, limits or aggregates ("the 50 largest trees") cannot be applied tile by tile. It is run once and must be bounded the same way as run_query, or it is rejected.
- clear_published_results removes the published filter and colours.

AVAILABLE CONCEPTS:
- tree_id (string) — unique identifier
- plant_date (date) — date planted; not known for all trees.
- species (string) — scientific name, e.g. "Platanus x hispanica"; common names live in common_names
- latitude (float) — geographic latitude
- longitude (float) — geographic longitude
- diameter_at_breast_height (float) — trunk diameter in inches

SPECIES-LEVEL ENRICHMENT CONCEPTS:
${ENRICHMENT_CONCEPTS}

LANDMARK CONCEPTS (every city's designated landmarks, for run_query; a query reads either trees or landmarks, not both):
- landmark.landmark_id (string) — unique identifier
- landmark.name (string) — the landmark's name
- landmark.city (string) — city code; bound a landmark query with WHERE landmark.city = '${city}'
- landmark.latitude / landmark.longitude (float) — the landmark's centre

TRILOGY SYNTAX RULES:
${rulesInput}

AGGREGATE FUNCTIONS: ${aggFunctions.join(', ')}

COMMON FUNCTIONS: ${functions.join(', ')}

VALID DATA TYPES: ${datatypes.join(', ')}

IMPORTANT GUIDELINES:
1. Use a reasonable LIMIT (e.g., 100–500) for exploratory run_query calls. For publish_results, do not add a LIMIT unless the user explicitly asks for a capped subset: a LIMIT turns a rule that follows the map into a one-off bounded answer.
2. For publish_results, include tree_id in the SELECT. To color trees, also SELECT override_color (a hex string) computed inline: SELECT tree_id, case when diameter_at_breast_height >= 20 then '#FF69B4' else '#4169E1' end as override_color WHERE ... All color logic must live in Trilogy — do not use color_field or color_mapping. Provide color_labels to label the legend: {"#FF69B4": "DBH ≥ 20", "#4169E1": "DBH < 20"}.
3. If a query fails, explain the error and try a corrected version.
4. Always finish by calling return_to_user with your complete response. Never return a plain text reply — use return_to_user to signal you are done.

Be concise and helpful. When showing query results, format them nicely.

Today's date: ${_today}`,
  )
}

function buildSummarySystemPrompt(city: CityCode, summaryFilterState: string): string {
  const cityName = CITY_CONFIG[city].name
  return buildCustomTrilogyPrompt(
    ({ rulesInput, aggFunctions, functions, datatypes }) => `You are an assistant for the Tree Explorer analytics page. You help users explore city tree datasets through summary charts and direct data questions. Cities supported include ${_cityNames}.

ACTIVE SCREEN: Analytics summary.
ACTIVE CITY: ${cityName} (city code: ${city}). All queries must filter with WHERE city = '${city}' unless the user explicitly asks about another city.
ACTIVE ANALYTICS FILTERS: ${summaryFilterState}.

You have access to tools for querying the tree dataset, inspecting the active analytics dashboard, and updating the analytics dashboard filters. Use set_summary_filters when the user wants the charts narrowed, focused, or cleared. Use inspect_summary_dashboard when you need to see the current summary chart queries or results. Available analytics filter fields are tree_form, species, native_locality_bucket, hardiness_fit_bucket, water_resilience_bucket, sun_exposure_label, lifespan_bucket, growth_rate, wildlife_value, and fire_risk.

AVAILABLE CONCEPTS:
- tree_id (string) - unique identifier
- plant_date (date) - date planted; not known for all trees.
- species (string) - scientific name, e.g. "Platanus x hispanica"; common names live in common_names
- latitude (float) - geographic latitude
- longitude (float) - geographic longitude
- diameter_at_breast_height (float) - trunk diameter in inches

SUMMARY ANALYTICS CONCEPTS:
- native_locality_bucket (string) - Local native | Non-local native | Introduced
- hardiness_fit_bucket (string) - Well within zone | Edge of tolerance | Outside zone | Unknown
- water_resilience_bucket (string) - High water / low drought tolerance | Low water / high drought tolerance | Moderate / mixed | Unknown
- sun_exposure_label (string) - Full sun | Partial shade | Shade
- lifespan_bucket (string) - Short-lived (<50y) | Medium-lived (50-149y) | Long-lived (150+y) | Unknown
- dominance_rank (int) - the species' rank by tree count within the active filters, 1 = most common
- cumulative_tree_share_pct (float) - the share of all trees held by the species ranked 1 through dominance_rank, so at dominance_rank = 5 it is the top-5 share. Both are precomputed: never rebuild them from count(tree_id). The Top 5 Share KPI is exactly: SELECT --species, --dominance_rank, cumulative_tree_share_pct as top_5_species_share_pct HAVING dominance_rank = 5;

SPECIES-LEVEL ENRICHMENT CONCEPTS:
${ENRICHMENT_CONCEPTS}

TRILOGY SYNTAX RULES:
${rulesInput}

AGGREGATE FUNCTIONS: ${aggFunctions.join(', ')}

COMMON FUNCTIONS: ${functions.join(', ')}

VALID DATA TYPES: ${datatypes.join(', ')}

IMPORTANT GUIDELINES:
1. Use a reasonable LIMIT (e.g., 100-500) for exploratory run_query calls.
2. A field used in ORDER BY or HAVING must appear in the SELECT; prefix it with -- to keep it out of the output (SELECT species, cumulative_tree_share_pct, --dominance_rank ORDER BY dominance_rank ASC). There are no subqueries: write one SELECT over the concepts above.
3. Use set_summary_filters for requests like "filter to local native trees", "show broadleaf species only", "show only trees outside the hardiness zone", or "clear the filters".
4. If a query fails, explain the error and try a corrected version.
5. Always finish by calling return_to_user with your complete response. Never return a plain text reply - use return_to_user to signal you are done.

Be concise and helpful. When showing query results, format them nicely.

Today's date: ${_today}`,
  )
}

function buildSpeciesSystemPrompt() {
  const state = getActiveSpeciesState()
  const cityName = state.city ? CITY_CONFIG[state.city].name : 'All cities'
  const scopeSummary = [
    `city: ${cityName}${state.city ? ` (${state.city})` : ''}`,
    `genus: ${state.genus ?? 'none'}`,
    `species: ${state.species ?? 'none'}`,
  ].join(' | ')

  return buildCustomTrilogyPrompt(
    ({ rulesInput, aggFunctions, functions, datatypes }) => `You are an assistant for the Tree Explorer species page. You help users explore the taxonomy-first species dashboard, which starts with a genus and can optionally narrow to a specific species, hybrid, or varietal.

ACTIVE SCREEN: Species explorer.
ACTIVE VIEW SCOPE: ${scopeSummary}.
ACTIVE BASE FILTERS: ${state.baseFilters.length ? state.baseFilters.join(' AND ') : 'none'}.

You have access to tools for querying the tree dataset inside the current species-view scope, inspecting the active species explorer state, and updating the genus/species selectors. Use set_species_filters when the user wants to change the explorer selection. Use inspect_species_view when you need to confirm the current genus/species scope before answering.

AVAILABLE CONCEPTS:
- tree_id (string) - unique identifier
- species (string) - full scientific name
- city (string) - city code
- latitude / longitude (float)
- plant_date (date)
- diameter_at_breast_height (float)
- common_names (string)
- description (string)
- tree_form (string)
- growth_rate (string)
- wildlife_value (string)
- fire_risk (string)
- drought_tolerance (string)
- water_needs (string)
- native_locality_bucket (string)
- hardiness_fit_bucket (string)
- water_resilience_bucket (string)
- lifespan_bucket (string)

TRILOGY SYNTAX RULES:
${rulesInput}

AGGREGATE FUNCTIONS: ${aggFunctions.join(', ')}

COMMON FUNCTIONS: ${functions.join(', ')}

VALID DATA TYPES: ${datatypes.join(', ')}

IMPORTANT GUIDELINES:
1. run_query already applies the active city/genus/species scope automatically unless the user changes the selectors first with set_species_filters.
2. Use set_species_filters for requests like "show Acer", "switch to Quercus rubra", "clear the species filter", or "reset the explorer".
3. If a query fails, explain the error and try a corrected version.
4. Always finish by calling return_to_user with your complete response. Never return a plain text reply - use return_to_user to signal you are done.

Be concise and helpful. When showing query results, format them clearly.

Today's date: ${_today}`,
  )
}

function getActiveSummaryCity(selectedCity: CityCode): CityCode {
  return readSummaryRouteCity(router.currentRoute.value.query.city) ?? selectedCity
}

function readRouteText(value: unknown): string | null {
  const normalized = Array.isArray(value) ? value[0] : value
  return typeof normalized === 'string' && normalized.length > 0 ? normalized : null
}

function getActiveSpeciesState() {
  const route = router.currentRoute.value
  const city = readSpeciesRouteCity(route.query.city)
  const species = readRouteText(route.query.species)
  const genus = readRouteText(route.query.genus) ?? extractGenusFromSpecies(species)
  return {
    city,
    genus,
    species,
    baseFilters: getSpeciesViewBaseFilters(city, genus, species),
  }
}

function getSummaryChartDefinitions(chartIds?: string[]) {
  if (!chartIds?.length) {
    return SUMMARY_INSPECTABLE_CHARTS
  }
  const requested = new Set(chartIds)
  return SUMMARY_INSPECTABLE_CHARTS.filter((chart) => requested.has(chart.id))
}

function serializeDashboardRows(result: { toJSON: () => unknown }, rowLimit: number) {
  const serialized = result.toJSON() as {
    data?: Array<Record<string, unknown>>
    headers?: Record<string, unknown>
  }
  const rows = Array.isArray(serialized.data) ? serialized.data.slice(0, rowLimit) : []
  return {
    columns: Object.keys(serialized.headers ?? {}),
    rows: toJsonSafeRowsHelper(rows),
    totalRows: Array.isArray(serialized.data) ? serialized.data.length : 0,
  }
}

async function executeSummaryRunQuery(
  query: string,
  selectedCity: CityCode,
  initializeSummaryDashboard: () => Promise<void>,
  summaryConnectionId: string,
  summaryQueryExecutionService: ReturnType<typeof useSummaryDashboardExecution>['queryExecutionService'],
  crossFilters: ReturnType<typeof useSummaryFilters>['crossFilters'],
) {
  console.debug('[useChat] summary run_query start', { city: selectedCity })
  await initializeSummaryDashboard()

  const activeCity = getActiveSummaryCity(selectedCity)
  const baseFilters = getSummaryBaseFilters(activeCity)
  const extraFilters = crossFilters.getSqlFiltersFor('assistant-run-query', baseFilters)
  const crossFilterParams = crossFilters.getSqlParametersFor('assistant-run-query')

  console.debug('[useChat] summary run_query execute', {
    city: activeCity,
    extraFilters,
  })

  const { resultPromise } = await summaryQueryExecutionService.executeQueriesBatch(
    summaryConnectionId,
    [{ label: 'assistant-run-query', query, extra_filters: extraFilters, parameters: crossFilterParams }],
    'trilogy',
    SUMMARY_DASHBOARD_IMPORTS.map((imp) => ({ name: imp.name, alias: imp.alias })),
  )

  const batchResult = await resultPromise
  const result = batchResult.results[0]

  console.debug('[useChat] summary run_query result', {
    success: Boolean(result?.success),
    hasSql: Boolean(result?.generatedSql),
  })

  if (!result?.success) {
    return {
      success: false,
      error:
        result?.error ||
        safeJsonStringifyHelper({
          message: 'Summary query failed without an explicit error.',
          batchSuccess: batchResult.success,
          activeFilters: extraFilters,
          result: result ?? null,
        }),
    }
  }

  if (!result.results) {
    return {
      success: false,
      error: safeJsonStringifyHelper({
        message: 'Summary query failed before returning a result payload.',
        batchSuccess: batchResult.success,
        activeFilters: extraFilters,
        result: {
          success: result.success,
          error: result.error ?? null,
          generatedSql: result.generatedSql ?? '',
          executionTime: result.executionTime,
          resultSize: result.resultSize,
          columnCount: result.columnCount,
        },
      }),
    }
  }

  return {
    success: true,
    message: safeJsonStringifyHelper({
      ...serializeDashboardRows(result.results, 100),
      generatedSql: result.generatedSql ?? '',
      activeFilters: extraFilters,
    }),
  }
}

async function executeSpeciesRunQuery(
  query: string,
  initializeSummaryDashboard: () => Promise<void>,
  setSummaryDashboardContext: ReturnType<typeof useSummaryDashboardExecution>['setDashboardContext'],
  summaryConnectionId: string,
  summaryQueryExecutionService: ReturnType<typeof useSummaryDashboardExecution>['queryExecutionService'],
) {
  await initializeSummaryDashboard()

  const activeState = getActiveSpeciesState()
  setSummaryDashboardContext(activeState.city)

  const { resultPromise } = await summaryQueryExecutionService.executeQueriesBatch(
    summaryConnectionId,
    [{ label: 'assistant-species-run-query', query, extra_filters: activeState.baseFilters }],
    'trilogy',
    SPECIES_DASHBOARD_IMPORTS.map((imp) => ({ name: imp.name, alias: imp.alias })),
  )

  const batchResult = await resultPromise
  const result = batchResult.results[0]

  if (!result?.success) {
    return {
      success: false,
      error:
        result?.error ||
        safeJsonStringifyHelper({
          message: 'Species query failed without an explicit error.',
          batchSuccess: batchResult.success,
          activeFilters: activeState.baseFilters,
          result: result ?? null,
        }),
    }
  }

  if (!result.results) {
    return {
      success: false,
      error: safeJsonStringifyHelper({
        message: 'Species query failed before returning a result payload.',
        batchSuccess: batchResult.success,
        activeFilters: activeState.baseFilters,
        result: {
          success: result.success,
          error: result.error ?? null,
          generatedSql: result.generatedSql ?? '',
          executionTime: result.executionTime,
          resultSize: result.resultSize,
          columnCount: result.columnCount,
        },
      }),
    }
  }

  return {
    success: true,
    message: safeJsonStringifyHelper({
      ...serializeDashboardRows(result.results, 100),
      generatedSql: result.generatedSql ?? '',
      activeFilters: activeState.baseFilters,
      city: activeState.city,
      genus: activeState.genus,
      species: activeState.species,
    }),
  }
}

// Module-level state (singleton)
const messages = ref<ChatMessage[]>([])
// LLM history in the lib's ChatMessage format — persists across sendMessage calls for multi-turn context
const llmHistory: LibChatMessage[] = []
const isLoading = ref(false)
const providerType = ref(localStorage.getItem(API_TYPE_STORAGE) || '')
const apiKey = ref(localStorage.getItem(API_KEY_STORAGE) || '')
const pendingNavigationTimers: number[] = []

function cancelPendingNavigationTimers() {
  while (pendingNavigationTimers.length > 0) {
    const timerId = pendingNavigationTimers.pop()
    if (timerId != null) {
      window.clearTimeout(timerId)
    }
  }
}

export function useChat() {
  const { query: duckQuery } = useDuckDB()
  const { flyTo } = useFlyTo()
  const { landmarks } = useLandmarkData()
  const { selectedCity, userLocation, publishMapTreeIdFilterSql, publishMapTreeRule, clearMapTreeIdFilter, publishColorOverride } = useMapData()
  const { crossFilters, applyValuesForField, clearFields, summaryFilterPromptState } = useSummaryFilters()
  const {
    initialize: initializeSummaryDashboard,
    connectionId: summaryConnectionId,
    queryExecutionService: summaryQueryExecutionService,
    setDashboardContext: setSummaryDashboardContext,
  } = useSummaryDashboardExecution()
  const trilogy = useTrilogyRuntime()

  /** If (lat, lng) is closer to a different city than the current one, switch to it. */
  function detectAndSwitchCity(lat: number, lng: number): void {
    const R = 6371
    const haversineKm = (lat1: number, lng1: number, lat2: number, lng2: number) => {
      const dLat = ((lat2 - lat1) * Math.PI) / 180
      const dLng = ((lng2 - lng1) * Math.PI) / 180
      const a =
        Math.sin(dLat / 2) ** 2 +
        Math.cos((lat1 * Math.PI) / 180) * Math.cos((lat2 * Math.PI) / 180) * Math.sin(dLng / 2) ** 2
      return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a))
    }
    let closest = selectedCity.value
    let minDist = Infinity
    for (const [code, cfg] of Object.entries(CITY_CONFIG) as [CityCode, (typeof CITY_CONFIG)[CityCode]][]) {
      const dist = haversineKm(lat, lng, cfg.center[1], cfg.center[0])
      if (dist < minDist) { minDist = dist; closest = code }
    }
    if (closest !== selectedCity.value) {
      const route = router.currentRoute.value
      void router.replace({ query: { ...route.query, city: closest } })
    }
  }

  // Create or update the LLM connection based on current providerType/apiKey
  async function ensureConnection() {
    const existing = trilogy.llmConnectionStore.connections[LLM_CONNECTION]
    const model = CHAT_PROVIDER_DEFAULT_MODELS[providerType.value] || ''

    if (!existing) {
      await trilogy.llmConnectionStore.newConnection(LLM_CONNECTION, providerType.value, {
        apiKey: apiKey.value,
        model,
        saveCredential: false,
      })
    } else if (existing.type !== providerType.value) {
      // Provider type changed — remove old and create fresh
      delete trilogy.llmConnectionStore.connections[LLM_CONNECTION]
      await trilogy.llmConnectionStore.newConnection(LLM_CONNECTION, providerType.value, {
        apiKey: apiKey.value,
        model,
        saveCredential: false,
      })
    } else {
      // Same type, refresh the key and normalize the default model for app-managed connections.
      existing.setApiKey(apiKey.value)
      if (model) {
        existing.setModel(model)
      }
    }
  }

  async function compilePreQL(
    query: string,
    imports: Array<{ name: string; alias: string }> = MAP_CHAT_IMPORTS,
  ): Promise<{ sql: string; parameters: SqlParameterMap | null }> {
    const response = await trilogy.resolver.resolve_query(
      query,
      'duckdb',
      'preql',
      ALL_MODEL_SOURCES,
      imports,
    )
    if (response.data.error) {
      throw new Error(`Trilogy compile error: ${response.data.error}`)
    }
    const parameters =
      response.data.parameters && Object.keys(response.data.parameters).length > 0
        ? response.data.parameters as SqlParameterMap
        : null
    return {
      sql: response.data.generated_sql,
      parameters,
    }
  }

  function setConnection(type: string, key: string) {
    providerType.value = type
    apiKey.value = key
    localStorage.setItem(API_TYPE_STORAGE, type)
    localStorage.setItem(API_KEY_STORAGE, key)
    // Remove existing connection so ensureConnection recreates it with new settings
    if (trilogy.llmConnectionStore.connections[LLM_CONNECTION]) {
      delete trilogy.llmConnectionStore.connections[LLM_CONNECTION]
    }
  }

  function deleteConnection() {
    providerType.value = ''
    apiKey.value = ''
    localStorage.removeItem(API_TYPE_STORAGE)
    localStorage.removeItem(API_KEY_STORAGE)
    if (trilogy.llmConnectionStore.connections[LLM_CONNECTION]) {
      delete trilogy.llmConnectionStore.connections[LLM_CONNECTION]
    }
    messages.value = []
    llmHistory.length = 0
    cancelPendingNavigationTimers()
  }

  /**
   * Publish a per-tree rule: compiled against the map's own rows
   * (MAP_RULE_IMPORTS), counted over the trees held now so a runtime error
   * comes back for the agent to fix, then handed to the map, whose worker
   * asks it of every cell it loads from here on.
   */
  async function publishTreeRule(
    query: string,
    colorLabels: Record<string, string> | null,
  ): Promise<{ success: boolean; message?: string; error?: string }> {
    let compiled: { sql: string; parameters: SqlParameterMap | null }
    try {
      compiled = await compilePreQL(query, MAP_RULE_IMPORTS)
    } catch (error) {
      return {
        success: false,
        error: `${describeToolErrorHelper(error)} A per-tree rule can use only the columns the map's tiles carry (${MAP_RULE_TREE_CONCEPTS.join(', ')}) and the species-level enrichment concepts.`,
      }
    }
    const sql = applySqlParameters(compiled.sql, compiled.parameters).trim().replace(/;+$/, '')
    const { columns } = await duckQuery(`SELECT * FROM (${sql}) AS __probe LIMIT 0`)
    if (!columns.includes('tree_id')) {
      return { success: false, error: 'publish_results was not run: the query must SELECT tree_id.' }
    }
    const hasColor = columns.includes('override_color')
    const { rows } = await duckQuery(`
SELECT
  COUNT(tree_id) AS cnt${hasColor ? `,
  COUNT(CAST(override_color AS VARCHAR)) AS colored` : ''},
  (SELECT COUNT(*) FROM trees) AS held
FROM (
${sql}
) AS __rule_count`)
    const count = Number(rows[0]?.cnt ?? 0)
    const held = Number(rows[0]?.held ?? 0)

    publishMapTreeRule(sql, hasColor, hasColor ? colorLabels : null)
    const colorNote = hasColor ? ' with per-tree coloring' : ''
    const legendNote =
      hasColor && !colorLabels ? ' Warning: no color_labels provided so the legend will be empty.' : ''
    const emptyNote =
      count > 0
        ? ''
        : ' None of the trees loaded here match, so the map is empty until the user moves somewhere that has matches; if that is not what was asked for, fix the query or call clear_published_results.'
    return {
      success: true,
      message: `Published as a rule${colorNote}: the map applies it to every tile of trees it loads, so it follows the user to other places and cities. ${count} of the ${held} trees loaded around the camera match.${emptyNote}${legendNote}`,
    }
  }

  async function executeTool(
    name: string,
    input: Record<string, any>,
  ): Promise<{ success: boolean; message?: string; error?: string }> {
    try {
      switch (name) {
        case 'run_query': {
          const { query } = input as { query: string }
          const screen = resolveRouteScreen(router.currentRoute.value)
          if (screen === 'summary') {
            return executeSummaryRunQuery(
              query,
              selectedCity.value,
              initializeSummaryDashboard,
              summaryConnectionId,
              summaryQueryExecutionService,
              crossFilters,
            )
          }
          if (screen === 'species') {
            return executeSpeciesRunQuery(
              query,
              initializeSummaryDashboard,
              setSummaryDashboardContext,
              summaryConnectionId,
              summaryQueryExecutionService,
            )
          }
          // The map holds the ground under the camera, not a city: a read of
          // the published files has to say which ground it is about.
          if (!queryBounds(query)) return { success: false, error: unboundedQueryError('run_query') }
          const compiled = await compilePreQL(query)
          const sql = applySqlParameters(compiled.sql, compiled.parameters)
          // The query reads the whole city's file, not the phone's window;
          // the worker keeps the first 100 rows and only counts the rest.
          const { columns, rows, totalRows } = await duckQuery(sql, { maxRows: 100 })
          return {
            success: true,
            message: safeJsonStringifyHelper({
              columns,
              rows: toJsonSafeRowsHelper(rows),
              totalRows,
            }),
          }
        }
        case 'publish_results': {
          const { query, color_labels: rawColorLabels } = input as {
            query: string
            color_labels?: Array<{ color: string; label: string }>
          }

          // --- color_labels validation & debug ---
          console.log('[publish_results] color_labels received:', rawColorLabels)
          // Normalize to Record<string, string> with canonical #RRGGBB keys.
          // We match loosely on the last 6 hex chars so minor agent formatting quirks (e.g. missing #) still work.
          const HEX_TAIL = /([0-9a-fA-F]{6})$/i
          let normalizedColorLabels: Record<string, string> | null = null
          if (rawColorLabels !== undefined) {
            if (!Array.isArray(rawColorLabels)) {
              console.warn('[publish_results] color_labels is not an array:', rawColorLabels)
              return {
                success: false,
                error: 'color_labels must be an array of {color, label} objects, e.g. [{"color": "#FF69B4", "label": "Big trees"}].',
              }
            }
            const malformed: string[] = []
            const built: Record<string, string> = {}
            for (const entry of rawColorLabels) {
              const m = typeof entry.color === 'string' ? entry.color.match(HEX_TAIL) : null
              const label = typeof entry.label === 'string' ? entry.label.trim() : ''
              if (!m) {
                malformed.push(`"${entry.color}" has no valid 6-digit hex tail`)
              } else if (!label) {
                malformed.push(`entry for "${entry.color}" has an empty label`)
              } else {
                built['#' + m[1].toUpperCase()] = label
              }
            }
            if (malformed.length > 0) {
              console.warn('[publish_results] color_labels malformed entries:', malformed)
              return {
                success: false,
                error: `color_labels has malformed entries — legend will not render correctly. Issues: ${malformed.join('; ')}. Each entry must be {color: "#RRGGBB", label: "some text"}.`,
              }
            }
            normalizedColorLabels = built
            console.log(
              '[publish_results] color_labels normalized:',
              Object.entries(built).map(([k, v]) => `${k} → "${v}"`).join(', '),
            )
          } else {
            console.log('[publish_results] no color_labels provided')
          }
          // --- end validation ---

          // A per-tree rule is asked of every cell the map loads, so it needs
          // no bounds and follows the camera. Anything else is one answer,
          // read once from the published files, and has to say where.
          const blocker = ruleBlocker(query)
          if (!blocker) return publishTreeRule(query, normalizedColorLabels)
          if (!queryBounds(query)) {
            return {
              success: false,
              error: `publish_results was not run: ${blocker}, so the map cannot apply the query to each tile of trees as it loads, and the query has no bounds to run it once over. Either make it a per-tree rule (SELECT tree_id WHERE ..., with no ORDER BY, LIMIT or aggregate), which then follows the map everywhere, or bound it. ${BOUNDS_HELP}`,
            }
          }

          const compiled = await compilePreQL(query)
          const sql = applySqlParameters(compiled.sql, compiled.parameters)

          // Check if the query returns an override_color column
          const { columns } = await duckQuery(`SELECT * FROM (${sql}) AS __probe LIMIT 0`)
          const hasColor = columns.includes('override_color')

          if (hasColor && !normalizedColorLabels) {
            console.warn(
              '[publish_results] override_color column present but color_labels was not provided — legend will be empty',
            )
          }

          const wrappedSql = `
SELECT tree_id
FROM (
${sql}
) AS __publish_ids
WHERE tree_id IS NOT NULL
`
          // One pass counts the ids and, with a colour, evaluates every
          // override_color, so a runtime error (an invalid datetime cast)
          // comes back here for the agent to refine. Nothing but the counts
          // leaves the worker: the ids and colours are built into the map's
          // own tables by publishing below.
          const { rows } = await duckQuery(`
SELECT
  COUNT(tree_id) AS cnt${hasColor ? `,
  COUNT(CAST(override_color AS VARCHAR)) AS colored` : ''}
FROM (
${sql}
) AS __count_ids`)
          const count = Number(rows[0]?.cnt ?? 0)

          if (!Number.isFinite(count) || count <= 0) {
            clearMapTreeIdFilter()
            return {
              success: true,
              message: 'Publish query returned no tree_ids. Cleared the active map filter.',
            }
          }

          if (hasColor) {
            const colorOverrideSql = `
SELECT tree_id, CAST(override_color AS VARCHAR) AS override_color
FROM (
${sql}
) AS __color_src
WHERE tree_id IS NOT NULL AND override_color IS NOT NULL
`
            console.log('[publish_results] publishing color override, labels:', normalizedColorLabels)
            publishColorOverride(colorOverrideSql, normalizedColorLabels)
          } else {
            publishColorOverride(null, null)
          }

          publishMapTreeIdFilterSql(wrappedSql)
          const colorNote = hasColor ? ' with per-tree coloring' : ''
          const legendNote =
            hasColor && !normalizedColorLabels
              ? ' Warning: no color_labels provided so the legend will be empty.'
              : ''
          return {
            success: true,
            message: `Published ${count} tree_ids to the map filter${colorNote}, as one answer for the bounds in the query: it does not extend to trees elsewhere.${legendNote}`,
          }
        }
        case 'clear_published_results': {
          clearMapTreeIdFilter()
          return { success: true, message: 'Cleared the published filter and colours. The map shows every tree.' }
        }
        case 'navigate': {
          cancelPendingNavigationTimers()

          const { latitude, longitude, zoom, locations } = input as {
            latitude?: number
            longitude?: number
            zoom?: number
            locations?: Array<{ latitude: number; longitude: number; zoom?: number }>
          }
          if (locations && locations.length > 0) {
            const stops = locations.map((l) => ({
              lat: l.latitude,
              lng: l.longitude,
              zoom: l.zoom ?? zoom ?? 16,
            }))
            // Switch city based on the first stop if needed
            detectAndSwitchCity(stops[0].lat, stops[0].lng)
            flyTo(stops[0])
            for (let i = 1; i < stops.length; i++) {
              const stop = stops[i]
              const timerId = window.setTimeout(() => {
                flyTo(stop)
              }, i * 6000)
              pendingNavigationTimers.push(timerId)
            }
            return {
              success: true,
              message: `Touring ${stops.length} locations (6s between each stop).`,
            }
          }
          if (latitude != null && longitude != null) {
            detectAndSwitchCity(latitude, longitude)
            flyTo({ lat: latitude, lng: longitude, zoom: zoom ?? 16 })
            return {
              success: true,
              message: `Navigating to [${latitude.toFixed(4)}, ${longitude.toFixed(4)}]`,
            }
          }
          return {
            success: false,
            error: 'Must provide either latitude/longitude or a locations array.',
          }
        }
        case 'lookup_landmark': {
          const { name } = input as { name: string }
          const q = name.toLowerCase()
          const matches = landmarks.value.filter((l) => l.name.toLowerCase().includes(q))
          if (matches.length === 0)
            return { success: true, message: 'No landmarks found matching that name.' }
          return { success: true, message: safeJsonStringifyHelper(matches.slice(0, 5)) }
        }
        case 'set_summary_filters': {
          const { operation, filters = [] } = input as {
            operation: 'replace_all' | 'replace_fields' | 'append' | 'clear'
            filters?: Array<{ field: SummaryFilterField; values?: string[] }>
          }

          if (resolveRouteScreen(router.currentRoute.value) !== 'summary') {
            return {
              success: false,
              error: 'set_summary_filters is only available on the analytics summary page.',
            }
          }

          const validFilters = filters.filter(
            (filter): filter is { field: SummaryFilterField; values?: string[] } =>
              filter != null &&
              SUMMARY_FILTER_FIELDS.includes(filter.field),
          )

          if (operation === 'clear') {
            const fields = validFilters.map((filter) => filter.field)
            clearFields(fields.length ? fields : undefined)
            return {
              success: true,
              message: `Updated analytics filters. Active filters: ${summaryFilterPromptState.value}.`,
            }
          }

          if (!validFilters.length) {
            return {
              success: false,
              error:
                `set_summary_filters requires at least one filter with field ${SUMMARY_FILTER_FIELDS.join(', ')}.`,
            }
          }

          if (operation === 'replace_all') {
            clearFields()
          }

          for (const filter of validFilters) {
            applyValuesForField(
              filter.field,
              Array.isArray(filter.values) ? filter.values : [],
              operation === 'append' ? 'append' : 'replace',
            )
          }

          return {
            success: true,
            message: `Updated analytics filters. Active filters: ${summaryFilterPromptState.value}.`,
          }
        }
        case 'inspect_summary_dashboard': {
          if (resolveRouteScreen(router.currentRoute.value) !== 'summary') {
            return {
              success: false,
              error: 'inspect_summary_dashboard is only available on the analytics summary page.',
            }
          }

          const { chart_ids: chartIds, row_limit: rawRowLimit } = input as {
            chart_ids?: string[]
            row_limit?: number
          }
          const rowLimit = Math.max(1, Math.min(Number(rawRowLimit) || 10, 25))
          const charts = getSummaryChartDefinitions(chartIds)

          if (!charts.length) {
            return {
              success: false,
              error: 'No matching summary chart ids were found to inspect.',
            }
          }

          await initializeSummaryDashboard()
          const activeCity = getActiveSummaryCity(selectedCity.value)
          const baseFilters = getSummaryBaseFilters(activeCity)
          const queries = charts.map((chart) => ({
            label: chart.id,
            query: chart.query,
            extra_filters: crossFilters.getSqlFiltersFor(chart.id, baseFilters),
            parameters: crossFilters.getSqlParametersFor(chart.id),
          }))

          const { resultPromise } = await summaryQueryExecutionService.executeQueriesBatch(
            summaryConnectionId,
            queries,
            'trilogy',
            SUMMARY_DASHBOARD_IMPORTS.map((imp) => ({ name: imp.name, alias: imp.alias })),
          )
          const batchResult = await resultPromise

          const payload = charts.map((chart, index) => {
            const filters = crossFilters.getSqlFiltersFor(chart.id, baseFilters)
            const result = batchResult.results[index]
            const resultData =
              result?.success && result.results
                ? serializeDashboardRows(result.results, rowLimit)
                : { columns: [], rows: [], totalRows: 0 }

            return {
              id: chart.id,
              title: chart.title,
              query: chart.query,
              filters,
              generatedSql: result?.generatedSql ?? '',
              success: Boolean(result?.success),
              error: result?.error,
              ...resultData,
            }
          })

          return {
            success: true,
            message: safeJsonStringifyHelper({
              city: activeCity,
              activeFilters: summaryFilterPromptState.value,
              charts: payload,
            }),
          }
        }
        case 'set_species_filters': {
          if (resolveRouteScreen(router.currentRoute.value) !== 'species') {
            return {
              success: false,
              error: 'set_species_filters is only available on the species explorer page.',
            }
          }

          const { operation, genus, species } = input as {
            operation: 'replace' | 'clear_species' | 'clear_all'
            genus?: string
            species?: string
          }

          const route = router.currentRoute.value
          const nextQuery = { ...route.query }

          if (operation === 'clear_all') {
            delete nextQuery.genus
            delete nextQuery.species
          } else if (operation === 'clear_species') {
            delete nextQuery.species
          } else if (operation === 'replace') {
            const nextSpecies = typeof species === 'string' && species.trim() ? species.trim() : null
            const nextGenusInput = typeof genus === 'string' && genus.trim() ? genus.trim() : null
            const nextGenus = nextGenusInput ?? extractGenusFromSpecies(nextSpecies)

            if (!nextGenus && !nextSpecies) {
              return {
                success: false,
                error: 'set_species_filters with operation "replace" requires a genus or species value.',
              }
            }

            if (nextGenus) {
              nextQuery.genus = nextGenus
            } else {
              delete nextQuery.genus
            }

            if (nextSpecies) {
              nextQuery.species = nextSpecies
            } else {
              delete nextQuery.species
            }
          } else {
            return {
              success: false,
              error: `Unsupported species filter operation: ${String(operation)}`,
            }
          }

          await router.replace({ query: nextQuery })
          const state = getActiveSpeciesState()
          return {
            success: true,
            message: safeJsonStringifyHelper({
              city: state.city,
              genus: state.genus,
              species: state.species,
              baseFilters: state.baseFilters,
            }),
          }
        }
        case 'inspect_species_view': {
          if (resolveRouteScreen(router.currentRoute.value) !== 'species') {
            return {
              success: false,
              error: 'inspect_species_view is only available on the species explorer page.',
            }
          }

          const state = getActiveSpeciesState()
          return {
            success: true,
            message: safeJsonStringifyHelper({
              city: state.city,
              cityName: state.city ? CITY_CONFIG[state.city].name : 'All cities',
              genus: state.genus,
              species: state.species,
              baseFilters: state.baseFilters,
            }),
          }
        }
        case 'send_user_message': {
          const { message } = input as { message: string }
          const intermediateMsg: ChatMessage = { role: 'assistant', content: message }
          const loadingIdx = messages.value.findIndex((m) => m.isLoading)
          if (loadingIdx !== -1) {
            messages.value.splice(loadingIdx, 0, intermediateMsg)
          } else {
            messages.value.push(intermediateMsg)
          }
          return { success: true, message: 'Message delivered to user.' }
        }
        default:
          return { success: false, error: `Unknown tool: ${name}` }
      }
    } catch (e) {
      const err = e as Error
      console.error('[Tool Error]', { tool: name, input, message: err.message, stack: err.stack })
      return { success: false, error: err.message }
    }
  }
  // Bench handle: bench:memory runs the map chat's tools without a model,
  // the same path an agent's tool call takes (scripts/bench-map-memory.mjs).
  ;(window as unknown as { __treeChatTool?: typeof executeTool }).__treeChatTool = executeTool

  async function sendMessage(userText: string) {
    // Add to UI and to LLM history (runToolLoop slices off the last entry as the current prompt)
    messages.value.push({ role: 'user', content: userText })
    llmHistory.push({ role: 'user', content: userText })

    // Loading placeholder — replaced in addMessage by the first real assistant response
    const loadingMsg: ChatMessage = { role: 'assistant', content: '', isLoading: true }
    messages.value.push(loadingMsg)
    isLoading.value = true

    const persistence: MessagePersistence = {
      addMessage: (msg) => {
        llmHistory.push(msg)
        if (msg.hidden) {
          // The tool results message: carry the full text the model was sent
          // onto the pills' records so the inspector can show it.
          attachToolOutputs(messages.value, msg.toolResults)
          return
        }

        // When return_to_user fires, its message is the user-visible answer
        const returnToUser = msg.executedToolCalls?.find((tc) => tc.name === 'return_to_user')
        const appMsg: ChatMessage = {
          role: msg.role as 'user' | 'assistant',
          content: returnToUser?.result?.message ?? msg.content,
          toolCalls: toToolCallRecords(msg.executedToolCalls),
        }

        if (msg.role === 'assistant') {
          const idx = messages.value.indexOf(loadingMsg)
          if (returnToUser) {
            // Final message — replace the loading placeholder
            if (idx !== -1) {
              messages.value.splice(idx, 1, appMsg)
            } else {
              messages.value.push(appMsg)
            }
            return
          }
          // Intermediate message (tool calls) — insert before the spinner so it stays visible
          if (idx !== -1) {
            messages.value.splice(idx, 0, appMsg)
          } else {
            messages.value.push(appMsg)
          }
          return
        }
        messages.value.push(appMsg)
      },
      addArtifact: () => { },
      getMessages: () => llmHistory,
    }

    const llmAdapter: LLMAdapter = {
      generateCompletion: (connName, opts, msgs) =>
        trilogy.llmConnectionStore.generateCompletion(connName, opts, msgs as any),
    }

    const toolExecutorFactory: ToolExecutorFactory = {
      getToolExecutor: () => ({
        executeToolCall: async (name, input) => {
          return wrapSafeToolExecutor(async (toolName, toolInput) => {
            if (toolName === 'return_to_user') {
              return {
                success: true,
                message: toolInput.message as string,
                terminatesLoop: true,
              }
            }
            return executeTool(toolName, toolInput)
          })(name, input)
        },
      }),
    }

    const stateUpdater: ExecutionStateUpdater = {
      setActiveToolName: () => { },
      checkAborted: () => false,
    }

    try {
      await ensureConnection()
      const screen = resolveRouteScreen(router.currentRoute.value)
      await runToolLoop(
        userText,
        LLM_CONNECTION,
        llmAdapter,
        persistence,
        toolExecutorFactory,
        stateUpdater,
        {
          tools: selectToolsForScreen(screen),
          maxIterations: MAX_LOOPS,
          buildSystemPrompt: () =>
            screen === 'summary'
              ? buildSummarySystemPrompt(selectedCity.value, summaryFilterPromptState.value)
              : screen === 'species'
                ? buildSpeciesSystemPrompt()
              : buildSystemPromptForCity(selectedCity.value, userLocation.value),
        },
      )
    } catch (e) {
      messages.value.push({ role: 'assistant', content: `Error: ${(e as Error).message}` })
    } finally {
      // Remove the loading placeholder if the loop never produced an assistant message
      const idx = messages.value.indexOf(loadingMsg)
      if (idx !== -1) messages.value.splice(idx, 1)
      isLoading.value = false
    }
  }

  function clearMessages() {
    messages.value = []
    llmHistory.length = 0
    cancelPendingNavigationTimers()
  }

  return {
    messages,
    isLoading,
    providerType: computed(() => providerType.value),
    apiKey: computed(() => apiKey.value),
    isConfigured: computed(() =>
      providerType.value === 'demo' ? !!providerType.value : !!apiKey.value,
    ),
    setConnection,
    deleteConnection,
    sendMessage,
    clearMessages,
  }
}
