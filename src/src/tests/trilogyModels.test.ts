import { describe, expect, it } from 'vitest'
import { ALL_MODEL_SOURCES, modelSourcesForCity } from '../trilogyModels'
import cityConfig from '../cityConfig.json'
import { SUMMARY_FILES } from '../composables/warmSummaryFiles'
import { MAP_CHAT_IMPORTS, MAP_RULE_IMPORTS } from '../composables/chatModelImports'

// What the resolver is sent with every dashboard and chat request. It parses
// all of it each time, so the bundle is the app's consumption models only;
// these checks are offline and read the text, the resolver-backed suites
// (trilogy-smoketest, dashboard-pushdown) are what prove the plans.

const aliases = new Set(ALL_MODEL_SOURCES.map((source) => source.alias))

function importsOf(contents: string): string[] {
  return [...contents.matchAll(/^import\s+([\w.]+)(?:\s+as\s+\w+)?\s*;/gm)].map((m) => m[1])
}

describe('the resolver model bundle', () => {
  it('resolves every import it makes, so no model is missing from the bundle', () => {
    const missing = ALL_MODEL_SOURCES.flatMap((source) =>
      importsOf(source.contents)
        .filter((name) => !name.startsWith('std.') && !aliases.has(name))
        .map((name) => `${source.alias} imports ${name}`),
    )
    expect(missing).toEqual([])
  })

  it('resolves every import the chat and the dashboards ask for', () => {
    // dashboard_context is built per city at request time and sent beside the bundle.
    const asked = [...MAP_CHAT_IMPORTS, ...MAP_RULE_IMPORTS].map((entry) => entry.name)
    expect(asked.filter((name) => !aliases.has(name))).toEqual([])
  })

  it('carries no city build model and nothing that derives a published column', () => {
    // A city build model brings its raw partitions, portal scripts and the
    // dedup / position / height derivations into every request; the published
    // parquet already holds what they derive.
    const build = ALL_MODEL_SOURCES.filter(
      (source) =>
        source.alias.includes('.') ||
        ['tree_dedup', 'tree_position', 'tree_height', 'community_tree_info', 'satellite_tree_info', 'landmark_common'].includes(
          source.alias,
        ),
    ).map((source) => source.alias)
    expect(build).toEqual([])
  })

  it('reads published parquets in tree_info, with no merge and no watermark', () => {
    const treeInfo = ALL_MODEL_SOURCES.find((source) => source.alias === 'tree_info')?.contents ?? ''
    expect(treeInfo).not.toMatch(/^merge /m)
    expect(treeInfo).not.toMatch(/^\s*freshness by/m)
    expect(treeInfo).not.toMatch(/_published_data_updated_through/)
    expect(treeInfo).not.toMatch(/file `\.\/.*\.py`/)
  })
})

describe('the bundle for one city', () => {
  const treeInfo = (sources: Array<{ alias: string; contents: string }>) =>
    sources.find((source) => source.alias === 'tree_info')?.contents ?? ''
  const citiesIn = (contents: string) => [...contents.matchAll(/^complete where city = '(\w+)'/gm)].map((m) => m[1])

  it('keeps the shared root and exactly the city asked for, for every city', () => {
    for (const city of citiesIn(treeInfo(ALL_MODEL_SOURCES))) {
      const contents = treeInfo(modelSourcesForCity(city))
      expect(citiesIn(contents)).toEqual([city])
      expect(contents).toMatch(/^root datasource tree_info extends app_city_trees/m)
      expect(contents).toContain(`/${city.toLowerCase()}_tree_info_v`)
    }
  })

  it('has a datasource for every city the app can select', () => {
    const published = new Set(citiesIn(treeInfo(ALL_MODEL_SOURCES)))
    expect(Object.keys(cityConfig).filter((city) => !published.has(city))).toEqual([])
  })

  it('drops every city for a page about no single city, and changes no other model', () => {
    const sources = modelSourcesForCity(null)
    expect(citiesIn(treeInfo(sources))).toEqual([])
    expect(sources.filter((source) => source.alias !== 'tree_info')).toEqual(
      ALL_MODEL_SOURCES.filter((source) => source.alias !== 'tree_info'),
    )
  })

  it('warms only files a model in the bundle reads', () => {
    const text = ALL_MODEL_SOURCES.map((source) => source.contents).join('\n')
    expect(SUMMARY_FILES.filter((name) => !text.includes(`/${name}_v{data_version}.parquet`))).toEqual([])
  })
})
