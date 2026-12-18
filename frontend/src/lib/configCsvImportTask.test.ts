import { describe, expect, it } from 'vitest'
import {
  describeConfigCsvImportResponse,
  describeConfigCsvImportTask,
} from '@/lib/configCsvImportTask'
import type { BackgroundTask } from '@/types'

function task(partial: Partial<BackgroundTask>): BackgroundTask {
  return {
    task_id: 't1',
    task_type: 'config_csv_import',
    status: 'completed',
    message: 'Импорт CSV: 1/1, ошибок: 0',
    progress_percent: 100,
    progress_stage: 'Импорт CSV завершён',
    ...partial,
  }
}

describe('config CSV import notices', () => {
  it('warns with failed rows for a partial synchronous import', () => {
    const notice = describeConfigCsvImportResponse({
      message: 'Импорт CSV: 2/3, ошибок: 1',
      result: {
        total: 3,
        succeeded: [{ ok: true }, { ok: true }],
        failed: [{ line: '3', client_name: 'ivan', error: 'уже существует' }],
      },
    })

    expect(notice.type).toBe('warning')
    expect(notice.message).toContain('Импорт CSV: 2/3, ошибок: 1')
    expect(notice.message).toContain('строка 3')
    expect(notice.message).toContain('ivan')
    expect(notice.message).toContain('уже существует')
  })

  it('reports an error when every row failed', () => {
    const notice = describeConfigCsvImportResponse({
      message: 'Импорт CSV: 0/2, ошибок: 2',
      result: {
        total: 2,
        succeeded: [],
        failed: [{ line: '2', error: 'неизвестный vpn_type' }],
      },
    })

    expect(notice.type).toBe('error')
  })

  it('reports success only when nothing failed', () => {
    const notice = describeConfigCsvImportResponse({
      message: 'Импорт CSV: 2/2, ошибок: 0',
      result: { total: 2, succeeded: [{}, {}], failed: [] },
    })

    expect(notice).toEqual({ type: 'success', message: 'Импорт CSV: 2/2, ошибок: 0' })
  })

  it('parses failed rows from a background task output', () => {
    const notice = describeConfigCsvImportTask(
      task({
        message: 'Импорт CSV: 1/2, ошибок: 1',
        result: undefined,
        output: JSON.stringify({
          total: 2,
          succeeded: [{ ok: true }],
          failed: [{ line: '2', client_name: 'petr', error: 'владелец не найден' }],
        }),
      }),
    )

    expect(notice.type).toBe('warning')
    expect(notice.message).toContain('petr')
    expect(notice.message).toContain('владелец не найден')
  })

  it('surfaces the task error when the import task failed', () => {
    const notice = describeConfigCsvImportTask(
      task({ status: 'failed', message: 'Ошибка задачи', error: 'узел недоступен' }),
    )

    expect(notice).toEqual({ type: 'error', message: 'узел недоступен' })
  })
})
