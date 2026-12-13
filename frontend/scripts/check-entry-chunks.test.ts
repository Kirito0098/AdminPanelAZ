import { execFileSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

import {
  eagerChartChunks,
  eagerChunks,
  entryGateProblems,
  entryWordLeaks,
  miniAppWordLeaks,
  pagesWithChartCode,
  publicAssetFiles,
  publicGateProblems,
  publicWordLeaks,
} from './check-entry-chunks.mjs'

const GATE = fileURLToPath(new URL('./check-entry-chunks.mjs', import.meta.url))

function fixture(files: Record<string, string>): string {
  const dir = mkdtempSync(join(tmpdir(), 'az-gate-'))
  for (const [relative, content] of Object.entries(files)) {
    const file = join(dir, relative)
    mkdirSync(dirname(file), { recursive: true })
    writeFileSync(file, content)
  }
  return dir
}

function cleanPanel(): Record<string, string> {
  return {
    'index.html': '<script type="module" src="./assets/entry-1.js"></script>',
    'assets/entry-1.js': 'import{x}from"./shared-1.js";console.log(x)',
    'assets/shared-1.js': 'export const x=1',
    'assets/portal-1.js': 'export const portal=1',
    '.vite/manifest.json': JSON.stringify({
      'index.html': { file: 'assets/entry-1.js', isEntry: true, imports: ['_shared-1.js'] },
      'src/pages/PortalPage.tsx': { file: 'assets/portal-1.js' },
      '_shared-1.js': { file: 'assets/shared-1.js' },
    }),
  }
}

function chartFixture(): Record<string, string> {
  return {
    'index.html': '<script type="module" src="./assets/entry-chart.js"></script>',
    'assets/entry-chart.js': 'import{a}from"./charts.js";console.log(a)',
    'assets/charts.js': 'var surface="recharts-surface"',
    'assets/portal.js': 'export const portal=1',
    'assets/RoutingPage.js': 'import{c}from"./charts.js";console.log(c)',
    'assets/MonitoringPage.js': 'import{d}from"./charts.js";console.log(d)',
    '.vite/manifest.json': JSON.stringify({
      'index.html': { file: 'assets/entry-chart.js', isEntry: true },
      'src/pages/PortalPage.tsx': { file: 'assets/portal.js' },
      'src/pages/RoutingPage.tsx': { file: 'assets/RoutingPage.js' },
      'src/pages/MonitoringPage.tsx': { file: 'assets/MonitoringPage.js' },
      '_charts.js': { file: 'assets/charts.js' },
    }),
  }
}

function runCli(args: string[]): { code: number; stdout: string; stderr: string } {
  try {
    return { code: 0, stdout: execFileSync(process.execPath, [GATE, ...args], { encoding: 'utf8' }), stderr: '' }
  } catch (error) {
    const failure = error as { status?: number; stdout?: string; stderr?: string }
    return { code: failure.status ?? -1, stdout: failure.stdout ?? '', stderr: failure.stderr ?? '' }
  }
}

describe('staticClosure / eager chunks', () => {
  it('follows static imports of the entry script, and not dynamic import()', () => {
    const dir = fixture({
      ...cleanPanel(),
      'assets/entry-1.js': 'import{x}from"./shared-1.js";import("./lazy-1.js");export*from"./extra-1.js"',
      'assets/extra-1.js': 'export const extra=1',
      'assets/lazy-1.js': 'export const lazy=1',
    })

    expect(eagerChunks(dir)).toEqual(['assets/entry-1.js', 'assets/extra-1.js', 'assets/shared-1.js'])
  })

  it('returns nothing when index.html is absent', () => {
    expect(eagerChunks(fixture({ 'assets/a.js': '' }))).toEqual([])
  })
})

describe('chart code outside its pages', () => {
  it('reports recharts loaded by the entry', () => {
    expect(eagerChartChunks(fixture(chartFixture()))).toEqual(['assets/charts.js'])
  })

  it('reports a page that pulls charts on open, except the chart pages', () => {
    expect(pagesWithChartCode(fixture(chartFixture()))).toEqual(['RoutingPage'])
  })
})

describe('public files of the panel', () => {
  it('lists the login and portal closures from the manifest', () => {
    expect(publicAssetFiles(fixture(cleanPanel()))).toEqual([
      'assets/entry-1.js',
      'assets/portal-1.js',
      'assets/shared-1.js',
    ])
  })

  it('fails when the manifest is missing or a root is not built', () => {
    const noManifest = fixture({ 'index.html': '<script src="./assets/a.js"></script>', 'assets/a.js': '' })
    expect(publicGateProblems(noManifest)).toEqual([
      '.vite/manifest.json is missing (build.manifest must stay enabled)',
    ])

    const noPortal = cleanPanel()
    const manifest = JSON.parse(noPortal['.vite/manifest.json']) as Record<string, unknown>
    delete manifest['src/pages/PortalPage.tsx']
    noPortal['.vite/manifest.json'] = JSON.stringify(manifest)
    expect(publicGateProblems(fixture(noPortal))).toContain(
      'src/pages/PortalPage.tsx is missing from .vite/manifest.json',
    )
  })

  it('fails when a public page lazy-loads a chunk anonymous visitors cannot download', () => {
    const files = cleanPanel()
    const manifest = JSON.parse(files['.vite/manifest.json']) as Record<
      string,
      { dynamicImports?: string[]; name?: string }
    >
    manifest['index.html'].dynamicImports = ['src/pages/UsersPage.tsx', 'src/AppShell.tsx']
    manifest['src/pages/UsersPage.tsx'] = { dynamicImports: [] }
    manifest['src/AppShell.tsx'] = { dynamicImports: [], name: 'AppShell' }
    files['.vite/manifest.json'] = JSON.stringify(manifest)
    files['assets/AppShell.js'] = ''

    const problems = publicGateProblems(fixture(files))

    expect(problems).toEqual(['index.html lazy-loads src/pages/UsersPage.tsx, which anonymous visitors cannot download'])
  })

  it('reports stop words in the page, eager chunks and asset names', () => {
    const files = cleanPanel()
    files['index.html'] = '<title>AntiZapret</title><script type="module" src="./assets/entry-1.js"></script>'
    files['assets/entry-1.js'] = 'var label="openvpn"'
    files['assets/openvpn-2.js'] = ''
    const leaks = publicWordLeaks(fixture(files))

    expect(leaks.map((leak) => leak.word).sort()).toEqual(['antizapret', 'openvpn', 'openvpn'])
  })
})

describe('Mini App public entry', () => {
  it('accepts an entry with no stop words', () => {
    const dir = fixture({
      'index.html': '<script type="module" src="./assets/mini-1.js"></script>',
      'assets/mini-1.js': 'var labels="Конфиги Настройки"',
    })

    expect(miniAppWordLeaks(dir)).toEqual([])
  })

  it('fails on any stop word in the entry: the Mini App allows none (FE-46)', () => {
    const dir = fixture({
      'index.html': '<script type="module" src="./assets/mini-1.js"></script>',
      'assets/mini-1.js': 'var labels="Конфиги openvpn"',
    })

    expect(miniAppWordLeaks(dir)).toEqual([
      { where: 'assets/mini-1.js', word: 'openvpn' },
      { where: 'assets/mini-1.js', word: 'vpn' },
    ])
  })

  it('reports every word class the configs screen used to put in the entry', () => {
    const dir = fixture({
      'index.html': '<script type="module" src="./assets/mini-1.js"></script>',
      'assets/mini-1.js': 'var labels="antizapret vpn wireguard amnezia awg proxy"',
    })

    expect(miniAppWordLeaks(dir).map((leak) => leak.word)).toEqual([
      'antizapret',
      'zapret',
      'vpn',
      'wireguard',
      'amnezia',
      'awg',
      'proxy',
    ])
  })

  it('always checks the page text and entry file names', () => {
    const dir = fixture({
      'index.html': '<title>OpenVPN</title><script type="module" src="./assets/tunnel-1.js"></script>',
      'assets/tunnel-1.js': 'var labels="Конфиги"',
    })

    const leaks = miniAppWordLeaks(dir)

    expect(leaks).toContainEqual({ where: 'index.html', word: 'openvpn' })
    expect(leaks).toContainEqual({ where: 'assets/tunnel-1.js (file name)', word: 'tunnel' })
  })

  it('ignores stop words in chunks that are not part of the entry closure', () => {
    const dir = fixture({
      'index.html': '<script type="module" src="./assets/mini-1.js"></script>',
      'assets/mini-1.js': 'var labels="Конфиги";import("./lazy-1.js")',
      'assets/lazy-1.js': 'var lazy="xray"',
    })

    expect(miniAppWordLeaks(dir)).toEqual([])
  })

  it('reports a missing page, a page without an entry script and a missing static import', () => {
    expect(entryGateProblems(fixture({ 'assets/a.js': '' }))).toEqual(['index.html is missing'])
    expect(entryGateProblems(fixture({ 'index.html': '<div id="root"></div>' }))).toEqual([
      'index.html has no entry script',
    ])
    expect(
      entryGateProblems(
        fixture({
          'index.html': '<script type="module" src="./assets/mini-1.js"></script>',
          'assets/mini-1.js': 'import{x}from"./gone.js"',
        }),
      ),
    ).toEqual(['assets/gone.js is missing (static import of index.html)'])
  })

  it('flags every stop word in the entry', () => {
    const dir = fixture({
      'index.html': '<script type="module" src="./assets/mini-1.js"></script>',
      'assets/mini-1.js': 'var labels="openvpn vpn wireguard"',
    })

    expect(entryWordLeaks(dir).map((leak) => leak.word)).toEqual(['openvpn', 'vpn', 'wireguard'])
  })

  it('runs as a CLI over a clean panel build', () => {
    const result = runCli([fixture(cleanPanel())])

    expect(result.code).toBe(0)
    expect(result.stdout).toContain('ok:')
  })

  it('exits 1 and names the word and the file on a leaking build', () => {
    const files = cleanPanel()
    files['assets/entry-1.js'] = 'var label="openvpn"'
    const result = runCli([fixture(files)])

    expect(result.code).toBe(1)
    expect(result.stderr).toContain('"openvpn" is visible without login in assets/entry-1.js')
  })

  it('exits 1 on a build without the manifest', () => {
    const result = runCli([fixture({ 'index.html': '<script src="./assets/a.js"></script>', 'assets/a.js': '' })])

    expect(result.code).toBe(1)
    expect(result.stderr).toContain('.vite/manifest.json is missing')
  })

  it('checks the Mini App entry with --mini-app', () => {
    const clean = fixture({
      'index.html': '<script type="module" src="./assets/mini-1.js"></script>',
      'assets/mini-1.js': 'var labels="Конфиги Настройки"',
    })
    const cleanRun = runCli([clean, '--mini-app'])
    expect(cleanRun.code).toBe(0)
    expect(cleanRun.stdout).toContain('public entry chunks')

    const leaky = fixture({
      'index.html': '<script type="module" src="./assets/mini-1.js"></script>',
      'assets/mini-1.js': 'var labels="xray"',
    })
    const leakyRun = runCli([leaky, '--mini-app'])
    expect(leakyRun.code).toBe(1)
    expect(leakyRun.stderr).toContain('"xray" is visible without login in assets/mini-1.js')
  })
})

describe('build order', () => {
  it('runs the bundle gate before replacing the served build', () => {
    const pkg = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8')) as {
      scripts: Record<string, string>
    }

    for (const script of ['build', 'build:tg-mini'] as const) {
      const command = pkg.scripts[script]
      const check = command.indexOf('check-entry-chunks.mjs')
      expect(check, `${script} must run check-entry-chunks.mjs`).toBeGreaterThan(-1)
      expect(check, `${script} must check before swap`).toBeLessThan(command.indexOf('swap-build.mjs'))
    }
    expect(pkg.scripts.build).toContain('check-entry-chunks.mjs dist.next')
    expect(pkg.scripts['build:tg-mini']).toContain('check-entry-chunks.mjs ../backend/app/static/tg_mini.next --mini-app')
  })
})
