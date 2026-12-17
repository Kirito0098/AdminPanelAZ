import { describe, expect, it, vi } from 'vitest'

const http = vi.hoisted(() => ({ apiFetch: vi.fn(async () => ({})) }))
vi.mock('./http', () => http)

const api = await import('./vpnAccess')

interface Case {
  name: string
  call: () => Promise<unknown>
  path: string
  body?: Record<string, unknown>
}

const cases: Case[] = [
  {
    name: 'openvpnTempBlock',
    call: () => api.openvpnTempBlock('ivan', 7),
    path: '/client-access/openvpn/temp-block',
    body: { client_name: 'ivan', days: 7 },
  },
  {
    name: 'openvpnUnblock',
    call: () => api.openvpnUnblock('ivan'),
    path: '/client-access/openvpn/unblock',
    body: { client_name: 'ivan' },
  },
  {
    name: 'openvpnPermanentBlock',
    call: () => api.openvpnPermanentBlock('ivan'),
    path: '/client-access/openvpn/permanent-block',
    body: { client_name: 'ivan' },
  },
  {
    name: 'openvpnDisconnect with node',
    call: () => api.openvpnDisconnect('ivan', 7),
    path: '/client-access/openvpn/disconnect',
    body: { client_name: 'ivan', node_id: 7 },
  },
  {
    name: 'openvpnDisconnect without node',
    call: () => api.openvpnDisconnect('ivan'),
    path: '/client-access/openvpn/disconnect',
    body: { client_name: 'ivan' },
  },
  {
    name: 'wgSetExpiry',
    call: () => api.wgSetExpiry('ivan', 30, true, false),
    path: '/client-access/wireguard/set-expiry',
    body: { client_name: 'ivan', days: 30, extend: true, confirm_override: false },
  },
  {
    name: 'wgTempBlock',
    call: () => api.wgTempBlock('ivan', 3),
    path: '/client-access/wireguard/temp-block',
    body: { client_name: 'ivan', days: 3 },
  },
  {
    name: 'awg2TempBlock',
    call: () => (api as unknown as { awg2TempBlock: (c: string, d: number) => Promise<unknown> }).awg2TempBlock('ivan', 3),
    path: '/client-access/amneziawg2/temp-block',
    body: { client_name: 'ivan', days: 3 },
  },
]

describe('vpnAccess protocol paths', () => {
  for (const item of cases) {
    it(`${item.name} keeps its endpoint and body`, async () => {
      http.apiFetch.mockClear()
      await item.call()
      const [path, init] = http.apiFetch.mock.calls[0] as unknown as [string, RequestInit]
      expect(path).toBe(item.path)
      expect(init?.method).toBe('POST')
      if (item.body) {
        expect(JSON.parse(String(init?.body))).toEqual(item.body)
      }
    })
  }

  it('keeps the wireguard and amneziawg2 protocol segments distinct', async () => {
    http.apiFetch.mockClear()
    const vpn = api as unknown as Record<string, (client: string) => Promise<unknown>>
    await vpn.wgUnblock('a')
    await vpn.awg2Unblock('a')
    const calls = http.apiFetch.mock.calls as unknown as Array<[string]>
    const paths = calls.map((call) => call[0])
    expect(paths).toEqual(['/client-access/wireguard/unblock', '/client-access/amneziawg2/unblock'])
  })
})

describe('getClientPolicies', () => {
  it('sends client names in a POST body instead of a long query string', async () => {
    http.apiFetch.mockClear()
    await api.getClientPolicies('ivan, petr', '7')

    expect(http.apiFetch).toHaveBeenCalledWith('/client-access/policies', {
      method: 'POST',
      body: JSON.stringify({ clients: ['ivan', 'petr'], traffic_period: '7' }),
    })
  })

  it('works for a single client and omits an absent period', async () => {
    http.apiFetch.mockClear()
    await api.getClientPolicies('ivan')

    expect(http.apiFetch).toHaveBeenCalledWith('/client-access/policies', {
      method: 'POST',
      body: JSON.stringify({ clients: ['ivan'] }),
    })
  })
})
