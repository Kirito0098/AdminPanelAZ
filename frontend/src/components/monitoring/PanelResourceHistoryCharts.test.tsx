// @vitest-environment jsdom
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PanelResourceHistoryCharts from './PanelResourceHistoryCharts'
import type { PanelResourceHistory } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getPanelResourceHistory: vi.fn<() => Promise<unknown>>(),
  getPanelResourceCurrent: vi.fn<() => Promise<unknown>>(() => Promise.reject(new Error('off'))),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), error: vi.fn() }),
}))
// Графики в тесте не нужны: assertions идут по подписям карточек.
vi.mock('./ChartResponsive', () => ({
  ChartResponsive: () => null,
}))

function history(period: string, sampleCount: number): PanelResourceHistory {
  return { period, sample_count: sampleCount, points: [] }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

beforeEach(() => {
  api.getPanelResourceHistory.mockReset()
})

afterEach(cleanup)

describe('PanelResourceHistoryCharts смена периода', () => {
  it('задержанный ответ прежнего периода не перекрывает новый', async () => {
    const first = deferred<PanelResourceHistory>()
    const second = deferred<PanelResourceHistory>()
    api.getPanelResourceHistory
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)

    const view = render(
      <PanelResourceHistoryCharts period="1d" onPeriodChange={() => {}} />,
    )
    await waitFor(() => expect(api.getPanelResourceHistory).toHaveBeenCalledTimes(1))

    view.rerender(<PanelResourceHistoryCharts period="30d" onPeriodChange={() => {}} />)
    await waitFor(() => expect(api.getPanelResourceHistory).toHaveBeenCalledTimes(2))

    await act(async () => {
      second.resolve(history('30d', 333))
    })
    // Старый ответ «1 день» приходит последним.
    await act(async () => {
      first.resolve(history('1d', 111))
    })

    expect(screen.queryByText(/333 снимков/)).toBeTruthy()
    expect(screen.queryByText(/111 снимков/)).toBeNull()
  })
})
