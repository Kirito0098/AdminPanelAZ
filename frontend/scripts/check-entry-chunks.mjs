#!/usr/bin/env node
// Fails the build check when chart code (recharts) is loaded eagerly by index.html,
// i.e. on every page including /login, or by a page whose charts are not its main content;
// when words revealing a VPN panel are visible without login (page, eager chunks, asset names);
// and when the login or portal page lazy-loads a chunk the server hides from anonymous visitors.
// `--mini-app` checks the Telegram Mini App bundle the same way (its entry is public by design).
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { dirname, join, posix } from 'node:path'
import { fileURLToPath } from 'node:url'

const CHART_MARKER = 'recharts-surface'
const CHART_PAGES = new Set(['MonitoringPage', 'ServerMonitorPage'])
const HTML_CHUNK_RE = /(?:src|href)="\.\/([^"]+\.js)"/g
const STATIC_IMPORT_RE = /(?:\bfrom|\bimport)\s*["']\.\/([^"']+\.js)["']/g
const PAGE_SOURCE_RE = /^src\/pages\/([A-Z][A-Za-z0-9]*Page)\.tsx$/
// A page chunk split by Vite keeps only its `name` in the manifest (key looks like `_ClXDNeCL.js`).
const PAGE_CHUNK_NAME_RE = /^[A-Z][A-Za-z0-9]*Page$/
// The backend serves other JS chunks only to signed-in browsers (backend/app/services/frontend_assets.py).
const PUBLIC_ROOTS = ['index.html', 'src/pages/PortalPage.tsx']
const LOGIN_ONLY_SHELL = 'AppShell'
// Words that tell an anonymous visitor what the server is for; first match per place is reported.
const STOP_WORDS = [
  ['antizapret', /anti-?zapret|антизапрет/i],
  ['zapret', /zapret/i],
  ['openvpn', /openvpn/i],
  ['vpn', /vpn/i],
  ['wireguard', /wireguard/i],
  ['amnezia', /amnezia/i],
  ['awg', /(?<![a-z0-9])awg/i],
  ['warp', /(?<![a-z0-9])warp(?![a-z])|warper/i],
  ['xray', /(?<![a-z0-9])xray/i],
  ['proxy', /(?<![A-Za-z0-9])proxy(?![A-Za-z0-9])|прокси/],
  ['tunnel', /tunnel|туннел/i],
]

/** The given chunks plus everything they import statically (dynamic import() is not followed). */
export function staticClosure(distDir, roots) {
  const pending = roots.map((chunk) => posix.normalize(chunk))
  const seen = new Set()
  while (pending.length > 0) {
    const chunk = pending.pop()
    if (seen.has(chunk)) continue
    seen.add(chunk)
    const file = join(distDir, chunk)
    if (!existsSync(file)) continue
    const code = readFileSync(file, 'utf8')
    for (const m of code.matchAll(STATIC_IMPORT_RE)) {
      pending.push(posix.join(posix.dirname(chunk), m[1]))
    }
  }
  return [...seen].sort()
}

/** Chunks the given HTML entry loads before any route renders: script, modulepreloads, static imports. */
export function entryChunks(distDir, htmlName = 'index.html') {
  const htmlFile = join(distDir, htmlName)
  if (!existsSync(htmlFile)) return []
  const html = readFileSync(htmlFile, 'utf8')
  return staticClosure(
    distDir,
    [...html.matchAll(HTML_CHUNK_RE)].map((m) => m[1]),
  )
}

/** Chunks loaded before any route renders: entry script, modulepreloads and their static imports. */
export function eagerChunks(distDir) {
  return entryChunks(distDir, 'index.html')
}

function withChartCode(distDir, chunks) {
  return chunks.filter((chunk) => {
    const file = join(distDir, chunk)
    return existsSync(file) && readFileSync(file, 'utf8').includes(CHART_MARKER)
  })
}

export function eagerChartChunks(distDir) {
  return withChartCode(distDir, eagerChunks(distDir))
}

