import { afterEach, describe, expect, it, vi } from 'vitest'

import configFactory from '../vite.config'

type ProxyEntry = { target?: string }
type ResolvedConfig = {
  build: { outDir: string }
  server: { proxy: Record<string, ProxyEntry> }
}

const factory = configFactory as unknown as (env: { mode: string; command: 'serve' | 'build' }) => ResolvedConfig

function config(mode = 'test'): ResolvedConfig {
  return factory({ mode, command: 'serve' })
}

afterEach(() => {
  vi.unstubAllEnvs()
})

describe('build output', () => {
  it('never defaults to the directory the panel serves', () => {
    expect(config('test').build.outDir).toBe('dist.next')
    expect(config('tg-mini').build.outDir).toBe('../backend/app/static/tg_mini.next')
  })
})

describe('dev proxy', () => {
  it('targets the default backend port and follows VITE_DEV_BACKEND_PORT', () => {
    const rows: Array<[string | null, string]> = [
      [null, 'http://127.0.0.1:8000'],
      ['8443', 'http://127.0.0.1:8443'],
      ['not-a-port', 'http://127.0.0.1:8000'],
    ]

    for (const [port, target] of rows) {
      vi.unstubAllEnvs()
      if (port !== null) vi.stubEnv('VITE_DEV_BACKEND_PORT', port)
      expect(config().server.proxy['/api']?.target, `port=${port ?? 'default'}`).toBe(target)
    }
  })

  it('proxies the API under ACCESS_PATH too', () => {
    vi.stubEnv('VITE_ACCESS_PATH', '/panel/')
    const proxy = config().server.proxy
    expect(proxy['/panel/api']?.target).toBe('http://127.0.0.1:8000')
    expect(proxy['/panel//api']).toBeUndefined()
  })
})
