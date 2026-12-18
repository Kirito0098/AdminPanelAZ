// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import CreateConfigDialog from '@/tg-mini/components/CreateConfigDialog'

const originalTz = process.env.TZ

const api = vi.hoisted(() => ({
  createConfig: vi.fn(async () => ({})),
  setClientAccessUntil: vi.fn(async () => ({})),
  openvpnSetTrafficLimit: vi.fn(async () => ({})),
  wgSetTrafficLimit: vi.fn(async () => ({})),
  awg2SetTrafficLimit: vi.fn(async () => ({})),
}))

vi.mock('@/api/configs', () => ({ createConfig: api.createConfig }))
vi.mock('@/api/unlockCodes', () => ({ setClientAccessUntil: api.setClientAccessUntil }))
vi.mock('@/api/vpnAccess', () => ({
  openvpnSetTrafficLimit: api.openvpnSetTrafficLimit,
  wgSetTrafficLimit: api.wgSetTrafficLimit,
  awg2SetTrafficLimit: api.awg2SetTrafficLimit,
}))

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList,
)

function dialog(props: { openvpnEnabled: boolean; wireguardEnabled: boolean; awg2Enabled: boolean }) {
  return (
    <CreateConfigDialog
      open
      onOpenChange={() => {}}
      isAdmin
      currentUserId={1}
      quota={null}
      users={[]}
      onCreated={() => {}}
      {...props}
    />
  )
}

beforeEach(() => {
  api.createConfig.mockClear()
})

afterEach(() => {
  cleanup()
  process.env.TZ = originalTz
  vi.useRealTimers()
})

describe('CreateConfigDialog protocol selection', () => {
  it('intersects the selection when a background feature refresh changes the set', async () => {
    const view = render(dialog({ openvpnEnabled: true, wireguardEnabled: true, awg2Enabled: false }))

    fireEvent.click(screen.getByRole('button', { name: /OpenVPN/ }))
    view.rerender(dialog({ openvpnEnabled: false, wireguardEnabled: true, awg2Enabled: true }))

    fireEvent.change(screen.getByLabelText('Имя конфига'), { target: { value: 'ivan' } })
    fireEvent.click(screen.getByRole('button', { name: 'Создать' }))

    await waitFor(() => expect(api.createConfig).toHaveBeenCalledTimes(1))
    expect(api.createConfig).toHaveBeenCalledWith(
      expect.objectContaining({ client_name: 'ivan', vpn_type: 'wireguard' }),
    )
  })
})

describe('CreateConfigDialog access date', () => {
  it('limits «Доступ до» by the local date, not by the UTC date', () => {
    process.env.TZ = 'America/New_York'
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-13T02:00:00Z'))

    render(dialog({ openvpnEnabled: true, wireguardEnabled: true, awg2Enabled: false }))

    const input = document.querySelector('#tg-mini-access-until') as HTMLInputElement
    expect(input.type).toBe('date')
    expect(input.min).toBe('2026-12-12')
  })
})
