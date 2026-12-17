// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useRoutingPipelineTask } from './hooks/useRoutingPipelineTask'

const startPoll = vi.hoisted(() => vi.fn())
const notify = vi.hoisted(() => ({
  success: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
}))

vi.mock('@/components/routing/usePipelineTaskPoll', () => ({
  usePipelineTaskPoll: () => ({
    pipelineTask: null,
    pipelinePolling: false,
    startPipelinePoll: startPoll,
    syncPipelineTask: vi.fn(),
  }),
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notify,
}))

beforeEach(() => {
  startPoll.mockClear()
  notify.error.mockClear()
})

describe('useRoutingPipelineTask', () => {
  it('при таймауте показывает сообщение таймаута, а не текст последнего этапа', () => {
    const { result } = renderHook(() =>
      useRoutingPipelineTask({
        loadRef: { current: async () => {} },
        loadPipelineMetaRef: { current: async () => {} },
      }),
    )

    act(() => {
      result.current.attachPipelineTask('task-1', 1, 'Готово')
    })
    const [, options] = startPoll.mock.calls[0]

    act(() => {
      options.onError(
        {
          task_id: 'task-1',
          task_type: 'cidr_db_refresh',
          status: 'running',
          message: 'Провайдер 3/10: ripe…',
          progress_percent: 30,
          progress_stage: 'Провайдер 3/10: ripe…',
        },
        'Превышено время ожидания задачи',
      )
    })

    expect(notify.error).toHaveBeenCalledWith('Превышено время ожидания задачи')
  })

  it('если у задачи есть явная ошибка, показывает её', () => {
    const { result } = renderHook(() =>
      useRoutingPipelineTask({
        loadRef: { current: async () => {} },
        loadPipelineMetaRef: { current: async () => {} },
      }),
    )

    act(() => {
      result.current.attachPipelineTask('task-2', 1, 'Готово')
    })
    const [, options] = startPoll.mock.calls[0]

    act(() => {
      options.onError(
        {
          task_id: 'task-2',
          task_type: 'cidr_db_refresh',
          status: 'failed',
          message: 'стадия',
          progress_percent: 30,
          progress_stage: 'стадия',
          error: 'Нет места на диске',
        },
        'Превышено время ожидания задачи',
      )
    })

    expect(notify.error).toHaveBeenCalledWith('Нет места на диске')
  })
})
