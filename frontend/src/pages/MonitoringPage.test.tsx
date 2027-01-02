// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MonitoringPage from '@/pages/MonitoringPage'
import IncidentJournal from '@/components/noc/IncidentJournal'
import type {
  ConnectionHistoryResponse,
  MonitoringOverview,
  NocIncidentsResponse,
  OpenVpnClient,
  ResourceHistory,
  WireGuardPeer,
} from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getConnectionHistory: vi.fn<
    (
      period?: '1h' | '6h' | '24h',
      scope?: 'node' | 'all',
      haMode?: 'dedupe' | 'raw',
    ) => Promise<ConnectionHistoryResponse>
  >(),
  getMonitoring: vi.fn<
    (
      scope?: 'node' | 'all',
      haMode?: 'dedupe' | 'raw',
      options?: { bypassCache?: boolean },
    ) => Promise<MonitoringOverview>
  >(),
  getIncident: vi.fn(),
  changeIncident: vi.fn(),
  getNocIncidents: vi.fn<(limit?: number) => Promise<NocIncidentsResponse>>(),
  getResourceHistory: vi.fn<(period?: '1d' | '7d' | '30d') => Promise<ResourceHistory>>(),
  openMonitoringStream: vi.fn<
    (
      onData: (data: MonitoringOverview) => void,
      onError?: (message: string) => void,
      scope?: 'node' | 'all',
      haMode?: 'dedupe' | 'raw',
    ) => { close: () => void; reconnect: () => void }
  >(),
  openvpnDisconnect: vi.fn(),
  openvpnDisconnectSession: vi.fn(),
  restartService: vi.fn(),
}))

const nodeCtx = vi.hoisted(() => ({
  activeNode: null as { id: number; name: string; status: string; is_local: boolean } | null,
  activeNodeHa: null as null | { role: string; group_name: string; shared_domain: string; primary_node_name?: string },
  nodes: [] as Array<{ id: number; name: string; status: string; is_local: boolean }>,
  loading: false,
  nodesLoading: false,
  activate: vi.fn(),
}))

const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
}))

const progress = vi.hoisted(() => ({
  startGlobal: vi.fn(),
  doneGlobal: vi.fn(),
}))

const uiState = vi.hoisted(() => ({
  autoRefresh: null as null | { onAutoRefresh?: () => void; onManualRefresh: () => void },
  resource: null as null | { data: { period: string; sample_count: number } | null; error?: string | null },
}))

const streamState = vi.hoisted(() => ({
  onData: null as ((data: MonitoringOverview) => void) | null,
  onError: null as ((message: string) => void) | null,
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { role: 'admin' } }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => nodeCtx,
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => progress,
}))
vi.mock('@/components/dashboard/GeoRoutingHintBanner', () => ({ default: () => null }))
vi.mock('@/components/monitoring/MonitoringGeoSummary', () => ({ default: () => null }))
vi.mock('@/components/monitoring/PanelResourceHistoryCharts', () => ({ default: () => null }))
vi.mock('@/pages/TrafficPage', () => ({ default: () => null }))
vi.mock('@/pages/LogsPage', () => ({ default: () => null }))
vi.mock('@/pages/ServerMonitorPage', () => ({ default: () => null }))
vi.mock('@/components/noc/AutoRefreshControl', () => ({
  default: (props: { onAutoRefresh?: () => void; onManualRefresh: () => void }) => {
    uiState.autoRefresh = props
    return (
      <button type="button" onClick={props.onManualRefresh}>
        manual-refresh
      </button>
    )
  },
}))
vi.mock('@/components/monitoring/MonitoringCharts', () => ({
  default: (props: {
    serverHistory?: Array<{ timestamp: string }>
    historyError?: string | null
    onHistoryPeriodChange?: (period: '1h' | '6h' | '24h') => void
  }) => (
    <div>
      <span data-testid="history-points">
        {(props.serverHistory ?? []).map((point) => point.timestamp).join(',')}
      </span>
      {props.historyError ? <div>{props.historyError}</div> : null}
      {(['1h', '6h', '24h'] as const).map((period) => (
        <button
          key={period}
          type="button"
          onClick={() => props.onHistoryPeriodChange?.(period)}
        >
          {`hist-${period}`}
        </button>
      ))}
    </div>
  ),
}))
vi.mock('@/components/monitoring/ResourceHistoryCharts', () => ({
  default: (props: {
    data: { period: string; sample_count: number } | null
    error?: string | null
    onPeriodChange: (period: '1d' | '7d' | '30d') => void
  }) => {
    uiState.resource = props
    return (
      <div>
        <span data-testid="resource-data">
          {props.data ? `${props.data.period}:${props.data.sample_count}` : 'empty'}
        </span>
        {props.error ? <div>{props.error}</div> : null}
        {(['1d', '7d', '30d'] as const).map((period) => (
          <button key={period} type="button" onClick={() => props.onPeriodChange(period)}>
            {`res-${period}`}
          </button>
        ))}
      </div>
    )
  },
}))

