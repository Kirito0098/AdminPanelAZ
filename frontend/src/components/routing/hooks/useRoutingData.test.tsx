// @vitest-environment jsdom
import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useRoutingData } from './useRoutingData'
import type { RoutingOverview } from '@/types'

const api = vi.hoisted(() => ({
  getRoutingOverview: vi.fn<() => Promise<unknown>>(),
  getCidrDbStatus: vi.fn<() => Promise<unknown>>(async () => ({ active_task: null })),
  getCidrDbStatusSummary: vi.fn<() => Promise<unknown>>(async () => ({ total_cidrs: 1 })),
  getAntifilterStatus: vi.fn<() => Promise<unknown>>(async () => ({ enabled: false })),
}))

const progress = vi.hoisted(() => ({ active: 0 }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), error: vi.fn() }),
}))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({
    startGlobal: () => {
      progress.active += 1
    },
    doneGlobal: () => {
      progress.active -= 1
    },
  }),
}))

function overview(nodeName: string): RoutingOverview {
  return { node_name: nodeName, providers: [] } as unknown as RoutingOverview
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

type HookProps = Parameters<typeof useRoutingData>[0]

function makeProps(nodeId: number | null): HookProps {
  return {
    nodeId,
    nodeLoading: false,
    syncActivePipelineTask: vi.fn(),
    loadRef: { current: async () => {} },
    loadPipelineMetaRef: { current: async () => {} },
  }
}

beforeEach(() => {
  api.getRoutingOverview.mockReset()
  progress.active = 0
})

describe('useRoutingData смена активного узла', () => {
  it('данные прежнего узла сбрасываются и не перекрывают новый узел', async () => {
    const ovA = deferred<RoutingOverview>()
    const ovB = deferred<RoutingOverview>()
    api.getRoutingOverview.mockReturnValueOnce(ovA.promise).mockReturnValueOnce(ovB.promise)

    const { result, rerender } = renderHook(
      (props: HookProps) => useRoutingData(props),
      { initialProps: makeProps(1) },
    )
    await waitFor(() => expect(api.getRoutingOverview).toHaveBeenCalledTimes(1))

    await act(async () => {
      ovA.resolve(overview('node-a'))
    })
    expect(result.current.data?.node_name).toBe('node-a')
    expect(result.current.cidrDb).not.toBeNull()

    rerender(makeProps(2))
    // Смена узла: старые данные показываются не должны — только скелетон.
    expect(result.current.data).toBeNull()
    expect(result.current.cidrDb).toBeNull()
    expect(result.current.antifilter).toBeNull()
    await waitFor(() => expect(api.getRoutingOverview).toHaveBeenCalledTimes(2))

    await act(async () => {
      ovB.resolve(overview('node-b'))
    })
    expect(result.current.data?.node_name).toBe('node-b')
  })

  it('повторная ручная загрузка того же узла не обнуляет данные', async () => {
    api.getRoutingOverview.mockResolvedValue(overview('node-a'))
    const props = makeProps(1)
    const { result, rerender } = renderHook(
      (hookProps: HookProps) => useRoutingData(hookProps),
      { initialProps: props },
    )
    await waitFor(() => expect(result.current.data?.node_name).toBe('node-a'))

    rerender(props)
    await act(async () => {
      await result.current.load({ manual: true })
    })
    expect(result.current.data?.node_name).toBe('node-a')
  })

  it('глобальный прогресс не залипает, если узел сменился во время первой загрузки', async () => {
    const ovA = deferred<RoutingOverview>()
    const ovB = deferred<RoutingOverview>()
    api.getRoutingOverview.mockReturnValueOnce(ovA.promise).mockReturnValueOnce(ovB.promise)

    const { rerender } = renderHook((props: HookProps) => useRoutingData(props), {
      initialProps: makeProps(1),
    })
    await waitFor(() => expect(api.getRoutingOverview).toHaveBeenCalledTimes(1))
    expect(progress.active).toBe(1)

    rerender(makeProps(2))
    await waitFor(() => expect(api.getRoutingOverview).toHaveBeenCalledTimes(2))
    expect(progress.active).toBe(2)

    await act(async () => {
      ovA.resolve(overview('node-a'))
    })
    await act(async () => {
      ovB.resolve(overview('node-b'))
    })

    expect(progress.active).toBe(0)
  })
})
