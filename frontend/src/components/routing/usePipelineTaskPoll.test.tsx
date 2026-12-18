// @vitest-environment jsdom
import { renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { usePipelineTaskPoll } from './usePipelineTaskPoll'

const startPoll = vi.hoisted(() => vi.fn())

vi.mock('@/hooks/useBackgroundTaskPoll', () => ({
  useBackgroundTaskPoll: () => ({
    task: null,
    polling: false,
    startPoll,
    stopPoll: vi.fn(),
    syncTask: vi.fn(),
  }),
}))
vi.mock('@/api/client', () => ({ getCidrBackgroundTask: vi.fn() }))

beforeEach(() => {
  startPoll.mockClear()
})

describe('usePipelineTaskPoll', () => {
  it('держит опрос задачи не меньше максимального серверного stale-таймаута', () => {
    const { result } = renderHook(() => usePipelineTaskPoll())

    result.current.startPipelinePoll('task-1')

    expect(startPoll).toHaveBeenCalledTimes(1)
    const [, options] = startPoll.mock.calls[0]
    expect(options.intervalMs).toBe(5000)
    expect(options.timeoutMs).toBeGreaterThanOrEqual(3_600_000)
    expect(typeof options.fetchTask).toBe('function')
  })
})
