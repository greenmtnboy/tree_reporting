import {
  QueryExecutionService,
  type ExecutionConnection,
  type ExecutionConnectionProvider,
} from '@trilogy-data/trilogy-studio-components/stores'
import {
  DuckDBConnection,
  configureDuckDBAssets,
} from '@trilogy-data/trilogy-studio-components/connections'
import { ref } from 'vue'
import { useTrilogyRuntime } from './useTrilogyRuntime'
import { ALL_MODEL_SOURCES, modelSourcesForCity } from '../trilogyModels'
import { DUCKDB_ASSET_URLS } from '../duckdbAssetUrls'
import { buildDashboardContextSource } from './dashboardContextSource'
import type { CityCode } from './useMapData'

const CONNECTION_ID = 'summary-duckdb'

const ready = ref(false)
const initError = ref<string | null>(null)

let connection: DuckDBConnection | null = null
let initPromise: Promise<void> | null = null
const dashboardContextSource = ref(buildDashboardContextSource(null))
const dashboardCity = ref<CityCode | null>(null)

async function ensureInit(): Promise<void> {
  if (ready.value && connection?.connected) {
    return
  }

  if (!initPromise) {
    initPromise = (async () => {
      configureDuckDBAssets(DUCKDB_ASSET_URLS)
      if (!connection) {
        connection = new DuckDBConnection(CONNECTION_ID)
      }

      await connection.reset()
      ready.value = true
      initError.value = null
    })().catch((error) => {
      ready.value = false
      initError.value = error instanceof Error ? error.message : String(error)
      initPromise = null
      throw error
    })
  }

  await initPromise
}

async function executeSql(
  sql: string,
  parameters?: Record<string, unknown> | null,
) {
  await ensureInit()
  if (!connection) {
    throw new Error('Summary DuckDB connection unavailable')
  }

  return connection.query_core(sql, parameters ?? null, null)
}

/**
 * `cityScoped` is for a page whose every query is about the city given to
 * `setDashboardContext` (or about no single city): it sends the resolver that
 * city's datasource alone. See modelSourcesForCity.
 */
export function useSummaryDashboardExecution(options: { cityScoped?: boolean } = {}) {
  const trilogy = useTrilogyRuntime()

  const provider: ExecutionConnectionProvider = {
    getConnection(connectionId: string): ExecutionConnection | null {
      if (connectionId !== CONNECTION_ID) {
        return null
      }

      return {
        name: CONNECTION_ID,
        queryType: 'duckdb',
        // Always: `executeSql` waits for DuckDB itself. Reporting the engine's
        // real state made the service hold the resolver request until the wasm
        // was up, when the two can run side by side.
        isConnected: () => true,
        executeSql,
        // The SQL editor's multi-statement path; the dashboards never call it.
        runScript: async (sql: string) => {
          await executeSql(sql)
        },
        // Parquets are read by URL over httpfs; nothing is registered on the connection.
        listRegisteredFiles: () => [],
      }
    },
    async ensureConnected(connectionId: string): Promise<void> {
      if (connectionId !== CONNECTION_ID) {
        throw new Error(`Unknown connection ${connectionId}`)
      }
      await ensureInit()
    },
    getConnectionSources(connectionId: string) {
      if (connectionId !== CONNECTION_ID) {
        return []
      }
      const models = options.cityScoped ? modelSourcesForCity(dashboardCity.value) : ALL_MODEL_SOURCES
      return [...models, dashboardContextSource.value]
    },
  }

  const queryExecutionService = new QueryExecutionService(trilogy.resolver, provider, false)

  return {
    initialize: ensureInit,
    ready,
    initError,
    connectionId: CONNECTION_ID,
    queryExecutionService,
    setDashboardContext(city: CityCode | null) {
      dashboardCity.value = city
      dashboardContextSource.value = buildDashboardContextSource(city)
    },
  }
}
