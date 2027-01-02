import { describe, expect, it } from 'vitest'
import { bulkRetryIds, describeBulkConfigOpTask } from '@/lib/bulkConfigOpTask'
import type { BackgroundTask } from '@/types'

function task(partial: Partial<BackgroundTask>): BackgroundTask {
  return {
    task_id: 't1',
    task_type: 'config_bulk_op',
    status: 'completed',
    message: 'Обработано 1/1, ошибок: 0',
    progress_percent: 100,
    progress_stage: 'Массовая операция завершена',
    ...partial,
  }
}

describe('describeBulkConfigOpTask', () => {
  it.each([
    [{}, [2]],
    [{ succeeded: [], truncated: { succeeded: 1 } }, [2]],
    [{ failed: [{ config_id: 2, ok: false, retryable: false }] }, []],
    [{ failed: [], truncated: { failed: 1 } }, null],
    [{ failed: [null] }, null],
    [{ failed: [{ config_id: 1, ok: false }] }, null],
    [{ failed: [{ config_id: 3, ok: false }] }, null],
    [{ failed: [{ config_id: 2, ok: true }] }, null],
    [{ node_id: 8 }, null],
    [{ operation: 'delete' }, null],
    [{ total: 3 }, null],
  ] as const)('checks retry identity and completeness: %j', (patch, expected) => {
    const result = {
      operation: 'unblock', node_id: 7, total: 2,
      succeeded: [{ config_id: 1, ok: true }], failed: [{ config_id: 2, ok: false }],
      ...patch,
    }
    const current = task({ output: JSON.stringify(result) })
    expect(bulkRetryIds(current, {
      taskId: 't1', action: 'unblock', nodeId: 7,
      targets: [{ id: 1, client_name: 'alice' }, { id: 2, client_name: 'alice' }],
    })).toEqual(expected === null ? null : new Set(expected))
    expect(describeBulkConfigOpTask(current).type).not.toBe('success')
  })

  it('warns with failed clients on a partial bulk operation', () => {
    const notice = describeBulkConfigOpTask(
      task({
        message: 'Обработано 2/3, ошибок: 1',
        result: {
          operation: 'delete',
          total: 3,
          succeeded: [{ config_id: 1, client_name: 'alice', ok: true }],
          failed: [{ config_id: 2, client_name: 'ivan', ok: false, error: 'not found' }],
        },
      }),
    )

    expect(notice.type).toBe('warning')
    expect(notice.message).toContain('Обработано 2/3, ошибок: 1')
    expect(notice.message).toContain('ivan')
    expect(notice.message).toContain('not found')
  })

  it('does not report entries dropped from an oversized result as missing', () => {
    const notice = describeBulkConfigOpTask(
      task({
        message: 'Обработано 2000/2000, ошибок: 0',
        result: {
          total: 2000,
          succeeded: [{ config_id: 1, client_name: 'alice', ok: true }],
          failed: [],
          truncated: { succeeded: 1999 },
        },
      }),
    )

    expect(notice).toEqual({ type: 'success', message: 'Обработано 2000/2000, ошибок: 0' })
  })

  it('reports an error when every operation failed', () => {
    const notice = describeBulkConfigOpTask(
      task({
        message: 'Обработано 0/1, ошибок: 1',
        result: {
          total: 1,
          succeeded: [],
          failed: [{ config_id: 7, error: 'узел недоступен' }],
        },
      }),
    )

    expect(notice.type).toBe('error')
    expect(notice.message).toContain('узел недоступен')
  })

  it('warns when a completed operation returned warnings', () => {
    const notice = describeBulkConfigOpTask(
      task({
        message: 'Обработано 1/1, ошибок: 0; предупреждений: 1 (cert revoked late)',
        result: {
          total: 1,
          succeeded: [{ config_id: 1, ok: true, warning: 'cert revoked late' }],
          failed: [],
        },
      }),
    )

    expect(notice.type).toBe('warning')
    expect(notice.message).toContain('предупреждений: 1')
  })

  it('reports success with the task message when nothing failed', () => {
    const notice = describeBulkConfigOpTask(
      task({
        message: 'Обработано 3/3, ошибок: 0',
        result: { total: 3, succeeded: [{}, {}, {}], failed: [] },
      }),
    )

    expect(notice).toEqual({ type: 'success', message: 'Обработано 3/3, ошибок: 0' })
  })

  it('parses output when result was not decoded by the server', () => {
    const notice = describeBulkConfigOpTask(
      task({
        message: 'Обработано 1/2, ошибок: 1',
        result: undefined,
        output: JSON.stringify({
          total: 2,
          succeeded: [{ config_id: 1, ok: true }],
          failed: [{ config_id: 2, error: 'нет узла' }],
        }),
      }),
    )

    expect(notice.type).toBe('warning')
    expect(notice.message).toContain('нет узла')
  })

  it('surfaces a failed task error', () => {
    const notice = describeBulkConfigOpTask(
      task({ status: 'failed', message: 'Задача завершилась с ошибкой', error: 'сбой узла' }),
    )

    expect(notice).toEqual({ type: 'error', message: 'сбой узла' })
  })
})
