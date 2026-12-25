// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ServerMonitorPage from '@/pages/ServerMonitorPage'
import { formatDateTime } from '@/lib/datetime'
import type { BandwidthChart, ResourceHistory, ServerMetrics } from '@/types'

type ResourceChartsProps = {
  data: ResourceHistory | null
  error?: string | null
  description?: string
  disabledReason?: string | null
  onPeriodChange: (period: '1d' | '7d' | '30d') => void
}

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getServerMetrics: vi.fn<() => Promise<unknown>>(),
  getServerInterfaces: vi.fn<() => Promise<unknown>>(),
  getBandwidthChart: vi.fn<() => Promise<unknown>>(),
  getResourceHistory: vi.fn<() => Promise<unknown>>(),
  getStreamTicket: vi.fn<() => Promise<string>>(),
}))

const nodeCtx = vi.hoisted(() => ({
  loading: false,
  activeNode: null as { id: number; name: string; status: string; is_local: boolean } | null,
}))

const featureModules = vi.hoisted(() => ({
  enabled: { resource_monitor: true, resource_metrics: true } as Record<string, boolean>,
}))

const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
  info: vi.fn(),
}))

const progress = vi.hoisted(() => ({
  startGlobal: vi.fn(),
  doneGlobal: vi.fn(),
  withInline: async (fn: () => Promise<unknown>) => fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { role: 'admin' } }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({ activeNode: nodeCtx.activeNode, loading: nodeCtx.loading }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({
    isEnabled: (key: string) => featureModules.enabled[key] ?? true,
  }),
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => progress,
}))
vi.mock('@/components/monitoring/ChartResponsive', () => ({
  ChartResponsive: () => null,
}))
vi.mock('@/components/monitoring/ResourceHistoryCharts', () => ({
  default: (props: ResourceChartsProps) => (
    <div>
      <span data-testid="resource-description">{props.description}</span>
      {props.error ? <span>{props.error}</span> : null}
      {props.disabledReason ? <span>{props.disabledReason}</span> : null}
      <button type="button" onClick={() => props.onPeriodChange('7d')}>
        Период ресурсов 7д
      </button>
    </div>
  ),
}))

const NODE_A = { id: 1, name: 'node-a', status: 'online', is_local: true }
const NODE_B = { id: 2, name: 'node-b', status: 'online', is_local: false }

class FakeWebSocket {
  static instances: FakeWebSocket[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  readonly url: string

  constructor(url: string) {
    this.url = url
    FakeWebSocket.instances.push(this)
  }

  close() {}

  emitOpen() {
    this.onopen?.()
  }

  emitMessage(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) })
  }
}

