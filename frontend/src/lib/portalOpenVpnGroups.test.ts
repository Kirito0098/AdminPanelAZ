import { describe, expect, it } from 'vitest'
import type { PortalFileMeta } from '@/api/portal'
import {
  defaultTransport,
  groupOpenVpnFiles,
  openvpnFamilyKey,
  openvpnTransportOf,
} from './portalOpenVpnGroups'

const file = (filename: string): PortalFileMeta => ({
  file_id: filename,
  label: filename,
  filename,
  vpn_type: 'openvpn',
  download_url: `/dl/${filename}`,
})

describe('portalOpenVpnGroups', () => {
  it('detects transports from the file name', () => {
    expect(openvpnTransportOf(file('AZ-test1-udp.ovpn'))).toBe('udp')
    expect(openvpnTransportOf(file('AZ-test1-tcp.ovpn'))).toBe('tcp')
    expect(openvpnTransportOf(file('VPN-test1.ovpn'))).toBe('both')
  })

  it('builds a family key without transport and extension', () => {
    expect(openvpnFamilyKey(file('AZ-test1-udp.ovpn'))).toBe('AZ-test1')
    expect(openvpnFamilyKey(file('VPN-test1.ovpn'))).toBe('VPN-test1')
  })

  it('merges udp and tcp into one family, defaulting to udp', () => {
    const groups = groupOpenVpnFiles([
      file('AZ-test1-tcp.ovpn'),
      file('AZ-test1-udp.ovpn'),
    ])
    expect(groups).toHaveLength(1)
    expect(groups[0]?.byTransport.udp?.filename).toBe('AZ-test1-udp.ovpn')
    expect(groups[0]?.byTransport.tcp?.filename).toBe('AZ-test1-tcp.ovpn')
    expect(defaultTransport(groups[0]!)).toBe('udp')
  })

  it('keeps a file without a transport suffix as both', () => {
    const groups = groupOpenVpnFiles([file('VPN-x.ovpn')])
    expect(groups[0]?.byTransport.both?.filename).toBe('VPN-x.ovpn')
    expect(defaultTransport(groups[0]!)).toBe('both')
  })

  it('sorts AZ families before VPN ones and keeps unknown keys last', () => {
    const groups = groupOpenVpnFiles([
      file('misc.ovpn'),
      file('VPN-b.ovpn'),
      file('AZ-b.ovpn'),
      file('AZ-a.ovpn'),
    ])
    expect(groups.map((group) => group.key)).toEqual(['AZ-a', 'AZ-b', 'VPN-b', 'misc'])
  })
})
