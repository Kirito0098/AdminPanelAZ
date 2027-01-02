// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import TrafficPage from '@/pages/TrafficPage'
import type { TrafficClientRow, TrafficOverview } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  resetTraffic: vi.fn(async () => undefined),
  deleteDeletedClientTraffic: vi.fn(async () => undefined),
  getTrafficOverview: vi.fn<() => Promise<unknown>>(async () => ({
    rows: [],
    timestamp: '2026-12-12T00:00:00',
    node_name: 'test-node',
    retention_days: 30,
    summary: null,
  })),
  getTrafficActiveClients: vi.fn<() => Promise<unknown>>(async () => ({ active_clients: [] })),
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
  getTrafficClientSessions: vi.fn(async () => ({ client: 'Client-A', by_source: [], total_sessions: 0 })),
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

const auth = vi.hoisted(() => ({ user: { role: 'admin' } }))

vi.mock('@/api/client', () => api)
const settingsApi = vi.hoisted(() => ({
  getRetentionSettings: vi.fn(async () => ({ traffic_sample_retention_days: 30 })),
}))
vi.mock('@/api/settings', () => settingsApi)
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: auth.user }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({ activeNode: nodeCtx.activeNode, nodes: [NODE_A, NODE_B], loading: nodeCtx.loading }),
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
      <TrafficPage />
    </MemoryRouter>,
  )
}

const NODE_A = { id: 1, name: 'node-a', status: 'online', is_local: true }
const NODE_B = { id: 2, name: 'node-b', status: 'online', is_local: true }

function switchActiveNode(view: ReturnType<typeof render>, node: typeof NODE_A) {
  nodeCtx.activeNode = node
  view.rerender(
    <MemoryRouter>
      <TrafficPage />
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
  nodeCtx.activeNode = NODE_A
  api.resetTraffic.mockClear()
  api.deleteDeletedClientTraffic.mockClear()
  progress.inlineLabels.length = 0
})

afterEach(cleanup)

