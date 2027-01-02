// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  createConfig: vi.fn(async () => ({ id: 1 })),
  setClientAccessUntil: vi.fn(async () => ({})),
}))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  ...api,
}))

vi.mock('@/context/ProgressContext', () => ({ useProgress: () => ({ trackBackgroundTask: vi.fn() }) }))

import CreateClientDialog from '@/components/dashboard/CreateClientDialog'

function renderDialog(awg2Installed: boolean) {
  const props = {
    open: true,
    onOpenChange: vi.fn(),
    openvpnEnabled: true,
    wireguardEnabled: true,
    awg2CreateEnabled: true,
    awg2Installed,
    isAdmin: true,
    currentUserId: 1,
    panelUsers: [],
    haReplicaReadonly: false,
    onCreated: vi.fn(async () => {}),
    onSuccess: vi.fn(),
    onError: vi.fn(),
    onWarning: vi.fn(),
    onInfo: vi.fn(),
    withProgress: <T,>(fn: () => Promise<T>) => fn(),
  }
  return render(<CreateClientDialog {...props} />)
}

beforeEach(() => {
  api.createConfig.mockClear()
  api.setClientAccessUntil.mockClear()
})

afterEach(() => {
  cleanup()
})

describe('CreateClientDialog выбор конфигураций', () => {
  it('изменение набора доступных протоколов не сбрасывает выбор', async () => {
    const { rerender } = renderDialog(false)

    const name = (await screen.findByLabelText('Имя профиля')) as HTMLInputElement
    fireEvent.change(name, { target: { value: 'ivan' } })

    const wireguard = screen.getByRole('button', { name: /WG\/AWG 1\.5/ })
    expect(wireguard.getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(wireguard)
    expect(wireguard.getAttribute('aria-pressed')).toBe('false')

    rerender(
      <CreateClientDialog
        open
        onOpenChange={vi.fn()}
        openvpnEnabled
        wireguardEnabled
        awg2CreateEnabled
        awg2Installed
        isAdmin
        currentUserId={1}
        panelUsers={[]}
        haReplicaReadonly={false}
        onCreated={vi.fn(async () => {})}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onWarning={vi.fn()}
        onInfo={vi.fn()}
        withProgress={<T,>(fn: () => Promise<T>) => fn()}
      />,
    )

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /OpenVPN/ }).getAttribute('aria-pressed')).toBe('true')
    })
    expect(screen.getByRole('button', { name: /WG\/AWG 1\.5/ }).getAttribute('aria-pressed')).toBe('false')

    fireEvent.click(screen.getByRole('button', { name: 'Создать' }))

    await waitFor(() => expect(api.createConfig).toHaveBeenCalledTimes(1))
    expect(api.createConfig).toHaveBeenCalledWith(
      expect.objectContaining({ client_name: 'ivan', vpn_type: 'openvpn' }),
    )
  })
})

it('повторная отправка после частичной выдачи не создаёт повторно уже выданный профиль', async () => {
  api.createConfig.mockResolvedValueOnce({ id: 2 }).mockRejectedValueOnce(new Error())
  renderDialog(true)
  const name = document.getElementById('createClientName') as HTMLInputElement
  fireEvent.change(name, { target: { value: 'tablet' } })
  const form = name.form!
  fireEvent.submit(form)
  await waitFor(() => expect(name.disabled).toBe(true))
  await waitFor(() => expect(form.querySelector('button[type=submit]:disabled')).toBeNull())
  fireEvent.submit(form)
  await waitFor(() => expect(api.createConfig).toHaveBeenCalledTimes(4))
  for (const [index, vpn_type] of ['openvpn', 'wireguard', 'wireguard', 'amneziawg2'].entries()) {
    expect(api.createConfig).toHaveBeenNthCalledWith(
      index + 1,
      expect.objectContaining({ client_name: 'tablet', vpn_type }),
    )
  }
})
