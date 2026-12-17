import { describe, expect, it } from 'vitest'
import type { PortalMetaResponse } from '@/api/portal'
import { normalizePortalNodes, portalStatusForProtocol } from './portalNodes'

const blocked = {
  status: 'blocked',
  status_label: 'Заблокирована',
  expires_at: null,
  expires_label: 'Бессрочно',
  traffic_used_bytes: 2048,
  traffic_limit_bytes: null,
  traffic_label: '2 KiB / ∞',
}

const active = {
  status: 'active',
  status_label: 'Активна',
  expires_at: '2030-01-01T00:00:00Z',
  expires_label: '29 дн. (до 01.01.2030)',
  traffic_used_bytes: 4096,
  traffic_limit_bytes: 5 * 1024 ** 3,
  traffic_label: '4 KiB / 5.00 GiB',
}

const client = {
  node_id: 1,
  client_name: 'alice',
  protocols: ['openvpn', 'wireguard'],
  files: [],
  status: blocked,
  status_by_protocol: { openvpn: blocked, wireguard: active },
}

describe('portalStatusForProtocol', () => {
  it('возвращает статус выбранного протокола и маппит amneziawg на wireguard', () => {
    expect(portalStatusForProtocol(client, 'openvpn')).toEqual(blocked)
    expect(portalStatusForProtocol(client, 'wireguard')).toEqual(active)
    expect(portalStatusForProtocol(client, 'amneziawg')).toEqual(active)
  })

  it('падает назад на общий статус для старого бэкенда', () => {
    expect(portalStatusForProtocol({ ...client, status_by_protocol: undefined }, 'wireguard')).toEqual(blocked)
  })

  it('normalizePortalNodes сохраняет статусы по протоколам клиентской ссылки', () => {
    const meta = {
      kind: 'client',
      node_id: 1,
      client_name: 'alice',
      brand_title: 'Подключение',
      unlock_codes_enabled: false,
      protocols: client.protocols,
      files: [],
      status: blocked,
      status_by_protocol: { openvpn: blocked, wireguard: active },
    } as PortalMetaResponse
    const nodes = normalizePortalNodes(meta)
    expect(nodes[0].clients[0].status_by_protocol).toEqual({ openvpn: blocked, wireguard: active })
  })
})
