// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TrafficClientDetails from './TrafficClientDetails'
import type { TrafficChartData, TrafficClientRow } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getTrafficClientSessions: vi.fn<() => Promise<unknown>>(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => false }),
}))
vi.mock('recharts', () => ({
  Area: () => null,
  AreaChart: () => null,
  CartesianGrid: () => null,
  Legend: () => null,
  Tooltip: () => null,
  XAxis: () => null,
  YAxis: () => null,
}))
vi.mock('@/components/monitoring/ChartResponsive', () => ({
  ChartResponsive: ({ children }: { children: (size: { width: number; height: number }) => unknown }) => (
    <div>{children({ width: 600, height: 200 }) as never}</div>
  ),
}))

const row: TrafficClientRow = {
  common_name: 'client-1',
  protocol_type: 'openvpn',
  total_received: 1024,
  total_sent: 512,
  total_bytes: 1536,
  total_received_vpn: 1024,
  total_sent_vpn: 512,
  total_bytes_vpn: 1536,
  total_received_antizapret: 0,
  total_sent_antizapret: 0,
  total_bytes_antizapret: 0,
  traffic_period: 30,
  period_received: 0,
  period_sent: 0,
  total_sessions: 2,
  is_active: true,
}

const chartData: TrafficChartData | null = null

function renderDetails() {
  return render(
    <TrafficClientDetails
      row={row}
      chartData={chartData}
      chartLoading={false}
      retentionDays={30}
      chartMode="preset"
      chartPreset="1d"
      onChartPresetChange={() => {}}
      onChartCustomChange={() => {}}
      onChartApplyCustom={() => {}}
      policy={null}
    />,
  )
}

const emptySessions = {
  client: 'client-1',
  total_sessions: 0,
  unique_sources: 0,
  sources_total: 0,
  sources_truncated: 0,
  unique_virtual_addresses: 0,
  by_source: [],
  recent_sessions: [],
}

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('TrafficClientDetails: сессии по адресам', () => {
  it('403 показывается как ошибка с «Повторить», а не «Нет сохранённых сессий»', async () => {
    api.getTrafficClientSessions.mockRejectedValueOnce(new api.ApiError('Недостаточно прав', 403))

    renderDetails()

    expect(await screen.findByText('Не удалось загрузить сессии')).toBeTruthy()
    expect(screen.getByText('Недостаточно прав')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Нет сохранённых сессий для разбивки по адресам')).toBeNull()
  })

  it('«Повторить» перезапрашивает сессии и пустой успешный ответ показывает пустое состояние', async () => {
    api.getTrafficClientSessions
      .mockRejectedValueOnce(new api.ApiError('Недостаточно прав', 403))
      .mockResolvedValueOnce(emptySessions)

    renderDetails()

    fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText('Нет сохранённых сессий для разбивки по адресам')).toBeTruthy()
    expect(api.getTrafficClientSessions).toHaveBeenCalledTimes(2)
  })
})
