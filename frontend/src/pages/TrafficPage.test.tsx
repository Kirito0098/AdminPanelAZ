// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import TrafficPage from '@/pages/TrafficPage'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  resetTraffic: vi.fn(async () => undefined),
  deleteDeletedClientTraffic: vi.fn(async () => undefined),
  getTrafficOverview: vi.fn(async () => ({
    rows: [],
    timestamp: '2026-12-12T00:00:00',
    node_name: 'test-node',
    retention_days: 30,
    summary: null,
  })),
  getTrafficActiveClients: vi.fn(async () => ({ active_clients: [] })),
  getDeletedClientTraffic: vi.fn(async () => ({
    rows: [
      {
        common_name: 'ghost-ivan',
        protocol_type: 'wireguard',
        total_bytes: 12345,
        last_seen_at: null,
      },
    ],
    summary: { users_count: 1, total_bytes: 12345 },
  })),
  getNeverConnectedClientTraffic: vi.fn(async () => ({ rows: [], summary: null })),
  getClientPolicies: vi.fn(async () => ({})),
  getTrafficChart: vi.fn(async () => ({ points: [] })),
}))

// Стабильные ссылки на моки хуков — новые объекты на каждый render
// пересобирали бы useCallback-эффекты страницы в бесконечный цикл.
const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))
const progress = vi.hoisted(() => ({
  inlineLabels: [] as string[],
  value: null as Record<string, unknown> | null,
}))
const nodeCtx = vi.hoisted(() => ({
  loading: false,
  activeNode: null as { id: number; name: string; status: string; is_local: boolean } | null,
}))

progress.value = {
  startGlobal: vi.fn(),
  doneGlobal: vi.fn(),
  withInline: async (fn: () => unknown, label?: string) => {
    progress.inlineLabels.push(label ?? '')
    return fn()
  },
}

vi.mock('@/api/client', () => api)
vi.mock('@/api/settings', () => ({
  getRetentionSettings: vi.fn(async () => ({ traffic_sample_retention_days: 30 })),
}))
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { role: 'admin' } }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({ activeNode: nodeCtx.activeNode, loading: nodeCtx.loading }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => false }),
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => progress.value,
}))

function renderPage() {
  return render(
    <MemoryRouter>
      <TrafficPage embedded />
    </MemoryRouter>,
  )
}

// jsdom в этом окружении не реализует matchMedia — ResponsiveDataView читает его на mount.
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

beforeEach(() => {
  api.resetTraffic.mockClear()
  api.deleteDeletedClientTraffic.mockClear()
  progress.inlineLabels.length = 0
})

afterEach(cleanup)

describe('TrafficPage сброс статистики', () => {
  it('требует подтверждения: клик «Сбросить» не вызывает resetTraffic, сброс проходит только после подтверждения', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: 'Сбросить' }))

    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Сбросить статистику трафика?')).toBeTruthy()
    expect(
      within(dialog).getByText('Обнулятся счётчики трафика по всем клиентам и всем протоколам.'),
    ).toBeTruthy()
    expect(
      within(dialog).getByText('Отменить нельзя — восстановить старые цифры невозможно.'),
    ).toBeTruthy()
    expect(api.resetTraffic).not.toHaveBeenCalled()
    expect(progress.inlineLabels).toHaveLength(0)

    fireEvent.click(within(dialog).getByRole('button', { name: 'Сбросить' }))

    await waitFor(() => expect(api.resetTraffic).toHaveBeenCalledTimes(1))
    expect(api.resetTraffic).toHaveBeenCalledWith('all')
    expect(progress.inlineLabels).toEqual(['Сброс статистики трафика...'])
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('отмена закрытия диалога не сбрасывает статистику', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: 'Сбросить' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.click(within(dialog).getByRole('button', { name: 'Отмена' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(api.resetTraffic).not.toHaveBeenCalled()
    expect(progress.inlineLabels).toHaveLength(0)
  })
})

describe('TrafficPage удаление статистики удалённого клиента', () => {
  it('клик по удалению осиротевшего профиля сначала показывает подтверждение', async () => {
    renderPage()

    fireEvent.click(await screen.findByLabelText('Удалить статистику ghost-ivan'))

    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Удалить статистику клиента?')).toBeTruthy()
    expect(api.deleteDeletedClientTraffic).not.toHaveBeenCalled()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Удалить' }))

    await waitFor(() => expect(api.deleteDeletedClientTraffic).toHaveBeenCalledTimes(1))
    expect(api.deleteDeletedClientTraffic).toHaveBeenCalledWith('ghost-ivan')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('отмена в диалоге удаления не удаляет статистику', async () => {
    renderPage()

    fireEvent.click(await screen.findByLabelText('Удалить статистику ghost-ivan'))
    const dialog = await screen.findByRole('dialog')

    fireEvent.click(within(dialog).getByRole('button', { name: 'Отмена' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(api.deleteDeletedClientTraffic).not.toHaveBeenCalled()
  })
})