const NODE_A = { id: 1, name: 'node-a', status: 'online', is_local: true }
const NODE_B = { id: 2, name: 'node-b', status: 'online', is_local: false }

function overview(overrides: Partial<MonitoringOverview> = {}): MonitoringOverview {
  return {
    services: [],
    openvpn_clients: [],
    wireguard_peers: [],
    amneziawg2_peers: [],
    timestamp: '2026-12-17T10:00:00',
    node_id: 1,
    node_name: 'node-a',
    scope: 'node',
    openvpn_data_source: 'management_socket',
    nodes_online: 1,
    nodes_total: 1,
    ...overrides,
  }
}

function ovpnClient(name: string, overrides: Partial<OpenVpnClient> = {}): OpenVpnClient {
  return {
    common_name: name,
    real_address: '198.51.100.10:1111',
    virtual_address: '10.8.0.2',
    bytes_received: 10,
    bytes_sent: 20,
    connected_since: '2026-12-17 10:00:00',
    connected_since_ts: 1765965600,
    profile: 'antizapret-udp',
    client_id: '101',
    node_id: 1,
    node_name: 'node-a',
    active_node_id: 1,
    active_node_name: 'node-a',
    owner_id: 1,
    owner_username: 'owner-a',
    ...overrides,
  }
}

function wgPeer(name: string, overrides: Partial<WireGuardPeer> = {}): WireGuardPeer {
  return {
    interface: 'antizapret',
    public_key: `pk-${name}`,
    client_name: name,
    latest_handshake: null,
    transfer_rx: 0,
    transfer_tx: 0,
    node_id: 1,
    node_name: 'node-a',
    active_node_id: 1,
    active_node_name: 'node-a',
    owner_id: 1,
    owner_username: 'owner-a',
    ...overrides,
  }
}

function connectionHistory(period: string, timestamps: string[]): ConnectionHistoryResponse {
  return {
    period,
    sample_count: timestamps.length,
    scope: 'node',
    ha_mode: 'dedupe',
    points: timestamps.map((timestamp) => ({
      timestamp,
      openvpn: 1,
      wireguard: 0,
      amneziawg2: 0,
      total: 1,
    })),
  }
}

function resourceHistory(period: string, sampleCount: number): ResourceHistory {
  return {
    node_id: 1,
    node_name: 'node-a',
    period,
    sample_count: sampleCount,
    points: [],
  } as ResourceHistory
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function renderPage(path = '/monitoring?tab=connections') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <MonitoringPage />
    </MemoryRouter>,
  )
}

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
  localStorage.clear()
  nodeCtx.activeNode = NODE_A
  nodeCtx.activeNodeHa = null
  nodeCtx.nodes = [NODE_A]
  nodeCtx.loading = false
  nodeCtx.nodesLoading = false
  nodeCtx.activate.mockReset()
  notif.success.mockReset()
  notif.error.mockReset()
  progress.startGlobal.mockReset()
  progress.doneGlobal.mockReset()
  uiState.autoRefresh = null
  uiState.resource = null
  streamState.onData = null
  streamState.onError = null

  api.getMonitoring.mockReset().mockResolvedValue(overview())
  api.getConnectionHistory.mockReset().mockResolvedValue(connectionHistory('1h', []))
  api.getResourceHistory.mockReset().mockResolvedValue(resourceHistory('1d', 0))
  api.getNocIncidents
    .mockReset()
    .mockResolvedValue({ items: [], generated_at: '2026-12-17T10:00:00' })
  api.openMonitoringStream.mockReset().mockImplementation((onData, onError) => {
    streamState.onData = onData
    streamState.onError = onError ?? null
    return { close: vi.fn(), reconnect: vi.fn() }
  })
})

