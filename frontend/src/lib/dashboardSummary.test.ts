import { describe, expect, it } from 'vitest'
import { buildDashboardSummary } from '@/lib/dashboardSummary'
import type { MonitoringOverview, VpnConfig } from '@/types'

function config(id: number, vpnType: VpnConfig['vpn_type']): VpnConfig {
  return {
    id,
    client_name: `client-${id}`,
    vpn_type: vpnType,
    owner_id: 1,
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
    profile_files: [],
  }
}

function overview(partial: Partial<MonitoringOverview>): MonitoringOverview {
  return {
    services: [],
    openvpn_clients: [],
    wireguard_peers: [],
    timestamp: '2026-01-01T00:00:00',
    ...partial,
  } as MonitoringOverview
}

describe('buildDashboardSummary', () => {
  it('counts AWG 2.0 configs so the caption adds up to the total', () => {
    const configs = [
      config(1, 'openvpn'),
      config(2, 'wireguard'),
      config(3, 'amneziawg2'),
      config(4, 'amneziawg2'),
    ]

    const summary = buildDashboardSummary(configs, null)

    expect(summary.total_configs).toBe(4)
    expect(summary.amneziawg2_configs).toBe(2)
    expect(summary.openvpn_configs + summary.wireguard_configs + summary.amneziawg2_configs).toBe(
      summary.total_configs,
    )
  })

  it('counts live AWG 2.0 peers separately from WireGuard', () => {
    const summary = buildDashboardSummary(
      [config(1, 'amneziawg2')],
      overview({
        amneziawg2_peers: [
          {
            interface: 'awg0',
            public_key: 'pk',
            allowed_ips: '10.0.0.2/32',
            endpoint: '1.2.3.4:51820',
            latest_handshake: new Date().toISOString(),
            transfer_rx: 0,
            transfer_tx: 0,
          },
        ],
      }),
    )

    expect(summary.connected_wireguard).toBe(0)
    expect(summary.connected_amneziawg2).toBe(1)
  })

  it('prefers the aggregate connected counters when the backend sends them', () => {
    const summary = buildDashboardSummary(
      [],
      overview({
        total_connected_openvpn: 3,
        total_connected_wireguard: 2,
        total_connected_amneziawg2: 4,
      }),
    )

    expect(summary.connected_openvpn).toBe(3)
    expect(summary.connected_wireguard).toBe(2)
    expect(summary.connected_amneziawg2).toBe(4)
  })

  it('keeps the AWG 2.0 counter when only AWG 2.0 peers are online', () => {
    const summary = buildDashboardSummary(
      [],
      overview({ total_connected_wireguard: 0, total_connected_amneziawg2: 2 }),
    )

    expect(summary.connected_wireguard).toBe(0)
    expect(summary.connected_amneziawg2).toBe(2)
  })

  it('uses the active node IP instead of all cluster IPs', () => {
    const summary = buildDashboardSummary(
      [],
      overview({
        node_id: 2,
        node_name: 'node-b',
        server_ip: '10.0.0.1, 10.0.0.2',
        nodes_summary: [
          {
            node_id: 1,
            node_name: 'node-a',
            server_ip: '10.0.0.1',
            status: 'online',
            connected_openvpn: 0,
            connected_wireguard: 0,
            active_services: 0,
            total_services: 0,
          },
          {
            node_id: 2,
            node_name: 'node-b',
            server_ip: '10.0.0.2',
            status: 'online',
            connected_openvpn: 0,
            connected_wireguard: 0,
            active_services: 0,
            total_services: 0,
          },
        ],
      }),
    )

    expect(summary.server_ip).toBe('10.0.0.2')
  })
})
