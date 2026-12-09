import { test as base, type Route } from '@playwright/test'
import { mkdir, open, readFile, rename, stat, writeFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'

// The published data the app reads, served from a disk cache.
//
// Every test opens a fresh browser context, and a fresh context has an empty
// HTTP cache, so without this each test downloads the world blocks and city
// parquets from the public bucket again: on the order of a GiB per CI run, billed as
// internet egress. Each object is downloaded once into .gcs-cache/ (persisted
// across runs by actions/cache in CI) and every later request is answered from
// disk, ranges included.
//
// Nothing is served stale. The first request for an object in a run sends a
// HEAD to the bucket (no body, so no egress) and reuses the cached copy only
// when its generation matches the live object's; a republished object is
// downloaded again. HEAD requests from the page pass through untouched, for
// the same reason.
//
// E2E_GCS_CACHE=0 turns it off; E2E_GCS_CACHE_DIR moves the cache.

const ORIGIN = 'https://storage.googleapis.com'
const BUCKET_PREFIX = '/trilogy_public_models/'
const ENABLED = process.env.E2E_GCS_CACHE !== '0'
const CACHE_DIR = resolve(process.env.E2E_GCS_CACHE_DIR ?? join(process.cwd(), '.gcs-cache'))
// The 800 MB rollups are range-read by anything that touches them; a whole
// copy of one would cost more than the ranges it saves. Left to the network.
const MAX_CACHED_BYTES = 256 * 1024 * 1024

const CORS_HEADERS = {
  'access-control-allow-origin': '*',
  'access-control-expose-headers': 'Content-Range, Content-Length, Content-Type, ETag, Accept-Ranges, x-goog-generation',
}

interface Meta {
  generation: string
  size: number
  contentType: string
  cacheControl: string | null
  etag: string | null
}

interface Entry {
  file: string
  meta: Meta
}

const stats = {
  hits: 0,
  servedBytes: 0,
  downloads: 0,
  downloadedBytes: 0,
  revalidated: 0,
  passthrough: new Set<string>(),
  errors: 0,
}

// One lookup per object per worker process: concurrent requests for an object
// share its download, and the generation is checked once per run.
const entries = new Map<string, Promise<Entry | null>>()

function cachedObject(objectPath: string): Promise<Entry | null> {
  let entry = entries.get(objectPath)
  if (!entry) {
    entry = loadObject(objectPath)
    entries.set(objectPath, entry)
  }
  return entry
}

async function readMeta(metaFile: string): Promise<Meta | null> {
  try {
    return JSON.parse(await readFile(metaFile, 'utf8')) as Meta
  } catch {
    return null
  }
}

async function loadObject(objectPath: string): Promise<Entry | null> {
  const url = `${ORIGIN}${objectPath}`
  const head = await fetch(url, { method: 'HEAD' })
  const generation = head.headers.get('x-goog-generation')
  const liveSize = Number(head.headers.get('content-length') ?? 0)
  if (!head.ok || !generation || liveSize > MAX_CACHED_BYTES) {
    stats.passthrough.add(objectPath)
    return null
  }

  const file = join(CACHE_DIR, decodeURIComponent(objectPath))
  const metaFile = `${file}.meta.json`
  const meta = await readMeta(metaFile)
  if (meta?.generation === generation) {
    const onDisk = await stat(file).catch(() => null)
    if (onDisk?.size === meta.size) {
      stats.revalidated++
      return { file, meta }
    }
  }

  const response = await fetch(url)
  // A republish between the HEAD and the GET is caught here, not served.
  if (!response.ok || response.headers.get('x-goog-generation') !== generation) {
    stats.passthrough.add(objectPath)
    return null
  }
  const body = Buffer.from(await response.arrayBuffer())
  const fresh: Meta = {
    generation,
    size: body.length,
    contentType: response.headers.get('content-type') ?? 'application/octet-stream',
    cacheControl: response.headers.get('cache-control'),
    etag: response.headers.get('etag'),
  }
  await mkdir(dirname(file), { recursive: true })
  await writeFile(`${file}.tmp`, body)
  await rename(`${file}.tmp`, file)
  await writeFile(metaFile, JSON.stringify(fresh))
  stats.downloads++
  stats.downloadedBytes += body.length
  return { file, meta: fresh }
}

async function readSlice(file: string, start: number, end: number): Promise<Buffer> {
  const handle = await open(file, 'r')
  try {
    const buffer = Buffer.alloc(end - start + 1)
    await handle.read(buffer, 0, buffer.length, start)
    return buffer
  } finally {
    await handle.close()
  }
}

/** A single `bytes=` range as inclusive [start, end], or null to serve the whole object. */
function parseRange(header: string | undefined, size: number): [number, number] | null | 'unsatisfiable' {
  const match = header?.match(/^bytes=(\d*)-(\d*)$/)
  if (!match) return null
  const [, from, to] = match
  let start: number
  let end: number
  if (from === '') {
    if (to === '') return null
    start = Math.max(0, size - Number(to))
    end = size - 1
  } else {
    start = Number(from)
    end = to === '' ? size - 1 : Math.min(Number(to), size - 1)
  }
  if (start >= size || start > end) return 'unsatisfiable'
  return [start, end]
}

// A test can close its context while a response is on its way; answering a
// route whose page is gone throws, and that must not fail the test.
async function serve(route: Route): Promise<void> {
  try {
    await answer(route)
  } catch (error) {
    if (!/has been closed/.test(String(error))) throw error
  }
}

async function answer(route: Route): Promise<void> {
  const request = route.request()
  const method = request.method()
  if (method === 'OPTIONS') {
    return route.fulfill({
      status: 204,
      headers: { ...CORS_HEADERS, 'access-control-allow-methods': 'GET, HEAD, OPTIONS', 'access-control-allow-headers': '*' },
    })
  }
  if (method !== 'GET') return route.continue()

  let entry: Entry | null
  try {
    entry = await cachedObject(new URL(request.url()).pathname)
  } catch {
    stats.errors++
    return route.continue()
  }
  if (!entry) return route.continue()

  const { file, meta } = entry
  const headers: Record<string, string> = {
    ...CORS_HEADERS,
    'content-type': meta.contentType,
    'accept-ranges': 'bytes',
    'x-goog-generation': meta.generation,
  }
  if (meta.etag) headers.etag = meta.etag
  if (meta.cacheControl) headers['cache-control'] = meta.cacheControl

  const range = parseRange(request.headers().range, meta.size)
  if (range === 'unsatisfiable') {
    return route.fulfill({ status: 416, headers: { ...headers, 'content-range': `bytes */${meta.size}` } })
  }
  stats.hits++
  if (range) {
    const [start, end] = range
    const body = await readSlice(file, start, end)
    stats.servedBytes += body.length
    return route.fulfill({
      status: 206,
      headers: { ...headers, 'content-range': `bytes ${start}-${end}/${meta.size}` },
      body,
    })
  }
  const body = await readFile(file)
  stats.servedBytes += body.length
  return route.fulfill({ status: 200, headers, body })
}

const mib = (bytes: number) => `${(bytes / 2 ** 20).toFixed(1)} MiB`

export const test = base.extend<object, { gcsCacheSummary: void }>({
  gcsCacheSummary: [
    // Playwright reads a fixture's dependencies from this pattern; it must be an object.
    // eslint-disable-next-line no-empty-pattern
    async ({}, use) => {
      await use()
      if (!ENABLED) return
      console.log(
        `[gcs-cache] served ${stats.hits} requests (${mib(stats.servedBytes)}) from disk; ` +
          `downloaded ${stats.downloads} objects (${mib(stats.downloadedBytes)}), ` +
          `${stats.revalidated} reused after a generation check, ${stats.errors} errors`,
      )
      for (const path of stats.passthrough) console.log(`[gcs-cache] left to the network: ${path}`)
    },
    { scope: 'worker', auto: true },
  ],
  context: async ({ context }, use) => {
    if (ENABLED) await context.route(`${ORIGIN}${BUCKET_PREFIX}**`, serve)
    await use(context)
    if (ENABLED) await context.unrouteAll({ behavior: 'ignoreErrors' })
  },
})

export { expect, type BrowserContext, type Page, type Route } from '@playwright/test'