function readManifest(distDir) {
  const manifestFile = join(distDir, '.vite', 'manifest.json')
  if (!existsSync(manifestFile)) return null
  return JSON.parse(readFileSync(manifestFile, 'utf8'))
}

/** Route chunks, other than the chart pages, that pull chart code as soon as they open. */
export function pagesWithChartCode(distDir) {
  const manifest = readManifest(distDir)
  if (!manifest) return []
  return Object.entries(manifest)
    .map(([src, entry]) => ({ file: entry.file, page: pageName(src, entry) }))
    .filter(({ page }) => page && !CHART_PAGES.has(page))
    .filter(({ file }) => withChartCode(distDir, staticClosure(distDir, [file])).length > 0)
    .map(({ page }) => page)
    .sort()
}

function pageName(src, entry) {
  return PAGE_SOURCE_RE.exec(src)?.[1] ?? (PAGE_CHUNK_NAME_RE.test(entry.name ?? '') ? entry.name : undefined)
}

function publicManifestKeys(manifest) {
  const pending = [...PUBLIC_ROOTS]
  const seen = new Set()
  while (pending.length > 0) {
    const key = pending.pop()
    if (seen.has(key) || !manifest[key]) continue
    seen.add(key)
    pending.push(...(manifest[key].imports ?? []))
  }
  return seen
}

/** Files anyone may download: the login and portal pages, their static imports, CSS and assets. */
export function publicAssetFiles(distDir) {
  const manifest = readManifest(distDir)
  if (!manifest) return []
  const files = new Set()
  for (const key of publicManifestKeys(manifest)) {
    const entry = manifest[key]
    for (const file of [entry.file, ...(entry.css ?? []), ...(entry.assets ?? [])]) files.add(file)
  }
  return [...files].sort()
}

/** Why a public page would break once the server hides login-only chunks from anonymous visitors. */
export function publicGateProblems(distDir) {
  const manifest = readManifest(distDir)
  if (!manifest) return ['.vite/manifest.json is missing (build.manifest must stay enabled)']
  const problems = PUBLIC_ROOTS.filter((root) => !manifest[root]).map(
    (root) => `${root} is missing from .vite/manifest.json`,
  )
  const publicKeys = publicManifestKeys(manifest)
  for (const key of [...publicKeys].sort()) {
    for (const lazy of manifest[key].dynamicImports ?? []) {
      if (publicKeys.has(lazy) || manifest[lazy]?.name === LOGIN_ONLY_SHELL) continue
      problems.push(`${key} lazy-loads ${lazy}, which anonymous visitors cannot download`)
    }
  }
  return problems
}

// Words the owner accepted in the public Mini App entry: Configs statically imports AdminConfigs
// (src/tg-mini/AGENTS.md, accepted) and both name the protocols, so an anonymous visitor of
// /tg-mini downloads them. The list may only shrink: a word outside it fails the gate, and the
// word disappears here when that screen moves behind sign-in. See docs/plans/2.27.2-full-audit
// FE-46.
export const MINI_APP_ACCEPTED_ENTRY_WORDS = [
  'antizapret',
  'zapret',
  'openvpn',
  'vpn',
  'wireguard',
  'amnezia',
  'awg',
  'proxy',
]

function firstStopWord(text) {
  return STOP_WORDS.find(([, re]) => re.test(text))?.[0]
}

// Every stop word present, not just the first: an allowlisted word must not hide a second one.
function stopWordsIn(text) {
  return STOP_WORDS.filter(([, re]) => re.test(text)).map(([word]) => word)
}

function assetFileNames(distDir) {
  const assets = join(distDir, 'assets')
  return existsSync(assets) ? readdirSync(assets).sort() : []
}

/**
 * Stop words an anonymous visitor can read in `<htmlName>` and the chunks it imports statically.
 * `index.html` text and asset file names are always checked; `allowedWords` only relaxes the entry
 * chunks (the Mini App keeps the configs screen there for now).
 */
