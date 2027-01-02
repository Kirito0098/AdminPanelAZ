// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import DnsServersCard from './DnsServersCard'
import type { DnsServersState } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getDnsServers: vi.fn(),
  applyDnsServers: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
const progress = vi.hoisted(() => ({ trackBackgroundTask: vi.fn() }))
const confirmState = vi.hoisted(() => ({ options: null as null | { onConfirm: () => Promise<void> } }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({ useProgress: () => progress }))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({
    confirm: (options: { onConfirm: () => Promise<void> }) => {
      confirmState.options = options
    },
    dialogProps: {},
  }),
}))
vi.mock('@/components/shared/ConfirmDialog', () => ({ ConfirmDialogHost: () => null }))
function state(): DnsServersState {
  return {
    supported: true,
    antizapret: '1',
    vpn: '2',
    antizapret_options: [
      { value: '1', label: 'Cloudflare' },
      { value: '2', label: 'Quad9' },
    ],
    vpn_options: [
      { value: '1', label: 'Cloudflare' },
      { value: '2', label: 'Quad9' },
    ],
    warnings: [],
    restarted: [],
  }
}

beforeEach(() => {
  confirmState.options = null
  api.getDnsServers.mockReset()
  api.getDnsServers.mockResolvedValue(state())
  api.applyDnsServers.mockReset()
  notif.success.mockReset()
  notif.warning.mockReset()
  notif.error.mockReset()
  progress.trackBackgroundTask.mockReset()
})

afterEach(cleanup)

describe('DnsServersCard: предупреждения после применения', () => {
  it.each([
    { appliedVpn: '2', disabled: false, allowed: false },
    { appliedVpn: '1', disabled: false, allowed: true },
    { appliedVpn: '1', disabled: true, allowed: false },
  ])(
    'наследование первого набора, применён DNS $appliedVpn, чтение $disabled',
    async ({ appliedVpn, disabled, allowed }) => {
      api.getDnsServers.mockResolvedValue({
        ...state(),
        vpn: '1',
        applied_antizapret: '1',
        applied_vpn_dns: appliedVpn,
      })
      render(<DnsServersCard activeNodeId={1} nodeName="node-a" disabled={disabled} />)
      await screen.findAllByRole('radio')
      fireEvent.click(screen.getByRole('button', { name: /DNS/ }))
      expect(Boolean(confirmState.options)).toBe(allowed)
      expect(api.applyDnsServers).not.toHaveBeenCalled()
    },
  )

  it('расхождение setup с резолвером показывается предупреждением, а не ошибкой', async () => {
    const warning = 'В setup выбран DNS 1, а в kresd.conf — 2'
    api.applyDnsServers.mockResolvedValue({ ...state(), warnings: [warning] })
    render(<DnsServersCard activeNodeId={1} nodeName="node-a" />)

    const [option] = await screen.findAllByRole('radio', { name: 'Quad9', checked: false })
    fireEvent.click(option)
    fireEvent.click(screen.getAllByRole('button', { name: /DNS/ })[0])
    await waitFor(() => expect(confirmState.options).not.toBeNull())
    await confirmState.options?.onConfirm()

    await waitFor(() => expect(notif.warning).toHaveBeenCalledWith(warning))
    expect(notif.error).not.toHaveBeenCalled()
  })

  it('передаёт ha_task_id в trackBackgroundTask после применения DNS', async () => {
    api.applyDnsServers.mockResolvedValue({ ...state(), antizapret: '2', ha_task_id: 'ha-dns-1' })
    render(<DnsServersCard activeNodeId={1} nodeName="node-a" />)

    const [option] = await screen.findAllByRole('radio', { name: 'Quad9', checked: false })
    fireEvent.click(option)
    fireEvent.click(screen.getAllByRole('button', { name: /DNS/ })[0])
    await waitFor(() => expect(confirmState.options).not.toBeNull())
    await confirmState.options?.onConfirm()

    await waitFor(() => expect(api.applyDnsServers).toHaveBeenCalledWith(2, 2))
    expect(progress.trackBackgroundTask).toHaveBeenCalledWith(
      'ha-dns-1',
      expect.objectContaining({ onComplete: expect.any(Function), onError: expect.any(Function) }),
    )
  })
})

it('отправляет только валидный набор собственных адресов для выбранного режима', async () => {
  api.getDnsServers.mockResolvedValue({ ...state(), custom_supported: true })
  api.applyDnsServers.mockResolvedValue({ ...state(), antizapret: 'custom', custom_supported: true })
  const { container } = render(<DnsServersCard activeNodeId={1} nodeName="node-a" />)
  await screen.findAllByRole('radio')
  fireEvent.click(container.querySelector('input[name="antizapret"][value="custom"]')!)
  const address = screen.getByRole('textbox')
  fireEvent.change(address, { target: { value: '192.0.2.1:53' } })
  fireEvent.click(screen.getAllByRole('button', { name: /DNS/ })[0])
  expect(confirmState.options).toBeNull()
  fireEvent.change(address, { target: { value: '192.0.2.1' } })
  fireEvent.click(screen.getAllByRole('button', { name: /DNS/ })[0])
  await confirmState.options?.onConfirm()
  expect(api.applyDnsServers).toHaveBeenCalledWith('custom', 2, { antizapret: ['192.0.2.1'] })
})
