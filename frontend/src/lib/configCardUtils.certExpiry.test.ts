import { describe, expect, it } from 'vitest'
import { getConfigStatus, matchesFilter } from './configCardUtils'
import type { VpnConfig } from '@/types'

const DAY_MS = 86_400_000

function openVpnConfig(certExpiresAt: string): VpnConfig {
  return {
    id: 1,
    client_name: 'openvpn-cert-expiry',
    vpn_type: 'openvpn',
    owner_id: null,
    cert_expires_at: certExpiresAt,
    expires_at: null,
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
    profile_files: [],
  }
}

function isoInDays(days: number): string {
  return new Date(Date.now() + days * DAY_MS).toISOString()
}

describe('OpenVPN certificate expiry filters', () => {
  it('puts a config into expiring/expired by cert_expires_at when access is unlimited', () => {
    const expiring = openVpnConfig(isoInDays(10))
    const expired = openVpnConfig(isoInDays(-1))

    expect(matchesFilter(expiring, 'openvpn', 'expiring')).toBe(true)
    expect(matchesFilter(expiring, 'openvpn', 'expired')).toBe(false)
    expect(matchesFilter(expired, 'openvpn', 'expired')).toBe(true)
    expect(matchesFilter(expired, 'openvpn', 'expiring')).toBe(false)
    expect(getConfigStatus(expiring, 'openvpn').variant).toBe('warning')
    expect(getConfigStatus(expired, 'openvpn').variant).toBe('destructive')
  })
})