function metricsFor(hostname: string): ServerMetrics {
  return {
    hostname,
    cpu_percent: 12,
    memory_percent: 34,
    memory_used: 1,
    memory_total: 4,
    disk_percent: 56,
    uptime: `1д ${hostname}`,
    load_average: { load_1m: 0.1, load_5m: 0.2, load_15m: 0.3 },
    timestamp: '2026-12-17T09:00:00Z',
    node_name: hostname,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

function renderPage() {
  return render(
    <MemoryRouter>
      <ServerMonitorPage />
    </MemoryRouter>,
  )
}

async function waitForInitialLoad() {
  await screen.findByText(/host-A/)
  await waitFor(() => expect(api.getBandwidthChart).toHaveBeenCalledTimes(1))
  await waitFor(() => expect(api.getResourceHistory).toHaveBeenCalledTimes(1))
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
  nodeCtx.activeNode = NODE_A
  nodeCtx.loading = false
  featureModules.enabled = { resource_monitor: true, resource_metrics: true }
  FakeWebSocket.instances = []
  vi.stubGlobal('WebSocket', FakeWebSocket)

  api.getServerMetrics.mockReset()
  api.getServerInterfaces.mockReset()
  api.getBandwidthChart.mockReset()
  api.getResourceHistory.mockReset()
  api.getStreamTicket.mockReset()
  api.getServerMetrics.mockResolvedValue(metricsFor('host-A'))
  api.getServerInterfaces.mockResolvedValue({
    interfaces: ['eth0'],
    groups: {},
    primary_interface: 'eth0',
  })
  api.getBandwidthChart.mockResolvedValue({
    iface: 'eth0',
    range: '1d',
    labels: [],
    timestamps: [],
    rx_mbps: [],
    tx_mbps: [],
  })
  api.getResourceHistory.mockResolvedValue({
    node_id: 1,
    node_name: 'node-a',
    period: '1d',
    sample_count: 0,
    points: [],
  })
  api.getStreamTicket.mockImplementation(() => new Promise<string>(() => {}))

  notif.success.mockReset()
  notif.error.mockReset()
  notif.warning.mockReset()
  notif.info.mockReset()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  nodeCtx.activeNode = null
})

describe('ServerMonitorPage обновление и ошибки', () => {
  it('при частичном сбое «Обновить» показывает предупреждение, а не успех', async () => {
    renderPage()
    await waitForInitialLoad()

    api.getBandwidthChart.mockRejectedValueOnce(new api.ApiError('Сеть vnStat недоступна'))
    fireEvent.click(screen.getByRole('button', { name: /Обновить/ }))

    await waitFor(() => expect(notif.warning).toHaveBeenCalled())
    expect(notif.success).not.toHaveBeenCalled()
    expect(notif.error).toHaveBeenCalledWith('Сеть vnStat недоступна')
  })

  it('ошибка обновления при загруженных метриках не скрывает страницу', async () => {
    renderPage()
    await waitForInitialLoad()

    api.getServerMetrics.mockRejectedValueOnce(new api.ApiError('Агент перезапускается'))
    fireEvent.click(screen.getByRole('button', { name: /Обновить/ }))

    expect(await screen.findByText('Агент перезапускается')).toBeTruthy()
    expect(screen.queryByText('Метрики недоступны')).toBeNull()
    expect(screen.getByText(/host-A/)).toBeTruthy()
  })

  it('«Обновить» оставляет выбранный интерфейс, хотя основной другой', async () => {
    renderPage()
    await waitForInitialLoad()
    // Основным стал другой интерфейс, а выбранный остался в списке.
    api.getServerInterfaces.mockResolvedValue({
      interfaces: ['tun0', 'eth0'],
      groups: {},
      primary_interface: 'tun0',
    })
    api.getBandwidthChart.mockClear()

    fireEvent.click(screen.getByRole('button', { name: /Обновить/ }))

    await waitFor(() => expect(notif.success).toHaveBeenCalled())
    expect(api.getBandwidthChart.mock.calls).toEqual([['eth0', '1d']])
  })
})

describe('ServerMonitorPage WebSocket', () => {
  it('ошибка в тике сбрасывает live-значения и показывает предупреждение', async () => {
    api.getStreamTicket.mockResolvedValue('ticket')
    renderPage()
    await waitForInitialLoad()
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1))

    const socket = FakeWebSocket.instances[0]
    await act(async () => {
      socket.emitOpen()
      socket.emitMessage({
        cpu_percent: 50,
        memory_percent: 60,
        bandwidth: { rx_mbps_latest: 1.5, tx_mbps_latest: 2.5 },
      })
    })
    expect(screen.getByText('1.5 Mbps')).toBeTruthy()

    await act(async () => {
      socket.emitMessage({ error: 'Метрики узла временно недоступны' })
    })

    expect(screen.queryByText('1.5 Mbps')).toBeNull()
    expect(screen.getByText('Метрики узла временно недоступны')).toBeTruthy()
    expect(notif.error).toHaveBeenCalledWith('Метрики узла временно недоступны')
  })

  it('тик без bandwidth очищает прежний live RX/TX', async () => {
    api.getStreamTicket.mockResolvedValue('ticket')
    renderPage()
    await waitForInitialLoad()
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1))

    const socket = FakeWebSocket.instances[0]
    await act(async () => {
      socket.emitMessage({
        cpu_percent: 50,
        memory_percent: 60,
        bandwidth: { rx_mbps_latest: 1.5, tx_mbps_latest: 2.5 },
      })
    })
    expect(screen.getByText('1.5 Mbps')).toBeTruthy()

    await act(async () => {
      socket.emitMessage({ cpu_percent: 51, memory_percent: 61, timestamp: '2026-12-17T10:00:00Z' })
    })

    expect(screen.queryByText('1.5 Mbps')).toBeNull()
  })

  it('ошибка получения тикета показывается пользователю', async () => {
    api.getStreamTicket.mockRejectedValueOnce(new api.ApiError('Поток метрик запрещён'))
    renderPage()
    await screen.findByText(/host-A/)

    expect(await screen.findByText('Поток метрик запрещён')).toBeTruthy()
    await waitFor(() => expect(notif.error).toHaveBeenCalledWith('Поток метрик запрещён'))
  })

  it('WS-тик обновляет диск, load average, uptime и время снимка', async () => {
    api.getStreamTicket.mockResolvedValue('ticket')
    renderPage()
    await waitForInitialLoad()
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1))

    await act(async () => {
      FakeWebSocket.instances[0].emitMessage({
        cpu_percent: 77,
        memory_percent: 88,
        memory_used: 8,
        memory_total: 16,
        disk_percent: 91,
        load_average: { load_1m: 3.5, load_5m: 2.5, load_15m: 1.5 },
        uptime: '9д 8ч 7м',
        timestamp: '2026-12-17T12:00:00Z',
      })
    })

    expect(screen.getByText('91%')).toBeTruthy()
    expect(screen.getByText('3.50')).toBeTruthy()
    expect(screen.getByText('9д 8ч 7м')).toBeTruthy()
    expect(screen.getByText(`Снимок: ${formatDateTime('2026-12-17T12:00:00Z')}`)).toBeTruthy()
  })
})

