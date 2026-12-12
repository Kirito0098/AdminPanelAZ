import { describe, expect, it } from 'vitest'
import { parseHaVerifyResult } from '@/lib/haVerifySummary'
import type { NodeSyncVerifyResult } from '@/types'

function readyResult(): NodeSyncVerifyResult {
  return {
    ready: true,
    shared_domain: 'vpn.example.com',
    shared_domain_wireguard: 'vpn.example.com',
    primary_node_id: 1,
    summary: 'Готово к DNS-переключению',
    replicas: [{ node_id: 2, node_name: 'replica-1', online: true, mismatches: [] }],
  }
}

describe('parseHaVerifyResult', () => {
  it('shows a ready group with the DNS next step', () => {
    const view = parseHaVerifyResult(readyResult(), 'main', 'auto')

    expect(view.variant).toBe('success')
    expect(view.title).toBe('Готово к DNS-переключению')
    expect(view.replicas[0].ok).toBe(true)
    expect(view.nextStep).toContain('DNS')
  })

  it('renders certificate issues from a replica mismatch', () => {
    const result: NodeSyncVerifyResult = {
      ...readyResult(),
      ready: false,
      summary: 'Расхождения между основным узлом и репликой',
      replicas: [
        {
          node_id: 2,
          node_name: 'replica-1',
          online: true,
          mismatches: [
            {
              kind: 'openvpn_profile_certs',
              issues: [
                {
                  client_name: 'ivan',
                  path: '/root/antizapret/client/ivan.ovpn',
                  filename: 'ivan.ovpn',
                  serial_hex: '0A1B',
                  status: 'expired',
                },
              ],
            },
          ],
        },
      ],
      openvpn_profile_certs: {
        ready: false,
        primary_issues: [],
        replica_issues: {
          '2': [
            {
              client_name: 'ivan',
              path: '/root/antizapret/client/ivan.ovpn',
              filename: 'ivan.ovpn',
              serial_hex: '0A1B',
              status: 'expired',
            },
          ],
        },
      },
    }

    const view = parseHaVerifyResult(result, 'main', 'manual_full')

    expect(view.variant).toBe('warning')
    expect(view.replicas[0].mismatches[0].title).toBe('Недействительный сертификат в .ovpn')
    expect(view.replicas[0].mismatches[0].details[0]).toBe(
      'ivan: ivan.ovpn — сертификат истёк (0A1B)',
    )
    expect(view.nextStep).toContain('Синхронизировать')
  })

  it('renders primary profile issues separately', () => {
    const result: NodeSyncVerifyResult = {
      ...readyResult(),
      ready: false,
      openvpn_profile_certs: {
        ready: false,
        primary_issues: [
          {
            client_name: 'petr',
            path: '/root/antizapret/client/petr.ovpn',
            filename: 'petr.ovpn',
            serial_hex: null,
            status: 'revoked',
          },
        ],
        replica_issues: {},
      },
    }

    const view = parseHaVerifyResult(result, 'main', 'auto')

    expect(view.primaryProfileIssues).toHaveLength(1)
    expect(view.primaryProfileIssues?.[0].details[0]).toBe(
      'petr: petr.ovpn — сертификат отозван',
    )
  })

  it('asks to restore an offline replica first', () => {
    const result: NodeSyncVerifyResult = {
      ...readyResult(),
      ready: false,
      replicas: [{ node_id: 2, node_name: 'replica-1', online: false, mismatches: [] }],
    }

    const view = parseHaVerifyResult(result, 'main', 'auto')

    expect(view.replicas[0].ok).toBe(true)
    expect(view.nextStep).toContain('replica-1')
  })
})
