// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MaintenanceTab from './MaintenanceTab'
import { validateRetention } from './MaintenanceTab'
import type { Node, RetentionSettings } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {},
  cancelServerReboot: vi.fn(),
  getGeoIpStatus: vi.fn(async () => null),
  getNodes: vi.fn(async () => [] as Node[]),
  getPendingServerReboots: vi.fn(async () => ({ items: [] })),
  getRetentionSettings: vi.fn(),
  recreateProfiles: vi.fn(),
  restartService: vi.fn(),
  runDoall: vi.fn(),
  scheduleServerReboot: vi.fn(),
  updateRetentionSettings: vi.fn(),
}))
const maintenance = vi.hoisted(() => ({ purgeChatAttachments: vi.fn() }))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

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
vi.mock('@/hooks/useIntervalWhenVisible', () => ({ useIntervalWhenVisible: vi.fn() }))

const snapshot: RetentionSettings = {
  enabled: false,
  interval_hours: 24,
  traffic_sample_retention_days: 30,
  traffic_session_retention_days: 30,
  action_log_retention_days: 30,
  resource_metrics_retention_days: 14,
  panel_resource_metrics_retention_days: 14,
}

beforeEach(() => {
  api.getRetentionSettings.mockResolvedValue({ ...snapshot })
  api.updateRetentionSettings.mockResolvedValue({ ...snapshot })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('MaintenanceTab retention', () => {
  it('rolls the autopurge switch back when the patch is rejected', async () => {
    api.updateRetentionSettings.mockRejectedValue(new api.ApiError('422 Unprocessable Entity'))
    render(<MaintenanceTab settings={null} />)

    fireEvent.click(await screen.findByText('Хранение и карта'))
    const toggle = await screen.findByLabelText('Автоочистка по расписанию')
    fireEvent.click(toggle)

    await waitFor(() => expect(notif.error).toHaveBeenCalled())
    await waitFor(() => expect(toggle.getAttribute('aria-checked')).toBe('false'))
  })

  it('does not send a patch while the draft is invalid', async () => {
    api.getRetentionSettings.mockResolvedValue({ ...snapshot, enabled: true })
    render(<MaintenanceTab settings={null} />)
    fireEvent.click(await screen.findByText('Хранение и карта'))
    const toggle = await screen.findByLabelText('Автоочистка по расписанию')
    const traffic = await screen.findByLabelText('Трафик, дн.')

    fireEvent.change(traffic, { target: { value: '0' } })
    fireEvent.click(toggle)

    expect(api.updateRetentionSettings).not.toHaveBeenCalled()
    expect(notif.error).toHaveBeenCalledWith('«Трафик»: от 1 до 3650 дней')
  })
})

describe('validateRetention', () => {
  it('accepts the server bounds and rejects zero', () => {
    expect(validateRetention(snapshot)).toBeNull()
    expect(validateRetention({ ...snapshot, interval_hours: 0 })).toContain('1 до 168')
    expect(validateRetention({ ...snapshot, traffic_sample_retention_days: 0 })).toContain(
      'Трафик',
    )
  })
})

describe('MaintenanceTab retention presets', () => {
  it('applies the sessions retention together with the preset', async () => {
    api.getRetentionSettings.mockResolvedValue({
      ...snapshot,
      enabled: true,
      traffic_session_retention_days: 60,
    })
    render(<MaintenanceTab settings={null} />)
    fireEvent.click(await screen.findByText('Хранение и карта'))

    fireEvent.click(await screen.findByRole('button', { name: 'Экономия (трафик 14д)' }))

    const sessions = (await screen.findByLabelText('Сессии VPN, дн.')) as HTMLInputElement
    expect(sessions.value).toBe('14')
  })
})

describe('MaintenanceTab nodes load', () => {
  it('shows a load error with retry instead of an empty node list', async () => {
    api.getNodes.mockRejectedValueOnce(new api.ApiError('503'))
    render(<MaintenanceTab settings={null} />)

    expect(await screen.findByText('Не удалось загрузить узлы')).toBeTruthy()
    expect(screen.queryByText('VPN-узлы не найдены')).toBeNull()

    api.getNodes.mockResolvedValueOnce([{ id: 1, name: 'node-1', node_kind: 'vpn', status: 'online' } as unknown as Node])
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText(/node-1/)).toBeTruthy()
    expect(screen.queryByText('Не удалось загрузить узлы')).toBeNull()
  })
})
