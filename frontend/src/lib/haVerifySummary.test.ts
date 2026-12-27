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
    expect(view.replicas[0].ok).toBe(true)
    expect(view.nextStep).toBeTruthy()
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
    const mismatch = view.replicas[0].mismatches[0]
    expect(mismatch.title.length).toBeGreaterThan(0)
    const details = mismatch.details.join(' ')
    expect(details).toContain('1')
    expect(details).toContain('ivan')
    expect(details).toContain('ivan.ovpn')
    expect(details).toContain('0A1B')
    expect(view.nextStep).toBeTruthy()
  })

  it('keeps a ready group ready and warns about a primary .ovpn certificate', () => {
    const result: NodeSyncVerifyResult = {
      ...readyResult(),
      ready: true,
      summary: 'Готово к DNS-переключению. Предупреждение: сертификаты в .ovpn — затронуто клиентов: 1',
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

    expect(view.variant).toBe('success')
    expect(view.replicas[0].ok).toBe(true)
    expect(view.primaryProfileIssues).toHaveLength(1)
    const details = view.primaryProfileIssues?.[0].details.join(' ') ?? ''
    expect(details).toContain('1')
    expect(details).toContain('petr')
    expect(details).toContain('petr.ovpn')
    expect(view.description).toContain('1')
  })

  it('warns about replica .ovpn certificates without making the replica different', () => {
    const result: NodeSyncVerifyResult = {
      ...readyResult(),
      ready: true,
      summary: 'Готово к DNS-переключению. Предупреждение: сертификаты в .ovpn — затронуто клиентов: 1',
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

    const view = parseHaVerifyResult(result, 'main', 'auto')

    expect(view.variant).toBe('success')
    expect(view.replicas[0].ok).toBe(true)
    expect(view.replicas[0].mismatches).toHaveLength(0)
    expect(view.replicas[0].summary).toContain('1')
    expect(view.description).toContain('1')
    expect(view.nextStep).toBeTruthy()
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

  it.each([
    ['replica_change', 'manual_full', true],
    ['antizapret_settings', 'auto', true],
    ['host_settings', 'manual_full', false],
    ['openvpn_clients', 'auto', false],
  ])('offers a settings retry for %s in %s: %s', (kind, mode, expected) => {
    const result: NodeSyncVerifyResult = {
      ...readyResult(),
      ready: false,
      replicas: [{ node_id: 2, node_name: 'replica-1', online: true, mismatches: [{ kind }] }],
    }

    expect(parseHaVerifyResult(result, 'main', mode).canRetrySettings).toBe(expected)
  })
})