afterEach(cleanup)

describe('MonitoringPage: привязка данных и ошибок к узлу/scope', () => {
  it('не переключает узел по ссылке и ждёт свежего снимка нужной службы', async () => {
    nodeCtx.nodes = [NODE_A, NODE_B]
    const path = '/monitoring?tab=services&node=2&service=wg-quick%40vpn'
    const view = renderPage(path)
    expect(nodeCtx.activate).not.toHaveBeenCalled()
    expect(api.getMonitoring).not.toHaveBeenCalled()
    nodeCtx.activeNode = NODE_B
    const services = ['wg-quick@vpn', 'other-unit'].map(name => ({ name, active: false, status: 'failed' }))
    api.getMonitoring.mockResolvedValue(overview({ services, node_id: 2, timestamp: new Date(Date.now() - 60000).toISOString() }))
    view.rerender(<MemoryRouter initialEntries={[path]}><MonitoringPage /></MemoryRouter>)
    await waitFor(() => expect(streamState.onData).not.toBeNull())
    expect(screen.queryByRole('button', { name: /wg-quick@vpn/ })).toBeNull()
    act(() => streamState.onData?.(overview({ services, node_id: 2, timestamp: new Date().toISOString() })))
    expect(screen.getByRole('button', { name: /wg-quick@vpn/ })).toBeTruthy()
    expect(screen.queryByText('other-unit')).toBeNull()
    act(() => streamState.onData?.(overview({ node_id: 2, services: [], timestamp: new Date().toISOString() })))
    expect(screen.queryByRole('button', { name: /wg-quick@vpn/ })).toBeNull()
    expect(localStorage.getItem('noc-monitoring:scope')).toBe('all')
  })

  it('MO-5: старые данные прежнего узла не показываются при ошибке нового', async () => {
    localStorage.setItem('noc-monitoring:scope', 'node')
    nodeCtx.nodes = [NODE_A, NODE_B]
    api.getMonitoring
      .mockReset()
      .mockResolvedValueOnce(overview({ openvpn_clients: [ovpnClient('client-node-a')] }))
      .mockRejectedValueOnce(new api.ApiError('узел B недоступен'))

    const view = renderPage()
    expect(await screen.findByText('client-node-a')).toBeTruthy()

    nodeCtx.activeNode = NODE_B
    view.rerender(
      <MemoryRouter initialEntries={['/monitoring?tab=connections']}>
        <MonitoringPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Мониторинг недоступен')).toBeTruthy()
    expect(screen.getByText('узел B недоступен')).toBeTruthy()
    expect(screen.queryByText('client-node-a')).toBeNull()
  })

  it('MO-5: переход «Все узлы» → «Активный узел» не оставляет федеративный заголовок', async () => {
    localStorage.setItem('noc-monitoring:scope', 'all')
    nodeCtx.nodes = [NODE_A, NODE_B]
    const nodeRequest = deferred<MonitoringOverview>()
    api.getMonitoring
      .mockReset()
      .mockResolvedValueOnce(
        overview({ scope: 'all', nodes_online: 2, nodes_total: 2, nodes_summary: [] }),
      )
      .mockReturnValueOnce(nodeRequest.promise)

    renderPage()
    expect(await screen.findByText('Сводка по всем узлам')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Активный узел' }))

    expect(screen.getByText('Данные активного узла')).toBeTruthy()
    expect(screen.queryByText('Сводка по всем узлам')).toBeNull()

    await act(async () => {
      nodeRequest.resolve(overview())
    })
  })

  it('MO-5: ошибка обновления показывается постоянным баннером поверх данных', async () => {
    api.getMonitoring
      .mockReset()
      .mockResolvedValueOnce(overview({ openvpn_clients: [ovpnClient('client-a')] }))
      .mockRejectedValueOnce(new api.ApiError('временный сбой'))

    renderPage()
    expect(await screen.findByText('client-a')).toBeTruthy()
    fireEvent.click(await screen.findByRole('button', { name: 'manual-refresh' }))

    expect(await screen.findByText('временный сбой')).toBeTruthy()
    expect(screen.getByText('client-a')).toBeTruthy()
  })
})

describe('MonitoringPage: история подключений и ресурсов', () => {
  it('MO-6: поздний ответ прошлой истории ресурсов не перекрывает новый', async () => {
    const first = deferred<ResourceHistory>()
    const second = deferred<ResourceHistory>()
    api.getResourceHistory
      .mockReset()
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)

    renderPage('/monitoring?tab=resources&scope=node')
    await waitFor(() => expect(api.getResourceHistory).toHaveBeenCalledTimes(1))
    fireEvent.click(await screen.findByRole('button', { name: 'res-7d' }))
    await waitFor(() => expect(api.getResourceHistory).toHaveBeenCalledTimes(2))

    await act(async () => {
      second.resolve(resourceHistory('7d', 777))
    })
    expect(await screen.findByText('7d:777')).toBeTruthy()

    await act(async () => {
      first.resolve(resourceHistory('1d', 111))
    })
    expect(screen.queryByText('1d:111')).toBeNull()
    expect(screen.getByText('7d:777')).toBeTruthy()
  })

  it('MO-6: ошибка истории ресурсов скрывает старые данные и показывается', async () => {
    api.getResourceHistory
      .mockReset()
      .mockResolvedValueOnce(resourceHistory('1d', 111))
      .mockRejectedValueOnce(new api.ApiError('история узла недоступна'))

    renderPage('/monitoring?tab=resources&scope=node')
    expect(await screen.findByText('1d:111')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'res-7d' }))

    expect(await screen.findByText('история узла недоступна')).toBeTruthy()
    expect(screen.queryByText('1d:111')).toBeNull()
  })

  it('MO-6: поздний ответ прошлой истории подключений не перекрывает новый', async () => {
    const first = deferred<ConnectionHistoryResponse>()
    const second = deferred<ConnectionHistoryResponse>()
    api.getConnectionHistory
      .mockReset()
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)

    renderPage()
    await waitFor(() => expect(api.getConnectionHistory).toHaveBeenCalledTimes(1))
    fireEvent.click(await screen.findByRole('button', { name: 'hist-6h' }))
    await waitFor(() => expect(api.getConnectionHistory).toHaveBeenCalledTimes(2))

    await act(async () => {
      second.resolve(connectionHistory('6h', ['2026-12-17T06:00:00']))
    })
    expect(await screen.findByText('2026-12-17T06:00:00')).toBeTruthy()

    await act(async () => {
      first.resolve(connectionHistory('1h', ['2026-12-17T01:00:00']))
    })
    expect(screen.queryByText('2026-12-17T01:00:00')).toBeNull()
    expect(screen.getByText('2026-12-17T06:00:00')).toBeTruthy()
  })

  it('MO-6: ошибка истории подключений не проглатывается и скрывает старые точки', async () => {
    api.getConnectionHistory
      .mockReset()
      .mockResolvedValueOnce(connectionHistory('1h', ['2026-12-17T01:00:00']))
      .mockRejectedValueOnce(new api.ApiError('история подключений недоступна'))

    renderPage()
    expect(await screen.findByText('2026-12-17T01:00:00')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'hist-6h' }))

    expect(await screen.findByText('история подключений недоступна')).toBeTruthy()
    expect(screen.queryByText('2026-12-17T01:00:00')).toBeNull()
  })
})