describe('TrafficPage сброс статистики', () => {
  async function openResetDialog() {
    fireEvent.pointerDown(await screen.findByRole('button', { name: 'Дополнительные действия' }), {
      button: 0,
      ctrlKey: false,
      pointerType: 'mouse',
    })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Сброс статистики' }))
    return screen.findByRole('dialog')
  }

  it('требует подтверждения: сброс открывается из меню «Ещё» и не срабатывает без подтверждения', async () => {
    renderPage()

    const dialog = await openResetDialog()
    expect(within(dialog).getByText('Сбросить статистику трафика?')).toBeTruthy()
    expect(within(dialog).getByText(/Будет удалена вся накопленная статистика/)).toBeTruthy()
    expect(
      within(dialog).getByText('Отменить нельзя — восстановить старые цифры невозможно.'),
    ).toBeTruthy()
    expect(within(dialog).getByLabelText('Что сбросить')).toBeTruthy()
    expect(api.resetTraffic).not.toHaveBeenCalled()
    expect(progress.inlineLabels).toHaveLength(0)

    fireEvent.click(within(dialog).getByRole('button', { name: 'Сбросить' }))

    await waitFor(() => expect(api.resetTraffic).toHaveBeenCalledTimes(1))
    expect(api.resetTraffic).toHaveBeenCalledWith('all', NODE_A.id)
    expect(progress.inlineLabels).toHaveLength(1)
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it.each(['reset', 'delete'])('discards %s confirmation after automatic fallback', async (operation) => {
    const view = renderPage()
    if (operation === 'reset') await openResetDialog()
    else {
      fireEvent.click(await screen.findByLabelText('Удалить статистику ghost-ivan'))
      await screen.findByRole('dialog')
    }
    switchActiveNode(view, NODE_B)
    await screen.findByLabelText('Удалить статистику ghost-ivan')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(api.resetTraffic).not.toHaveBeenCalled()
    expect(api.deleteDeletedClientTraffic).not.toHaveBeenCalled()
  })

  it('отмена закрытия диалога не сбрасывает статистику', async () => {
    renderPage()

    const dialog = await openResetDialog()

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
    expect(api.deleteDeletedClientTraffic).not.toHaveBeenCalled()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Удалить' }))

    await waitFor(() => expect(api.deleteDeletedClientTraffic).toHaveBeenCalledTimes(1))
    expect(api.deleteDeletedClientTraffic).toHaveBeenCalledWith('ghost-ivan', NODE_A.id)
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

function clientRow(commonName: string, isActive = false): TrafficClientRow {
  return {
    common_name: commonName,
    protocol_type: 'openvpn',
    total_received: 1024,
    total_sent: 1024,
    total_bytes: 2048,
    total_received_vpn: 1024,
    total_sent_vpn: 1024,
    total_bytes_vpn: 2048,
    total_received_antizapret: 0,
    total_sent_antizapret: 0,
    total_bytes_antizapret: 0,
    traffic_period: 2048,
    period_received: 0,
    period_sent: 0,
    total_sessions: 1,
    last_seen_at: '2026-01-01T00:00:00',
    is_active: isActive,
  }
}

function overviewFor(nodeId: number, client: string, isActive = false): TrafficOverview {
  return {
    rows: [clientRow(client, isActive)],
    summary: {
      users_count: 1,
      active_users_count: isActive ? 1 : 0,
      total_received: 1024,
      total_sent: 1024,
      total_received_vpn: 1024,
      total_sent_vpn: 1024,
      total_received_antizapret: 0,
      total_sent_antizapret: 0,
      period_received: 0,
      period_sent: 0,
      db_is_stale: false,
    },
    timestamp: '2026-01-01T00:00:00',
    node_id: nodeId,
    node_name: `node-${nodeId}`,
    period_mode: 'preset',
    retention_days: 30,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

const overviewDefault = api.getTrafficOverview.getMockImplementation()
const activeClientsDefault = api.getTrafficActiveClients.getMockImplementation()

describe('TrafficPage смена активного узла', () => {
  beforeEach(() => {
    nodeCtx.activeNode = NODE_A
    api.getTrafficOverview.mockReset()
    api.getTrafficActiveClients.mockReset()
  })

  afterEach(() => {
    nodeCtx.activeNode = null
    auth.user = { role: 'admin' }
    api.getTrafficOverview.mockReset()
    api.getTrafficActiveClients.mockReset()
    if (overviewDefault) api.getTrafficOverview.mockImplementation(overviewDefault)
    if (activeClientsDefault) api.getTrafficActiveClients.mockImplementation(activeClientsDefault)
  })

  it.each([
    { role: 'admin', retentionRequests: 1 },
    { role: 'user', retentionRequests: 0 },
  ])('$role: обзор загружается один раз, хотя срок хранения приходит в ответе', async ({ role, retentionRequests }) => {
    auth.user = { role }
    settingsApi.getRetentionSettings.mockClear()
    api.getTrafficOverview.mockResolvedValue({ ...overviewFor(1, 'client-a'), retention_days: 45 })
    api.getTrafficActiveClients.mockResolvedValue({
      active_clients: [],
      timestamp: '2026-01-01T00:00:00',
      node_id: 1,
      node_name: 'node-a',
    })

    renderPage()
    expect((await screen.findAllByText('client-a')).length).toBeGreaterThan(0)
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0))
    })

    expect(api.getTrafficOverview).toHaveBeenCalledTimes(1)
    expect(settingsApi.getRetentionSettings).toHaveBeenCalledTimes(retentionRequests)
  })

  it.each([['7d', '7d'], ['90d', '90d'], ['all', 'retained']])('передаёт период %s из ссылки', async (period, range) => {
    auth.user = { role: 'user' }
    api.getTrafficChart.mockClear()
    api.getTrafficClientSessions.mockClear()
    const overview = overviewFor(1, 'Client-A')
    overview.retention_days = 90
    overview.rows.push({ ...clientRow('Client-A'), protocol_type: 'wireguard' })
    api.getTrafficOverview.mockResolvedValue(overview)
    api.getTrafficActiveClients.mockResolvedValue({ active_clients: [], node_id: 1 })
    render(
      <MemoryRouter initialEntries={[`/monitoring?tab=traffic&client=client-a&node=1&protocol=wireguard&period=${period}`]}>
        <TrafficPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(api.getTrafficClientSessions).toHaveBeenCalledWith('Client-A', 'wireguard'))
    expect(api.getTrafficOverview).toHaveBeenCalledWith(false, { period: range })
    expect(api.getTrafficChart).toHaveBeenCalledWith('Client-A', { range, protocol: 'wireguard' })
  })

  it.each([
    'node=2&protocol=openvpn',
    'node=1&protocol=wireguard',
  ])('не открывает трафик тёзки на другом узле или протоколе %s', async (target) => {
    api.getTrafficChart.mockClear()
    api.getClientPolicies.mockClear()
    api.getTrafficOverview.mockResolvedValue(overviewFor(1, 'client-a'))
    api.getTrafficActiveClients.mockResolvedValue({ active_clients: [], node_id: 1 })

    render(
      <MemoryRouter initialEntries={[`/monitoring?tab=traffic&client=client-a&${target}`]}>
        <TrafficPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(api.getTrafficActiveClients).toHaveBeenCalled())
    await screen.findByDisplayValue('client-a')
    expect(api.getTrafficChart).not.toHaveBeenCalled()
    expect(api.getClientPolicies).not.toHaveBeenCalled()
  })

  it('не показывает строки прежнего узла, если его ответ пришёл после ответа нового', async () => {
    const forNodeA = deferred<TrafficOverview>()
    api.getTrafficOverview
      .mockReturnValueOnce(forNodeA.promise)
      .mockResolvedValue(overviewFor(2, 'client-b'))
    api.getTrafficActiveClients.mockResolvedValue({
      active_clients: [],
      timestamp: '2026-01-01T00:00:00',
      node_id: 2,
      node_name: 'node-b',
    })

    const view = renderPage()
    await waitFor(() => expect(api.getTrafficOverview).toHaveBeenCalledTimes(1))

    switchActiveNode(view, NODE_B)
    await waitFor(() => expect(api.getTrafficOverview).toHaveBeenCalledTimes(2))
    expect(screen.getAllByText('client-b').length).toBeGreaterThan(0)

    // Ответ узла A приходит, когда на экране уже строки узла B.
    await act(async () => {
      forNodeA.resolve(overviewFor(1, 'client-a'))
    })

    expect(screen.queryAllByText('client-a')).toHaveLength(0)
    expect(screen.getAllByText('client-b').length).toBeGreaterThan(0)
  })

  it('не меняет «Онлайн/Офлайн» текущего узла по live-статусу прежнего узла', async () => {
    const staleLive = deferred<{
      active_clients: string[]
      timestamp: string
      node_id: number
      node_name: string
    }>()
    api.getTrafficOverview
      .mockResolvedValueOnce(overviewFor(1, 'client-a'))
      .mockResolvedValue(overviewFor(2, 'client-b'))
    api.getTrafficActiveClients
      .mockReturnValueOnce(staleLive.promise)
      .mockResolvedValue({
        active_clients: [],
        timestamp: '2026-01-01T00:00:00',
        node_id: 2,
        node_name: 'node-b',
      })

    const view = renderPage()
    await waitFor(() => expect(api.getTrafficActiveClients).toHaveBeenCalledTimes(1))

    switchActiveNode(view, NODE_B)
    await waitFor(() => expect(api.getTrafficActiveClients).toHaveBeenCalledTimes(2))
    expect(screen.getAllByText('client-b').length).toBeGreaterThan(0)
    expect(screen.queryAllByText('Онлайн')).toHaveLength(0)

    await act(async () => {
      staleLive.resolve({
        active_clients: ['client-b'],
        timestamp: '2026-01-01T00:00:00',
        node_id: 1,
        node_name: 'node-a',
      })
    })

    expect(screen.queryAllByText('Онлайн')).toHaveLength(0)
    expect(screen.getAllByText('Офлайн').length).toBeGreaterThan(0)
  })
})

describe('TrafficPage пагинация списка', () => {
  it('рендерит только первую страницу и подгружает остальные по кнопке', async () => {
    api.getTrafficOverview.mockResolvedValue({
      rows: Array.from({ length: 120 }, (_, i) => clientRow(`client-${i}`)),
      summary: {
        users_count: 120,
        active_users_count: 0,
        total_received: 1,
        total_sent: 1,
        total_received_vpn: 1,
        total_sent_vpn: 1,
        total_received_antizapret: 0,
        total_sent_antizapret: 0,
        period_received: 0,
        period_sent: 0,
        db_is_stale: false,
      },
      timestamp: '2026-01-01T00:00:00',
      node_id: 1,
      node_name: 'node-a',
      period_mode: 'preset',
      retention_days: 30,
    })

    renderPage()

    expect((await screen.findAllByText('client-0')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('client-49').length).toBeGreaterThan(0)
    expect(screen.queryByText('client-50')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /Показать ещё/ }))

    expect((await screen.findAllByText('client-50')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('client-99').length).toBeGreaterThan(0)
    expect(screen.queryByText('client-100')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /Показать ещё/ }))
    expect((await screen.findAllByText('client-119')).length).toBeGreaterThan(0)
  })
})
