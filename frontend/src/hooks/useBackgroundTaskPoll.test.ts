// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { useBackgroundTaskPoll } from './useBackgroundTaskPoll'
import type { BackgroundTask } from '@/types'

const task = (id: string, status: BackgroundTask['status']): BackgroundTask => ({
  task_id: id,
  task_type: 'system_update',
  status,
  message: '',
  progress_percent: 0,
  progress_stage: '',
})

async function flush() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useBackgroundTaskPoll', () => {
  it('reports errors for the current task, not a finished previous one', async () => {
    const onError = vi.fn()
    const completedFetch = vi.fn(async () => task('A', 'completed'))
    const failingFetch = vi.fn(async () => {
      throw new ApiError('boom', 500)
    })
    const { result } = renderHook(() => useBackgroundTaskPoll())

    act(() => result.current.startPoll('A', { fetchTask: completedFetch, onComplete: vi.fn() }))
    await flush()

    act(() => result.current.startPoll('B', { fetchTask: failingFetch, onError }))
    await flush()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })

    expect(onError).toHaveBeenCalled()
    expect(onError.mock.calls[0][0]?.task_id).toBe('B')
  })

  it('backs off on 429 instead of polling every default interval', async () => {
    const timestamps: number[] = []
    const fetchTask = vi.fn(async () => {
      timestamps.push(Date.now())
      if (timestamps.length < 3) throw new ApiError('Слишком много запросов', 429)
      return task('T', 'completed')
    })
    const { result } = renderHook(() => useBackgroundTaskPoll())

    act(() => result.current.startPoll('T', { fetchTask }))
    await flush()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500)
    })
    await flush()
    expect(fetchTask).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000)
    })
    await flush()
    expect(fetchTask).toHaveBeenCalledTimes(2)

    const gap = timestamps[1] - timestamps[0]
    expect(gap).toBeGreaterThanOrEqual(5000)
  })

  it('does not notify twice after the poll stopped', async () => {
    const onError = vi.fn()
    const fetchTask = vi.fn(async () => {
      throw new ApiError('boom', 500)
    })
    const { result } = renderHook(() => useBackgroundTaskPoll())

    act(() => result.current.startPoll('C', { fetchTask, onError }))
    await flush()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })

    expect(onError).toHaveBeenCalledTimes(1)
  })
})
