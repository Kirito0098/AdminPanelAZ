// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ServerMonitorPage from '@/pages/ServerMonitorPage'
import type { BandwidthChart, ServerMetrics } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getServerMetrics: vi.fn<() => Promise<unknown>>(),
  getServerInterfaces: vi.fn<() => Promise<unknown>>(async () => ({
    interfaces: ['eth0'],
    groups: {},
    primary_interface: 'eth0',
  })),
  getBandwidthChart: vi.fn<() => Promise<unknown>>(),
  getResourceHistory: vi.fn<() => Promise<unknown>>(async () => ({
    period: '1d',
    sample_count: 0,
    points: [],
  })),
  getStreamTicket: vi.fn<() => Promise<string>>(() => Promise.reject(new Error('offline test'))),
}))

const nodeCtx = vi.hoisted(() => ({
  loading: false,
  activeNode: null as { id: number; name: string; status: string; is_local: boolean } | null,
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { role: 'admin' } }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({ activeNode: nodeCtx.activeNode, loading: nodeCtx.loading }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))
const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
  info: vi.fn(),
}));
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))
const progress = vi.hoisted(() => ({
  startGlobal: vi.fn(),
  doneGlobal: vi.fn(),
  withInline: async (fn: () => Promise<unknown>) => fn(),
}));
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => progress,
}))
// Графики в jsdom не нужны: assertions идут по тексту карточек.
vi.mock('@/components/monitoring/ChartResponsive', () => ({
  ChartResponsive: () => null,
}))
vi.mock('@/components/monitoring/ResourceHistoryCharts', () => ({
  default: () => null,
}))

const NODE_A = { id: 1, name: 'node-a', status: 'online', is_local: true }
const NODE_B = { id: 2, name: 'node-b', status: 'online', is_local: false }

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

function metricsFor(hostname: string): ServerMetrics {
  return {
    hostname,
    cpu_percent: 12,
    memory_percent: 34,
    memory_used: 1.5,
    memory_total: 4,
    disk_percent: 56,
    disk_used: 10,
    disk_total: 40,
    timestamp: '2026-12-12T00:00:00',
    node_name: hostname,
  } as unknown as ServerMetrics
}

function renderPage() {
  return render(
    <MemoryRouter>
      <ServerMonitorPage />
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
  nodeCtx.activeNode = NODE_A
  api.getServerMetrics.mockReset()
  api.getBandwidthChart.mockReset()
  api.getBandwidthChart.mockResolvedValue({ timestamps: [], rx_mbps: [], tx_mbps: [] })
})

afterEach(() => {
  cleanup()
  nodeCtx.activeNode = null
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
    // Догоняющий ответ прежнего узла.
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
