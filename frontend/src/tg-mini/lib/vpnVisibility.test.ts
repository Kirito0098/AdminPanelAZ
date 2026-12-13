import { describe, expect, it } from 'vitest'

import {
  featureEnabledProtocols,
  isVpnTypeVisibleInPolicy,
  protocolFilterForVpnType,
  protocolFiltersForPolicy,
} from '@/tg-mini/lib/vpnVisibility'
import type { VisibleVpnProfilesPolicy } from '@/types'

function policy(overrides: Partial<VisibleVpnProfilesPolicy> = {}): VisibleVpnProfilesPolicy {
  return {
    routes: ['antizapret', 'vpn'],
    protocols: [],
    openvpn_groups: [],
    ...overrides,
  }
}

// Зеркало backend/app/services/vpn_profile_visibility.py::can_create_vpn_type.
describe('isVpnTypeVisibleInPolicy', () => {
  it('lets an admin see every protocol', () => {
    const empty = policy()
    expect(isVpnTypeVisibleInPolicy('openvpn', empty, true)).toBe(true)
    expect(isVpnTypeVisibleInPolicy('amneziawg2', empty, true)).toBe(true)
    expect(isVpnTypeVisibleInPolicy('unknown', empty, true)).toBe(true)
  })

  it('treats a missing policy as "everything visible"', () => {
    expect(isVpnTypeVisibleInPolicy('openvpn', null, false)).toBe(true)
    expect(isVpnTypeVisibleInPolicy('wireguard', undefined, false)).toBe(true)
  })

  it('requires an OpenVPN group besides the protocol flag', () => {
    expect(
      isVpnTypeVisibleInPolicy('openvpn', policy({ protocols: ['openvpn'] }), false),
    ).toBe(false)
    expect(
      isVpnTypeVisibleInPolicy(
        'openvpn',
        policy({ protocols: ['openvpn'], openvpn_groups: ['group-1'] }),
        false,
      ),
    ).toBe(true)
  })

  it('counts amneziawg as WireGuard but not the other way around', () => {
    const awg15 = policy({ protocols: ['amneziawg'] })
    expect(isVpnTypeVisibleInPolicy('wireguard', awg15, false)).toBe(true)
    expect(isVpnTypeVisibleInPolicy('openvpn', awg15, false)).toBe(false)
    expect(isVpnTypeVisibleInPolicy('amneziawg2', awg15, false)).toBe(false)
  })

  it('shows AmneziaWG 2.0 only when its own protocol is allowed', () => {
    const awg2 = policy({ protocols: ['amneziawg2'] })
    expect(isVpnTypeVisibleInPolicy('amneziawg2', awg2, false)).toBe(true)
    expect(isVpnTypeVisibleInPolicy('wireguard', awg2, false)).toBe(false)
  })

  it('hides an unknown vpn type', () => {
    expect(isVpnTypeVisibleInPolicy('xray', policy(), false)).toBe(false)
  })
})

describe('protocolFiltersForPolicy', () => {
  it('always keeps "all" and follows canonical order', () => {
    expect(protocolFiltersForPolicy(null, false)).toEqual([
      'all',
      'openvpn',
      'wireguard',
      'amneziawg2',
    ])
  })

  it('drops protocols the policy hides', () => {
    expect(protocolFiltersForPolicy(policy({ protocols: ['wireguard'] }), false)).toEqual([
      'all',
      'wireguard',
    ])
  })
})

describe('featureEnabledProtocols', () => {
  it('defaults OpenVPN and WireGuard to enabled when the key is absent', () => {
    expect(featureEnabledProtocols({})).toEqual(['openvpn', 'wireguard'])
    expect(featureEnabledProtocols(null)).toEqual(['openvpn', 'wireguard'])
  })

  it('honours explicit OpenVPN disable', () => {
    expect(featureEnabledProtocols({ openvpn: false })).toEqual(['wireguard'])
  })

  it('treats the amneziawg module as WireGuard availability', () => {
    expect(featureEnabledProtocols({ wireguard: false, amneziawg: true })).toEqual([
      'openvpn',
      'wireguard',
    ])
  })

  it('shows AmneziaWG 2.0 only when awg2 is on', () => {
    expect(featureEnabledProtocols({ awg2: true })).toEqual([
      'openvpn',
      'wireguard',
      'amneziawg2',
    ])
  })
})

describe('protocolFilterForVpnType', () => {
  it('maps raw vpn types to list filters', () => {
    expect(protocolFilterForVpnType('amneziawg')).toBe('wireguard')
    expect(protocolFilterForVpnType('openvpn')).toBe('openvpn')
    expect(protocolFilterForVpnType('unknown')).toBeNull()
  })
})