describe('MonitoringPage: ручное обновление', () => {
  it('MO-7: ручное обновление передаёт bypass_cache и не откатывает более новый снимок', async () => {
    api.getMonitoring
      .mockReset()
      .mockResolvedValueOnce(
        overview({
          timestamp: '2026-12-17T10:00:00',
          openvpn_clients: [ovpnClient('client-initial')],
        }),
      )
      .mockResolvedValueOnce(
        overview({
          timestamp: '2026-12-17T09:00:00',
          openvpn_clients: [ovpnClient('client-stale')],
        }),
      )

    renderPage()
    expect(await screen.findByText('client-initial')).toBeTruthy()
    await waitFor(() => expect(streamState.onData).toBeTypeOf('function'))

    act(() => {
      streamState.onData?.(
        overview({
          timestamp: '2026-12-17T11:00:00',
          openvpn_clients: [ovpnClient('client-fresh')],
        }),
      )
    })
    expect(await screen.findByText('client-fresh')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'manual-refresh' }))
    await waitFor(() => expect(api.getMonitoring).toHaveBeenCalledTimes(2))

    expect(api.getMonitoring).toHaveBeenLastCalledWith('node', 'dedupe', { bypassCache: true })
    expect(screen.queryByText('client-stale')).toBeNull()
    expect(screen.getByText('client-fresh')).toBeTruthy()
  })

  it('MO-7: снимок served_from_cache не подписывается как успешно обновлённый', async () => {
    api.getMonitoring
      .mockReset()
      .mockResolvedValueOnce(overview({ timestamp: '2026-12-17T10:00:00' }))
      .mockResolvedValueOnce(
        overview({ timestamp: '2026-12-17T11:00:00', served_from_cache: true }),
      )

    renderPage()
    expect(await screen.findByText('VPN-клиенты')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'manual-refresh' }))

    await waitFor(() => expect(api.getMonitoring).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(notif.success).toHaveBeenCalledTimes(1))
    expect(notif.success).not.toHaveBeenCalledWith('Данные мониторинга обновлены')
  })
})