describe('ServerMonitorPage периоды и данные vnStat', () => {
  it('ошибка смены периода трафика показывает ошибку без старого графика', async () => {
    api.getBandwidthChart.mockResolvedValueOnce({
      iface: 'eth0',
      range: '1d',
      labels: ['00:00'],
      timestamps: ['2026-12-17T00:00:00Z'],
      rx_mbps: [1],
      tx_mbps: [1],
    })
    renderPage()
    await waitForInitialLoad()

    api.getBandwidthChart.mockRejectedValueOnce(new api.ApiError('Сеть vnStat 7д'))
    fireEvent.click(screen.getByRole('button', { name: '7 дней' }))

    expect(await screen.findByText('Сеть vnStat 7д')).toBeTruthy()
    expect(screen.getByText(/История пропускной способности · 7 дней/)).toBeTruthy()
  })

  it('ошибка смены периода истории ресурсов не показывает старый sample_count', async () => {
    const history: ResourceHistory = {
      node_id: 1,
      node_name: 'node-a',
      period: '1d',
      sample_count: 5,
      points: [
        {
          timestamp: '2026-12-17T00:00:00Z',
          cpu_percent: 1,
          memory_percent: 2,
          memory_used_mb: 3,
          memory_total_mb: 4,
          disk_percent: 5,
        },
      ],
    }
    api.getResourceHistory.mockResolvedValueOnce(history)
    renderPage()
    await waitForInitialLoad()
    expect(await screen.findByText(/5 точек/)).toBeTruthy()

    api.getResourceHistory.mockRejectedValueOnce(new api.ApiError('История недоступна'))
    fireEvent.click(screen.getByRole('button', { name: 'Период ресурсов 7д' }))

    expect(await screen.findByText('История недоступна')).toBeTruthy()
    expect(screen.queryByText(/5 точек/)).toBeNull()
    expect(screen.getByText(/· 7 дней/)).toBeTruthy()
  })

  it('паддированные пустые точки vnStat считаются отсутствием данных', async () => {
    const padded = {
      iface: 'eth0',
      range: '1d',
      labels: ['', ''],
      timestamps: ['', ''],
      rx_mbps: [0, 0],
      tx_mbps: [0, 0],
    } as BandwidthChart
    api.getBandwidthChart.mockResolvedValueOnce(padded)
    renderPage()
    await waitForInitialLoad()

    expect(await screen.findByText('Нет данных vnStat')).toBeTruthy()
  })

  it('при отключённом сборе метрик показывает понятное состояние истории', async () => {
    featureModules.enabled = { resource_monitor: false, resource_metrics: true }
    renderPage()
    await waitForInitialLoad()

    expect(await screen.findByText(/Сбор метрик ресурсов отключён/)).toBeTruthy()
  })
})

describe('ServerMonitorPage смена активного узла', () => {
  it('метрики прежнего узла не применяются к новому при позднем ответе', async () => {
    const metricsA = deferred<ServerMetrics>()
    const metricsB = deferred<ServerMetrics>()
    api.getServerMetrics
      .mockReturnValueOnce(metricsA.promise)
      .mockReturnValueOnce(metricsB.promise)

    const view = renderPage()
    await waitFor(() => expect(api.getServerMetrics).toHaveBeenCalledTimes(1))

    nodeCtx.activeNode = NODE_B
    view.rerender(
      <MemoryRouter>
        <ServerMonitorPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(api.getServerMetrics).toHaveBeenCalledTimes(2))

    await act(async () => {
      metricsB.resolve(metricsFor('host-B'))
    })
    await act(async () => {
      metricsA.resolve(metricsFor('host-A'))
    })

    expect(screen.getAllByText(/host-B/).length).toBeGreaterThan(0)
    expect(screen.queryAllByText(/host-A/)).toHaveLength(0)
  })

  it('график пропускной способности не перезаписывается поздним ответом прежнего периода', async () => {
    api.getServerMetrics.mockResolvedValue(metricsFor('host-A'))
    const bw1d = deferred<BandwidthChart>()
    const bw7d = deferred<BandwidthChart>()
    api.getBandwidthChart.mockReturnValueOnce(bw1d.promise).mockReturnValueOnce(bw7d.promise)

    renderPage()
    await screen.findByText(/История пропускной способности/)
    await waitFor(() => expect(api.getBandwidthChart).toHaveBeenCalledTimes(1))

    fireEvent.click(screen.getByRole('button', { name: '7 дней' }))
    await waitFor(() => expect(api.getBandwidthChart).toHaveBeenCalledTimes(2))

    await act(async () => {
      bw7d.resolve({ error: 'ERR-7D' } as unknown as BandwidthChart)
    })
    await act(async () => {
      bw1d.resolve({ error: 'ERR-1D' } as unknown as BandwidthChart)
    })

    expect(screen.queryByText('ERR-7D')).toBeTruthy()
    expect(screen.queryByText('ERR-1D')).toBeNull()
  })
})
