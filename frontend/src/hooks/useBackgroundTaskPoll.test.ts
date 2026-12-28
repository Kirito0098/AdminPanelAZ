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
      throw new ApiError('boom', 400)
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

  it.each([
    { keepPrevious: false, expected: ['B'] },
    { keepPrevious: true, expected: ['A', 'B'] },
  ])('a late answer for the previous task does not stop the new poll ($keepPrevious)', async ({ keepPrevious, expected }) => {
    const done: string[] = []
    let answerA: (value: BackgroundTask) => void = () => {}
    const statusesB: BackgroundTask['status'][] = ['running', 'running', 'completed']
    const { result } = renderHook(() => useBackgroundTaskPoll())
    const onComplete = (finished: BackgroundTask) => done.push(finished.task_id)

    act(() => result.current.startPoll('A', { fetchTask: () => new Promise((resolve) => { answerA = resolve }), onComplete }))
    act(() => result.current.startPoll('B', { fetchTask: async () => task('B', statusesB.shift() ?? 'completed'), onComplete, keepPrevious }))
    await flush()
    answerA(task('A', 'completed'))
    await flush()
    expect(result.current.task?.task_id).toBe('B')
    expect(result.current.polling).toBe(true)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })

    expect(done).toEqual(expected)
    expect(result.current.polling).toBe(false)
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
      throw new ApiError('boom', 400)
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

  it.each([
    { name: 'a finished task is reported after the tab slept past the limit', back: true, done: 1, failed: 0 },
    { name: 'an outage longer than the limit ends once, without calling the task failed', back: false, done: 0, failed: 1 },
  ])('$name', async ({ back, done, failed }) => {
    const onComplete = vi.fn()
    const onError = vi.fn()
    let online = true
    const fetchTask = vi.fn(async () => {
      if (!online) throw new ApiError('нет связи', 0)
      return task('S', back && fetchTask.mock.calls.length > 1 ? 'completed' : 'running')
    })
    const { result } = renderHook(() => useBackgroundTaskPoll())

    act(() => result.current.startPoll('S', { fetchTask, onComplete, onError }))
    await flush()
    online = back
    vi.setSystemTime(Date.now() + 16 * 60_000)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })

    expect(onComplete).toHaveBeenCalledTimes(done)
    expect(onError).toHaveBeenCalledTimes(failed)
  })
})