export function entryWordLeaks(distDir, { html = 'index.html', allowedWords = [], assetNames = 'entry' } = {}) {
  const allowed = new Set(allowedWords)
  const leaks = []
  const htmlFile = join(distDir, html)
  if (existsSync(htmlFile)) {
    for (const word of stopWordsIn(readFileSync(htmlFile, 'utf8'))) leaks.push({ where: html, word })
  }
  const chunks = entryChunks(distDir, html)
  for (const chunk of chunks) {
    const file = join(distDir, chunk)
    if (!existsSync(file)) continue
    for (const word of stopWordsIn(readFileSync(file, 'utf8'))) {
      if (!allowed.has(word)) leaks.push({ where: chunk, word })
    }
  }
  const names = assetNames === 'all' ? assetFileNames(distDir) : chunks.map((chunk) => posix.basename(chunk))
  for (const name of names) {
    for (const word of stopWordsIn(name)) leaks.push({ where: `assets/${name} (file name)`, word })
  }
  return leaks
}

/**
 * Structural problems of a public HTML entry: missing page, no entry script, a static import gone.
 * The Mini App bundle has no Vite manifest (manifest: false), so it is checked by the HTML closure.
 */
export function entryGateProblems(distDir, html = 'index.html') {
  if (!existsSync(join(distDir, html))) return [`${html} is missing`]
  const chunks = entryChunks(distDir, html)
  if (chunks.length === 0) return [`${html} has no entry script`]
  return chunks
    .filter((chunk) => !existsSync(join(distDir, chunk)))
    .map((chunk) => `${chunk} is missing (static import of ${html})`)
}

/** Mini App public entry: the shell, navigation and configs screen an anonymous visitor gets. */
export function miniAppWordLeaks(distDir) {
  return entryWordLeaks(distDir, { allowedWords: MINI_APP_ACCEPTED_ENTRY_WORDS })
}

/** Stop words an anonymous visitor can see: index.html, eager chunks, and every asset file name. */
export function publicWordLeaks(distDir) {
  const leaks = []
  const check = (where, text) => {
    const word = firstStopWord(text)
    if (word) leaks.push({ where, word })
  }
  check('index.html', readFileSync(join(distDir, 'index.html'), 'utf8'))
  for (const chunk of eagerChunks(distDir)) {
    const file = join(distDir, chunk)
    if (existsSync(file)) check(chunk, readFileSync(file, 'utf8'))
  }
  for (const name of assetFileNames(distDir)) check(`assets/${name} (file name)`, name)
  return leaks
}

function runMiniAppGate(distDir) {
  const leaks = miniAppWordLeaks(distDir)
  for (const { where, word } of leaks) console.error(`"${word}" is visible without login in ${where}`)
  const problems = entryGateProblems(distDir)
  for (const problem of problems) console.error(problem)
  if (leaks.length > 0 || problems.length > 0) process.exit(1)
  console.log(
    `ok: ${entryChunks(distDir).length} public entry chunks, no stop words outside the accepted Mini App list`,
  )
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const args = process.argv.slice(2)
  const positional = args.filter((arg) => !arg.startsWith('--'))
  const distDir = positional[0] ?? join(dirname(fileURLToPath(import.meta.url)), '..', 'dist')
  if (args.includes('--mini-app')) {
    runMiniAppGate(distDir)
    process.exit(0)
  }
  const eager = eagerChartChunks(distDir)
  const pages = pagesWithChartCode(distDir)
  if (eager.length > 0) console.error(`recharts is loaded on every page via: ${eager.join(', ')}`)
  if (pages.length > 0) console.error(`recharts is loaded up front by: ${pages.join(', ')} (lazy-load the chart)`)
  const leaks = publicWordLeaks(distDir)
  for (const { where, word } of leaks) console.error(`"${word}" is visible without login in ${where}`)
  const gateProblems = publicGateProblems(distDir)
  for (const problem of gateProblems) console.error(problem)
  if (eager.length > 0 || pages.length > 0 || leaks.length > 0 || gateProblems.length > 0) process.exit(1)
  console.log(
    `ok: ${eagerChunks(distDir).length} eager chunks, ${publicAssetFiles(distDir).length} public files, no chart code outside ${[...CHART_PAGES].join(', ')}, no stop words without login`,
  )
}
