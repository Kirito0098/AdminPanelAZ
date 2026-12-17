// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MaintenanceTab from './MaintenanceTab'
import type { ServerRebootPendingItem } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {},
  cancelServerReboot: vi.fn(),
  getGeoIpStatus: vi.fn(async () => null),
  getNodes: vi.fn(async () => []),
  getPendingServerReboots: vi.fn(async () => ({ items: [] })),
  getRetentionSettings: vi.fn(async () => null),
  recreateProfiles: vi.fn(),
  restartService: vi.fn(),
  runDoall: vi.fn(),
  scheduleServerReboot: vi.fn(),
  updateRetentionSettings: vi.fn(),
}))
const maintenance = vi.hoisted(() => ({ purgeChatAttachments: vi.fn() }))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
const interval = vi.hoisted(() => ({ mock: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/api/maintenance', () => maintenance)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ activeNode: null }) }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({
    withInline: (fn: () => Promise<unknown>) => fn(),
    trackBackgroundTask: vi.fn(),
  }),
}))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({ confirm: vi.fn(), dialogProps: { open: false } }),
}))
vi.mock('@/hooks/useIntervalWhenVisible', () => ({ useIntervalWhenVisible: interval.mock }))

const rebootA: ServerRebootPendingItem = {
  reboot_id: 'reboot-a',
  node_id: 1,
  node_name: 'Узел A',
  scheduled_by: 'admin',
  created_at: '2026-12-17T12:00:00Z',
  execute_at: '2099-01-01T00:00:00Z',
  delay_seconds: 300,
  warning: null,
}

const rebootB: ServerRebootPendingItem = {
  ...rebootA,
  reboot_id: 'reboot-b',
  node_id: 2,
  node_name: 'Узел B',
}

beforeEach(() => {
  api.getPendingServerReboots.mockReset()
  api.getPendingServerReboots.mockResolvedValue({ items: [] })
  api.getNodes.mockReset()
  api.getNodes.mockResolvedValue([])
  api.cancelServerReboot.mockReset()
  interval.mock.mockClear()
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('MaintenanceTab pending reboots', () => {
  it('keeps polling pending reboots after the first request fails', async () => {
    api.getPendingServerReboots
      .mockRejectedValueOnce(new Error('503'))
      .mockResolvedValueOnce({ items: [rebootA] } as never)
    render(<MaintenanceTab settings={null} />)

    await waitFor(() => expect(api.getPendingServerReboots).toHaveBeenCalledTimes(1))
    const calls = interval.mock.mock.calls
    const pollCall = calls[calls.length - 1] as [
      () => void,
      number,
      { enabled?: boolean },
    ]
    expect(pollCall[2]?.enabled).toBe(true)

    await act(async () => {
      pollCall[0]()
    })

    expect(await screen.findByText('Перезагрузка ОС запланирована')).toBeTruthy()
    expect(screen.getByText(/Узел A/)).toBeTruthy()
  })

  it('renders every pending reboot and cancels the chosen one', async () => {
    api.getPendingServerReboots.mockResolvedValue({ items: [rebootA, rebootB] } as never)
    api.getNodes.mockResolvedValue([
      { id: 1, name: 'Узел A', status: 'online', node_kind: 'vpn' },
      { id: 2, name: 'Узел B', status: 'online', node_kind: 'vpn' },
    ] as never)
    api.cancelServerReboot.mockResolvedValue({ ...rebootB } as never)
    render(<MaintenanceTab settings={null} />)

    expect(await screen.findAllByText('Перезагрузка ОС запланирована')).toHaveLength(2)
    const cancelButtons = screen.getAllByRole('button', { name: 'Отменить перезагрузку' })
    expect(cancelButtons).toHaveLength(2)

    fireEvent.click(cancelButtons[1])

    await waitFor(() => expect(api.cancelServerReboot).toHaveBeenCalledWith('reboot-b'))
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: 'Отменить перезагрузку' })).toHaveLength(1),
    )
  })
})
