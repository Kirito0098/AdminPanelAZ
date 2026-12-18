import { describe, expect, it, vi } from 'vitest'

const http = vi.hoisted(() => ({ apiFetch: vi.fn(async () => ({})) }))
vi.mock('./http', () => http)

const api = await import('./monitoring')

describe('getConnectionHistory', () => {
  it('passes ha_mode to the backend and defaults it to dedupe', async () => {
    const rows: Array<[Parameters<typeof api.getConnectionHistory>, string]> = [
      [['6h', 'all', 'raw'], '/monitoring/connection-history?period=6h&scope=all&ha_mode=raw'],
      [['1h', 'all'], '/monitoring/connection-history?period=1h&scope=all&ha_mode=dedupe'],
    ]

    for (const [args, path] of rows) {
      http.apiFetch.mockClear()

      await api.getConnectionHistory(...args)

      const [sent] = http.apiFetch.mock.calls[0] as unknown as [string]
      expect(sent).toBe(path)
    }
  })
})
