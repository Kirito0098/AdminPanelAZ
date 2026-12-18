import { describe, expect, it } from 'vitest'
import { configMatchesTab } from './configCardUtils'
import type { VpnConfig } from '@/types'

function config(partial: Partial<VpnConfig>): VpnConfig {
  return {
    id: 1,
    client_name: 'ivan',
    vpn_type: 'wireguard',
    owner_id: 1,
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
    profile_files: [],
    ...partial,
  } as VpnConfig
}

function profile(protocol: 'wireguard' | 'amneziawg'): VpnConfig['profile_files'][number] {
  return {
    filename: `${protocol}.conf`,
    path: `/client/${protocol}.conf`,
    protocol,
    variant: 'vpn',
  }
}

describe('configMatchesTab profile files', () => {
  it('does not put a wireguard config with unloaded profiles into the amneziawg tab', () => {
    const item = config({ vpn_type: 'wireguard', profile_files: [] })

    expect(configMatchesTab(item, 'wireguard')).toBe(true)
    expect(configMatchesTab(item, 'amneziawg')).toBe(false)
  })

  it('routes loaded profiles by their protocol', () => {
    const awg = config({ profile_files: [profile('amneziawg')] })
    const wg = config({ id: 2, profile_files: [profile('wireguard')] })

    expect(configMatchesTab(awg, 'amneziawg')).toBe(true)
    expect(configMatchesTab(awg, 'wireguard')).toBe(false)
    expect(configMatchesTab(wg, 'amneziawg')).toBe(false)
    expect(configMatchesTab(wg, 'wireguard')).toBe(true)
  })
})
