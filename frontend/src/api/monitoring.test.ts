import { describe, expect, it, vi } from 'vitest'

const http = vi.hoisted(() => ({ apiFetch: vi.fn(async () => ({})) }))
vi.mock('./http', () => http)

const api = await import('./monitoring')

describe('getConnectionHistory', () => {
  it('passes ha_mode to the backend', async () => {
    http.apiFetch.mockClear()

    await api.getConnectionHistory('6h', 'all', 'raw')

    const [path] = http.apiFetch.mock.calls[0] as unknown as [string]
    expect(path).toBe('/monitoring/connection-history?period=6h&scope=all&ha_mode=raw')
  })

  it('defaults ha_mode to dedupe', async () => {
    http.apiFetch.mockClear()

    await api.getConnectionHistory('1h', 'all')

    const [path] = http.apiFetch.mock.calls[0] as unknown as [string]
    expect(path).toBe('/monitoring/connection-history?period=1h&scope=all&ha_mode=dedupe')
  })
})