describe('MonitoringPage: поток и автообновление', () => {
  it('MO-8: ошибка SSE показывается и включает резервное обновление', async () => {
    renderPage()
    await waitFor(() => expect(streamState.onError).toBeTypeOf('function'))
    await waitFor(() => expect(api.getMonitoring).toHaveBeenCalledTimes(1))

    // Пока поток исправен, таймер тех же данных не запрашивает.
    await act(async () => {
      uiState.autoRefresh?.onAutoRefresh?.()
    })
    expect(api.getMonitoring).toHaveBeenCalledTimes(1)

    await act(async () => {
      streamState.onError?.('поток мониторинга упал')
    })

    expect(screen.getByText(/поток мониторинга упал/)).toBeTruthy()
    expect(notif.error).toHaveBeenCalledWith('поток мониторинга упал')
    expect(uiState.autoRefresh?.onAutoRefresh).toBeTypeOf('function')

    await act(async () => {
      uiState.autoRefresh?.onAutoRefresh?.()
    })
    await waitFor(() => expect(api.getMonitoring).toHaveBeenCalledTimes(2))
  })
})

describe('MonitoringPage: фильтры и счётчики подключений', () => {
  it('MO-9: сохранённый фильтр узла не применяется к активному узлу и сбрасывается', async () => {
    localStorage.setItem('noc-monitoring:filterNode', 'node-b')
    api.getMonitoring
      .mockReset()
      .mockResolvedValue(
        overview({
          openvpn_clients: [
            ovpnClient('client-a', {
              node_id: 1,
              node_name: 'node-a',
              active_node_id: 1,
              active_node_name: 'node-a',
            }),
          ],
        }),
      )

    renderPage()
    expect(await screen.findByText('client-a')).toBeTruthy()
    await waitFor(() => expect(localStorage.getItem('noc-monitoring:filterNode')).toBe(''))
  })

  it('MO-10: офлайн-пир WireGuard показывается при выключенном «Только онлайн»', async () => {
    api.getMonitoring
      .mockReset()
      .mockResolvedValue(overview({ wireguard_peers: [wgPeer('wg-offline')] }))

    renderPage()
    fireEvent.click(await screen.findByRole('switch'))

    expect(await screen.findByText('wg-offline')).toBeTruthy()
    expect(screen.queryByText('Нет подключённых клиентов')).toBeNull()
  })

  it('MO-11: счётчик онлайн учитывает фильтр города', async () => {
    localStorage.setItem('noc-monitoring:filterCity', 'Москва')
    api.getMonitoring.mockReset().mockResolvedValue(
      overview({
        openvpn_clients: [
          ovpnClient('client-msk', { city: 'Москва' }),
          ovpnClient('client-kzn', { city: 'Казань' }),
        ],
      }),
    )

    renderPage()
    expect(await screen.findByText('client-msk')).toBeTruthy()
    expect(screen.queryByText('client-kzn')).toBeNull()
    expect(screen.getByText('1 онлайн из 2')).toBeTruthy()
    expect(screen.queryByText('2 онлайн')).toBeNull()
  })

  it('MO-11: в режиме пользователей число подключений равно отфильтрованным строкам', async () => {
    localStorage.setItem('noc-monitoring:filterCity', 'Москва')
    localStorage.setItem('noc-monitoring:connectionsView', 'users')
    api.getMonitoring.mockReset().mockResolvedValue(
      overview({
        openvpn_clients: [
          ovpnClient('client-msk', { city: 'Москва', owner_id: 1, owner_username: 'owner-a' }),
          ovpnClient('client-kzn', { city: 'Казань', owner_id: 1, owner_username: 'owner-a' }),
        ],
      }),
    )

    renderPage()
    expect(
      await screen.findByText(/1 пользователей · 1 онлайн · 1 подключений/),
    ).toBeTruthy()
    expect(screen.queryByText(/2 подключений/)).toBeNull()
  })
})

