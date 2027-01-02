// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AlertRulesCard from './AlertRulesCard'
import type { AlertMetricInfo, AlertRule, Node } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  createAlertRule: vi.fn(),
  deleteAlertRule: vi.fn(),
  getAlertMetrics: vi.fn(),
  getAlertRules: vi.fn(),
  getNodes: vi.fn(),
  updateAlertRule: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({ confirm: vi.fn(), dialogProps: { open: false } }),
}))

const metrics: AlertMetricInfo[] = [
  { id: 'ovpn_online_total', label: 'Клиентов OpenVPN', requires_node: false },
  { id: 'node_offline_seconds', label: 'Узел недоступен, сек', requires_node: true },
]

const nodes: Node[] = [
  { id: 1, name: 'node-1' } as unknown as Node,
  { id: 2, name: 'node-2' } as unknown as Node,
]

function makeRule(overrides: Partial<AlertRule> = {}): AlertRule {
  return {
    id: 1,
    name: 'Правило',
    metric: 'ovpn_online_total',
    operator: 'gt',
    threshold: 50,
    node_id: null,
    cooldown_minutes: 30,
    enabled: true,
    last_triggered_at: null,
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
    ...overrides,
  }
}

beforeEach(() => {
  api.getAlertRules.mockResolvedValue([makeRule()])
  api.getAlertMetrics.mockResolvedValue(metrics)
  api.getNodes.mockResolvedValue(nodes)
  api.createAlertRule.mockResolvedValue(makeRule({ id: 2 }))
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('AlertRulesCard: ошибка загрузки', () => {
  it('показывает ошибку с повтором, а не «Пока нет своих правил»', async () => {
    api.getAlertRules.mockRejectedValueOnce(new api.ApiError('Сервер недоступен'))
    render(<AlertRulesCard />)

    expect(await screen.findByText('Не удалось загрузить правила уведомлений')).toBeTruthy()
    expect(screen.getByText('Сервер недоступен')).toBeTruthy()
    expect(screen.queryByText('Пока нет своих правил')).toBeNull()

    api.getAlertRules.mockResolvedValueOnce([])
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(await screen.findByText('Пока нет своих правил')).toBeTruthy()
  })
})

describe('AlertRulesCard: смена метрики', () => {
  it('очищает выбранный узел при переходе на метрику без узла', async () => {
    render(<AlertRulesCard />)
    fireEvent.click(await screen.findByRole('button', { name: 'Новое правило' }))
    await screen.findByLabelText('Название')

    fireEvent.change(screen.getAllByRole('combobox')[0], {
      target: { value: 'node_offline_seconds' },
    })
    expect(screen.getAllByRole('combobox')).toHaveLength(2)

    fireEvent.change(screen.getAllByRole('combobox')[1], { target: { value: '2' } })
    fireEvent.change(screen.getAllByRole('combobox')[0], {
      target: { value: 'ovpn_online_total' },
    })
    expect(screen.getAllByRole('combobox')).toHaveLength(1)

    fireEvent.change(screen.getByLabelText('Название'), { target: { value: 'Много клиентов' } })
    fireEvent.click(screen.getByRole('button', { name: 'Добавить правило' }))

    await waitFor(() =>
      expect(api.createAlertRule).toHaveBeenCalledWith(
        expect.objectContaining({ metric: 'ovpn_online_total', node_id: null }),
      ),
    )
  })
})

describe('AlertRulesCard: доступность полей', () => {
  it('связывает подписи с полями и отмечает выбранный оператор', async () => {
    render(<AlertRulesCard />)
    fireEvent.click(await screen.findByRole('button', { name: 'Новое правило' }))
    await screen.findByLabelText('Название')

    expect((screen.getByLabelText('Порог') as HTMLInputElement).value).toBe('50')
    expect((screen.getByLabelText('Пауза повтора, мин') as HTMLInputElement).value).toBe('30')

    const gt = screen.getByRole('button', { name: 'больше' })
    const lt = screen.getByRole('button', { name: 'меньше' })
    expect(gt.getAttribute('aria-pressed')).toBe('true')
    expect(lt.getAttribute('aria-pressed')).toBe('false')

    fireEvent.click(lt)
    expect(lt.getAttribute('aria-pressed')).toBe('true')
    expect(gt.getAttribute('aria-pressed')).toBe('false')
  })
})

describe('AlertRulesCard: порог', () => {
  it('distinguishes zero from absent telemetry and rejects an out-of-range percentage', async () => {
    api.getAlertMetrics.mockResolvedValueOnce([
      ...metrics,
      { id: 'disk_free', label: 'Disk', unit: '%', requires_node: true, vpn_only: true, node_values: { 1: 0 } },
      { id: 'cpu_sustained', label: 'CPU', unit: '%', requires_node: true, vpn_only: true, node_values: {} },
    ])
    api.getNodes.mockResolvedValueOnce([{ ...nodes[0], node_kind: 'vpn' }, { ...nodes[1], node_kind: 'proxy' }])
    render(<AlertRulesCard />)
    const templates = await screen.findByRole('combobox') as HTMLSelectElement
    expect(templates.options[2].disabled).toBe(true)
    expect(templates.options[3].disabled).toBe(false)
    fireEvent.change(templates, { target: { value: '2' } })
    const dialog = await screen.findByRole('dialog')
    const node = dialog.querySelectorAll('select')[1]
    expect(Array.from(node.options, o => o.value)).toEqual(['', '1'])
    fireEvent.change(node, { target: { value: '1' } })
    const threshold = screen.getAllByRole('spinbutton')[0]
    fireEvent.change(threshold, { target: { value: '101' } })
    fireEvent.submit(threshold.closest('form')!)
    expect(api.createAlertRule).not.toHaveBeenCalled()
    fireEvent.change(threshold, { target: { value: '10' } })
    fireEvent.submit(threshold.closest('form')!)
    await waitFor(() => expect(api.createAlertRule).toHaveBeenCalledWith(
      expect.objectContaining({ metric: 'disk_free', operator: 'lt', node_id: 1, threshold: 10 }),
    ))
  })

  it.each([
    ['пустой', ''],
    ['отрицательный', '-5'],
  ])('не создаёт правило, если порог %s', async (_title, value) => {
    render(<AlertRulesCard />)
    fireEvent.click(await screen.findByRole('button', { name: 'Новое правило' }))
    fireEvent.change(await screen.findByLabelText('Название'), { target: { value: 'Правило' } })
    fireEvent.change(screen.getByLabelText('Порог'), { target: { value } })

    fireEvent.click(screen.getByRole('button', { name: 'Добавить правило' }))

    expect(api.createAlertRule).not.toHaveBeenCalled()
    expect(notif.error).toHaveBeenCalled()
  })
})

it('при редактировании отвязывает узел через PATCH и не создаёт дубликат', async () => {
  api.getAlertRules.mockResolvedValueOnce([
    makeRule({ metric: 'node_offline_seconds', node_id: 2, enabled: false }),
  ])
  api.updateAlertRule.mockResolvedValueOnce(makeRule({ enabled: false }))
  render(<AlertRulesCard />)
  fireEvent.click(await screen.findByRole('button', { name: /Изменить/ }))
  fireEvent.change(screen.getAllByRole('combobox')[0], { target: { value: 'ovpn_online_total' } })
  fireEvent.submit(screen.getByLabelText('Название').closest('form')!)
  await waitFor(() =>
    expect(api.updateAlertRule).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ metric: 'ovpn_online_total', node_id: null }),
    ),
  )
  expect(api.updateAlertRule.mock.calls[0][1]).not.toHaveProperty('enabled')
  expect(api.createAlertRule).not.toHaveBeenCalled()
})
