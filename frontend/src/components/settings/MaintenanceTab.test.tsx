// @vitest-environment jsdom
import { MemoryRouter } from 'react-router-dom'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MaintenanceTab, { validateRetention } from './MaintenanceTab'
import type { Node, RetentionSettings, ServerRebootPendingItem } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {},
  purgeChatAttachments: vi.fn(),
  cancelServerReboot: vi.fn(),
  getGeoIpStatus: vi.fn(async () => null),
  getNodes: vi.fn(async () => [] as Node[]),
  getPendingServerReboots: vi.fn(async () => ({ items: [] })),
  getRetentionSettings: vi.fn(),
  getMaintenanceHistory: vi.fn(async () => []),
  getStorageReport: vi.fn(async () => null),
  recreateProfiles: vi.fn(),
  restartService: vi.fn(),
  runDoall: vi.fn(),
  scheduleServerReboot: vi.fn(),
  updateRetentionSettings: vi.fn(),
}))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
const interval = vi.hoisted(() => ({ mock: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/FeatureModulesContext', () => ({ useFeatureModules: () => ({ isEnabled: () => true }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
const nodeCtx = vi.hoisted(() => ({ activeNode: null as { id: number; name: string } | null }))
vi.mock('@/context/NodeContext', () => ({ useNode: () => nodeCtx }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({
    withInline: (fn: () => Promise<unknown>) => fn(),
    trackBackgroundTask: vi.fn(),
  }),
}))
vi.mock('@/hooks/useIntervalWhenVisible', () => ({ useIntervalWhenVisible: interval.mock }))

const snapshot: RetentionSettings = {
  enabled: false,
  interval_hours: 24,
  traffic_sample_retention_days: 30,
  traffic_session_retention_days: 30,
  action_log_retention_days: 30,
  resource_metrics_retention_days: 14,
  panel_resource_metrics_retention_days: 14,
}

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
  nodeCtx.activeNode = null
  api.getNodes.mockReset()
  api.getNodes.mockResolvedValue([])
  api.getPendingServerReboots.mockReset()
  api.getPendingServerReboots.mockResolvedValue({ items: [] })
  api.cancelServerReboot.mockReset()
  interval.mock.mockClear()
  api.getRetentionSettings.mockReset()
  api.getRetentionSettings.mockResolvedValue({ ...snapshot })
  api.updateRetentionSettings.mockReset()
  api.updateRetentionSettings.mockResolvedValue({ ...snapshot })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

it('drops the profile rebuild confirmation on fallback and binds a fresh request to the new node', async () => {
  nodeCtx.activeNode = { id: 5, name: 'first' }
  api.recreateProfiles.mockResolvedValue({ task_id: 'started' })
  const page = () => <MemoryRouter><MaintenanceTab settings={null} /></MemoryRouter>
  const view = render(page())
  const open = () => fireEvent.click(screen.getByRole('button', { name: 'Пересоздать профили' }))
  open()
  await screen.findByRole('dialog')
  nodeCtx.activeNode = { id: 7, name: 'fallback' }
  view.rerender(page())
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(api.recreateProfiles).not.toHaveBeenCalled()
  open()
  fireEvent.submit((await screen.findByRole('dialog')).querySelector('form')!)
  await waitFor(() => expect(api.recreateProfiles).toHaveBeenCalledWith(7))
})

describe('MaintenanceTab pending reboots', () => {
  it('sends an absolute timestamp for the confirmed VPN node', async () => {
    api.getNodes.mockResolvedValue([{ id: 8, name: 'node-8', status: 'online', node_kind: 'vpn' } as Node])
    api.scheduleServerReboot.mockResolvedValue({ ...rebootA, node_id: 8 })
    const { container } = render(
      <MemoryRouter initialEntries={['/settings/maintenance?part=reboot']}>
        <MaintenanceTab settings={null} />
      </MemoryRouter>,
    )
    fireEvent.click(await screen.findByText('node-8'))
    fireEvent.click(screen.getByRole('button', { name: 'По расписанию' }))
    const field = container.querySelector<HTMLInputElement>('input[type="datetime-local"]')!
    const schedule = screen.getByRole<HTMLButtonElement>('button', { name: 'Запланировать' })
    fireEvent.change(field, { target: { value: '2000-01-01T10:00' } })
    expect(schedule.disabled).toBe(true)
    const date = new Date(Date.now() + 3600000)
    date.setSeconds(0, 0)
    const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
    fireEvent.change(field, { target: { value: local } })
    fireEvent.click(schedule)
    fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'REBOOT' } })
    fireEvent.click(screen.getByRole('button', { name: 'Запланировать' }))
    await waitFor(() => expect(api.scheduleServerReboot).toHaveBeenCalledWith(8, 'REBOOT', date.toISOString()))
  })

  it.each(['vpn', 'services', 'storage'])('cancels the pending reboot from %s', async (part) => {
    api.getPendingServerReboots.mockResolvedValue({ items: [rebootB] } as never)
    render(
      <MemoryRouter initialEntries={['/settings/maintenance?part=' + part]}>
        <MaintenanceTab settings={null} />
      </MemoryRouter>,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Отменить перезагрузку' }))
    await waitFor(() => expect(api.cancelServerReboot).toHaveBeenCalledWith('reboot-b'))
  })

  it('keeps polling pending reboots after the first request fails', async () => {
    api.getPendingServerReboots
      .mockRejectedValueOnce(new Error('503'))
      .mockResolvedValueOnce({ items: [rebootA] } as never)
    render(
      <MemoryRouter initialEntries={['/settings/maintenance?part=reboot']}>
        <MaintenanceTab settings={null} />
      </MemoryRouter>,
    )

    await waitFor(() => expect(api.getPendingServerReboots).toHaveBeenCalledTimes(1))
    const calls = interval.mock.mock.calls
    const pollCall = [...calls].reverse().find(([callback, , opts]) => opts?.onBecomeVisible === callback) as [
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
    render(
      <MemoryRouter initialEntries={['/settings/maintenance?part=reboot']}>
        <MaintenanceTab settings={null} />
      </MemoryRouter>,
    )

    expect(await screen.findAllByText('Перезагрузка ОС запланирована')).toHaveLength(2)
    const cancelButtons = screen.getAllByRole('button', { name: 'Отменить перезагрузку' })
    expect(cancelButtons).toHaveLength(2)

    fireEvent.click(cancelButtons[1])

    await waitFor(() => expect(api.cancelServerReboot).toHaveBeenCalledWith('reboot-b'))
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'Отменить перезагрузку' })).toHaveLength(1))
  })
})

