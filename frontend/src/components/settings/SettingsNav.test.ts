import { describe, expect, it } from 'vitest'
import { getVisibleNavGroups, isSectionAvailable } from './SettingsNav'

const idsFor = (groups: ReturnType<typeof getVisibleNavGroups>) =>
  groups.flatMap((group) => group.items.map((item) => item.id))

describe('SettingsNav config_delivery gate', () => {
  it('keeps VPN profile delivery when OpenVPN is off but qr_downloads is on', () => {
    const ids = idsFor(getVisibleNavGroups(true, () => true, (key) => key !== 'openvpn'))
    expect(ids).toContain('config_delivery')
  })

  it('hides VPN profile delivery when qr_downloads is off', () => {
    const ids = idsFor(getVisibleNavGroups(true, () => true, (key) => key !== 'qr_downloads'))
    expect(ids).not.toContain('config_delivery')
  })

  it('keeps the section reachable by direct URL under the same gate', () => {
    expect(
      isSectionAvailable('config_delivery', true, () => true, (key) => key !== 'openvpn'),
    ).toBe(true)
    expect(
      isSectionAvailable('config_delivery', true, () => true, (key) => key !== 'qr_downloads'),
    ).toBe(false)
  })

  it('still hides every admin section from non-admins', () => {
    expect(isSectionAvailable('config_delivery', false, () => true, () => true)).toBe(false)
  })
})
