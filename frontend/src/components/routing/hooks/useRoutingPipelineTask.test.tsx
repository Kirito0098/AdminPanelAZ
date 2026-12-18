// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { CidrPipelineTask } from '@/types'
import { useRoutingPipelineTask } from './useRoutingPipelineTask'

const notif = vi.hoisted(() => ({
  success: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
}))

const poll = vi.hoisted(() => ({
  startPipelinePoll: vi.fn(),
  syncPipelineTask: vi.fn(),
}))

vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))
vi.mock('@/components/routing/usePipelineTaskPoll', () => ({
  usePipelineTaskPoll: () => ({
    pipelineTask: null,
    pipelinePolling: false,
    startPipelinePoll: poll.startPipelinePoll,
    syncPipelineTask: poll.syncPipelineTask,
  }),
}))

type CompleteHandler = (task: CidrPipelineTask) => void
type ErrorHandler = (task: CidrPipelineTask, message: string) => void

function snapshotTask(result: Record<string, unknown>, status: CidrPipelineTask['status'] = 'completed'): CidrPipelineTask {
  return {
    task_id: 'task-snapshot',
    task_type: 'cidr_db_snapshot',
    status,
    message: 'Операция завершена',
    progress_percent: 100,
    progress_stage: 'Операция завершена',
    result,
  }
}

function setup() {
  let onComplete: CompleteHandler | null = null
  let onError: ErrorHandler | null = null
  poll.startPipelinePoll.mockImplementation(
    (_taskId: string, opts: { onComplete?: CompleteHandler; onError?: ErrorHandler }) => {
      onComplete = opts.onComplete ?? null
      onError = opts.onError ?? null
    },
  )
  const load = vi.fn(async () => {})
  const loadMeta = vi.fn(async () => {})
  const hook = renderHook(() =>
    useRoutingPipelineTask({
      loadRef: { current: load },
      loadPipelineMetaRef: { current: loadMeta },
    }),
  )
  act(() => {
    hook.result.current.attachPipelineTask('task-snapshot', 1, 'Загрузка готовой CIDR БД с GitHub завершена', {
      ingestKind: 'providers',
    })
  })
  return {
    hook,
    complete: async (task: CidrPipelineTask) => {
      await act(async () => {
        onComplete?.(task)
        await Promise.resolve()
      })
    },
    fail: async (task: CidrPipelineTask, message: string) => {
      await act(async () => {
        onError?.(task, message)
        await Promise.resolve()
      })
    },
  }
}

beforeEach(() => {
  notif.success.mockReset()
  notif.warning.mockReset()
  notif.error.mockReset()
  poll.startPipelinePoll.mockReset()
  poll.syncPipelineTask.mockReset()
})

describe('useRoutingPipelineTask тосты снимка CIDR', () => {
  it('частичная загрузка снимка показывает предупреждение с сообщением бэкенда, а не зелёный тост', async () => {
    const { complete } = setup()
    const message =
      'Загружена готовая CIDR БД от 2026-12-16 03:00 UTC: провайдеров 1, не обновлено: 1; не загружены: ripe (пропущен)'
    await complete(
      snapshotTask({
        success: true,
        status: 'partial',
        message,
        providers_updated: 1,
        providers_failed: 0,
        providers_skipped: 1,
        per_provider: {
          ripe: { status: 'skipped', error: 'локальный пул обновлён позже снимка' },
          bgp: { status: 'ok', cidr_count: 10 },
        },
      }),
    )

    expect(notif.warning).toHaveBeenCalledWith(message)
    expect(notif.success).not.toHaveBeenCalled()
    expect(notif.error).not.toHaveBeenCalled()
  })

  it('полная загрузка снимка показывает сообщение бэкенда в зелёном тосте', async () => {
    const { complete } = setup()
    const message = 'Загружена готовая CIDR БД от 2026-12-16 03:00 UTC: провайдеров 12'
    await complete(
      snapshotTask({
        success: true,
        status: 'ok',
        message,
        providers_updated: 12,
        providers_failed: 0,
        providers_skipped: 0,
        per_provider: { bgp: { status: 'ok', cidr_count: 10 } },
      }),
    )

    expect(notif.success).toHaveBeenCalledWith(message)
    expect(notif.warning).not.toHaveBeenCalled()
  })

  it('другие задачи пайплайна по-прежнему показывают свой okMsg', async () => {
    const { complete } = setup()
    await complete({
      task_id: 'task-snapshot',
      task_type: 'cidr_db_refresh',
      status: 'completed',
      message: 'CIDR БД обновлена',
      progress_percent: 100,
      progress_stage: 'Операция завершена',
      result: { success: true },
    })

    expect(notif.success).toHaveBeenCalledWith('Загрузка готовой CIDR БД с GitHub завершена')
    expect(notif.warning).not.toHaveBeenCalled()
  })
})

describe('useRoutingPipelineTask ошибки задачи', () => {
  it.each<[string, CidrPipelineTask, string]>([
    [
      'явная ошибка задачи важнее сообщения таймаута',
      {
        task_id: 'task-2',
        task_type: 'cidr_db_refresh',
        status: 'failed',
        message: 'стадия',
        progress_percent: 30,
        progress_stage: 'стадия',
        error: 'Нет места на диске',
      },
      'Нет места на диске',
    ],
    [
      'при таймауте без ошибки задачи показывается сообщение таймаута, а не этап',
      {
        task_id: 'task-1',
        task_type: 'cidr_db_refresh',
        status: 'running',
        message: 'Провайдер 3/10: ripe…',
        progress_percent: 30,
        progress_stage: 'Провайдер 3/10: ripe…',
      },
      'Превышено время ожидания задачи',
    ],
  ])('%s', async (_name, task, expected) => {
    const { fail } = setup()
    await fail(task, 'Превышено время ожидания задачи')
    expect(notif.error).toHaveBeenCalledWith(expected)
  })
})
