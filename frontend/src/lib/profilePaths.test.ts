import { describe, expect, it } from 'vitest'
import { isAzProfileVariant, isVpnProfileVariant } from './profilePaths'

const cases: Array<{ path: string; variant: string; az: boolean; vpn: boolean }> = [
  {
    path: '/root/antizapret/client/openvpn/antizapret-udp/client.ovpn',
    variant: 'antizapret-udp',
    az: true,
    vpn: false,
  },
  {
    path: '/root/antizapret/client/openvpn/antizapret/client.ovpn',
    variant: 'antizapret',
    az: true,
    vpn: false,
  },
  {
    path: '/root/antizapret/client/amneziawg/vpn-awg.conf',
    variant: 'vpn-awg',
    az: false,
    vpn: true,
  },
  {
    path: '/root/antizapret/client/wireguard/vpn/client.conf',
    variant: 'vpn',
    az: false,
    vpn: true,
  },
  { path: '/root/antizapret/setup', variant: '', az: false, vpn: false },
  {
    path: 'C:\\root\\antizapret\\client\\openvpn\\antizapret-udp\\client.ovpn',
    variant: '',
    az: true,
    vpn: false,
  },
]

describe('profilePaths', () => {
  for (const item of cases) {
    it(`classifies ${item.path || item.variant}`, () => {
      expect(isAzProfileVariant(item.variant, item.path)).toBe(item.az)
      expect(isVpnProfileVariant(item.variant, item.path)).toBe(item.vpn)
    })
  }

  it('never reports the same profile as both AZ and VPN', () => {
    for (const item of cases) {
      expect(isAzProfileVariant(item.variant, item.path) && isVpnProfileVariant(item.variant, item.path)).toBe(
        false,
      )
    }
  })
})