describe('MaintenanceTab retention', () => {
  it('rolls the autopurge switch back when the patch is rejected', async () => {
    api.updateRetentionSettings.mockRejectedValue(new api.ApiError('422 Unprocessable Entity'))
    render(
      <MemoryRouter initialEntries={['/settings/maintenance?part=storage']}>
        <MaintenanceTab settings={null} />
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Хранение и очистка' }))
    const toggle = await screen.findByLabelText('Автоочистка по расписанию')
    fireEvent.click(toggle)

    await waitFor(() => expect(notif.error).toHaveBeenCalled())
    await waitFor(() => expect(toggle.getAttribute('aria-checked')).toBe('false'))
  })

  it('the autopurge switch saves only itself and keeps the unsaved periods in the form', async () => {
    api.getRetentionSettings.mockResolvedValue({ ...snapshot, enabled: true })
    api.updateRetentionSettings.mockResolvedValue({ ...snapshot, enabled: false })
    render(
      <MemoryRouter initialEntries={['/settings/maintenance?part=storage']}>
        <MaintenanceTab settings={null} />
      </MemoryRouter>,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Хранение и очистка' }))
    const toggle = await screen.findByLabelText('Автоочистка по расписанию')

    fireEvent.change(await screen.findByLabelText('Трафик, дн.'), { target: { value: '7' } })
    fireEvent.click(toggle)
    await waitFor(() => expect(toggle.getAttribute('aria-checked')).toBe('false'))
    expect(api.updateRetentionSettings).toHaveBeenCalledWith({ enabled: false })

    api.updateRetentionSettings.mockResolvedValue({ ...snapshot, enabled: true })
    fireEvent.click(toggle)
    expect(((await screen.findByLabelText('Трафик, дн.')) as HTMLInputElement).value).toBe('7')
  })

  it('validates the retention bounds and rejects zero', () => {
    expect(validateRetention(snapshot)).toBeNull()
    expect(validateRetention({ ...snapshot, interval_hours: 0 })).not.toBeNull()
    expect(validateRetention({ ...snapshot, traffic_sample_retention_days: 0 })).not.toBeNull()
  })

  it('applies the sessions retention together with the preset', async () => {
    api.getRetentionSettings.mockResolvedValue({
      ...snapshot,
      enabled: true,
      traffic_session_retention_days: 60,
    })
    render(
      <MemoryRouter initialEntries={['/settings/maintenance?part=storage']}>
        <MaintenanceTab settings={null} />
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Хранение и очистка' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Экономия (трафик 14д)' }))

    const sessions = (await screen.findByLabelText('Сессии VPN, дн.')) as HTMLInputElement
    expect(sessions.value).toBe('14')
  })

  it('shows a load error with retry instead of an empty node list', async () => {
    api.getNodes.mockRejectedValueOnce(new api.ApiError('503'))
    render(
      <MemoryRouter initialEntries={['/settings/maintenance?part=reboot']}>
        <MaintenanceTab settings={null} />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Не удалось загрузить узлы')).toBeTruthy()
    expect(screen.queryByText('VPN-узлы не найдены')).toBeNull()

    api.getNodes.mockResolvedValueOnce([
      { id: 1, name: 'node-1', node_kind: 'vpn', status: 'online' } as unknown as Node,
    ])
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText(/node-1/)).toBeTruthy()
    expect(screen.queryByText('Не удалось загрузить узлы')).toBeNull()
  })
})
