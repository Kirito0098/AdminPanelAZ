import { describe, expect, it } from 'vitest'
import { getProfileDownloadFilename, openvpnTransportFromName } from './profileDownloadName'
import type { VpnConfig } from '@/types'

type ProfileFile = VpnConfig['profile_files'][number]

function openvpnFile(variant: string, path: string): ProfileFile {
  return {
    protocol: 'openvpn',
    variant,
    path,
    filename: path.split('/').pop() || '',
  }
}

describe('openvpnTransportFromName', () => {
  it('recognizes the backend transport suffixes and extension', () => {
    expect(openvpnTransportFromName('antizapret-udp')).toBe('udp')
    expect(openvpnTransportFromName('vpn-tcp')).toBe('tcp')
    expect(openvpnTransportFromName('AZ-work-udp.ovpn')).toBe('udp')
    expect(openvpnTransportFromName('VPN-work-tcp.ovpn')).toBe('tcp')
    expect(openvpnTransportFromName('AZ-work.ovpn')).toBeNull()
    expect(openvpnTransportFromName('antizapret')).toBeNull()
    expect(openvpnTransportFromName(null)).toBeNull()
  })
})

describe('getProfileDownloadFilename', () => {
  it('matches the backend build_profile_download_filename contract', () => {
    expect(
      getProfileDownloadFilename('work', {
        protocol: 'openvpn',
        variant: 'antizapret',
        path: '/root/antizapret/client/openvpn/antizapret/antizapret-work-(198.51.100.7).ovpn',
        filename: 'antizapret-work-(198.51.100.7).ovpn',
      }),
    ).toBe('AZ-work.ovpn')
    expect(
      getProfileDownloadFilename('work', {
        protocol: 'openvpn',
        variant: 'antizapret-udp',
        path: '/root/antizapret/client/openvpn/antizapret-udp/antizapret-work-(198.51.100.7)-udp.ovpn',
        filename: 'antizapret-work-(198.51.100.7)-udp.ovpn',
      }),
    ).toBe('AZ-work-udp.ovpn')
    expect(
      getProfileDownloadFilename('work', {
        protocol: 'openvpn',
        variant: 'vpn-tcp',
        path: '/root/antizapret/client/openvpn/vpn-tcp/vpn-work-(vpn.example.com)-tcp.ovpn',
        filename: 'vpn-work-(vpn.example.com)-tcp.ovpn',
      }),
    ).toBe('VPN-work-tcp.ovpn')
  })

  it('handles client names with underscores and hyphens like the backend', () => {
    expect(
      getProfileDownloadFilename('client_01-a', openvpnFile('antizapret-udp', '/root/antizapret/client/openvpn/antizapret-udp/antizapret-client_01-a-(198.51.100.7)-udp.ovpn')),
    ).toBe('AZ-client_01-a-udp.ovpn')
    expect(
      getProfileDownloadFilename('work-udp', openvpnFile('antizapret-udp', '/root/antizapret/client/openvpn/antizapret-udp/antizapret-work-udp-(198.51.100.7)-udp.ovpn')),
    ).toBe('AZ-work-udp-udp.ovpn')
  })
})