describe('IncidentJournal', () => {
  beforeEach(() => {
    api.getIncident.mockReset()
    api.changeIncident.mockReset()
    // jsdom has a dialog element, but no native modal methods.
    const proto = HTMLDialogElement.prototype
    const previous = ['showModal', 'close'].map((key) => Object.getOwnPropertyDescriptor(proto, key))
    Object.assign(proto, {
      showModal(this: HTMLDialogElement) { this.open = true },
      close(this: HTMLDialogElement) { this.open = false },
    })
    return () => {
      for (const [index, key] of ['showModal', 'close'].entries()) {
        const descriptor = previous[index]
        if (descriptor) Object.defineProperty(proto, key, descriptor)
        else Reflect.deleteProperty(proto, key)
      }
    }
  })

  const row = { id: 8, admins: [], history: [], opened_at: '2026-12-17T10:00:00', version: 1 }

  it('keeps unsent incident text when the administrator cancels dismissal', async () => {
    const close = vi.fn()
    api.getIncident.mockResolvedValueOnce(row)
    const view = render(<IncidentJournal initial={8} close={close} refresh={vi.fn()} />)
    const field = await screen.findByRole('textbox')
    fireEvent.change(field, { target: { value: 'context for next shift' } })
    const modal = screen.getByRole('dialog')
    fireEvent(modal, new Event('cancel', { cancelable: true }))
    expect(close).not.toHaveBeenCalled()
    expect(screen.queryByRole('textbox')).toBeNull()
    fireEvent(modal, new Event('cancel', { cancelable: true }))
    expect((screen.getByRole('textbox') as HTMLInputElement).value).toBe('context for next shift')
    expect(document.activeElement).toBe(field)
    view.unmount()
  })

  it('blocks stale writes until refresh succeeds and submits the draft only on explicit retry', async () => {
    const updated = { ...row, version: 2, assignee: 'alpha' }
    api.getIncident.mockResolvedValueOnce(row).mockRejectedValueOnce(new Error()).mockResolvedValueOnce(updated)
    api.changeIncident.mockRejectedValueOnce(Object.assign(new api.ApiError('stale'), { status: 409 }))
      .mockResolvedValueOnce({ ...updated, version: 3 })
    render(<IncidentJournal initial={8} close={vi.fn()} refresh={vi.fn()} />)
    const input = await screen.findByRole<HTMLInputElement>('textbox')
    fireEvent.change(input, { target: { value: 'draft' } })
    fireEvent.submit(input.form!)
    for (let attempt = 0; attempt < 2; attempt++) {
      const alert = await screen.findByRole('alert')
      expect(document.activeElement).toBe(alert)
      expect(input.value).toBe('draft')
      fireEvent.submit(input.form!)
      expect(api.changeIncident).toHaveBeenCalledTimes(1)
      fireEvent.click(alert.querySelector('button')!)
    }
    await waitFor(() => expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe('alpha'))
    expect(api.changeIncident).toHaveBeenCalledTimes(1)
    fireEvent.submit(input.form!)
    expect(api.changeIncident).toHaveBeenLastCalledWith(updated, 'comment', 'draft')
    await waitFor(() => expect(input.value).toBe(''))
  })
})
