import { describe, expect, it } from 'vitest'
import { provisionTaskOutcome } from './provisionTaskOutcome'
import type { BackgroundTask } from '@/types'

function task(overrides: Partial<BackgroundTask> = {}): BackgroundTask {
  return {
    task_id: 't1',
    task_type: 'user_provision',
    status: 'completed',
    message: '',
    progress_percent: 100,
    progress_stage: '',
    ...overrides,
  } as BackgroundTask
}

describe('provisionTaskOutcome', () => {
  it('успешная задача возвращает дружелюбное сообщение', () => {
    expect(
      provisionTaskOutcome(
        task({ output: JSON.stringify({ success: true, items: [{ status: 'done' }] }) }),
        'План применён',
      ),
    ).toEqual({ ok: true, message: 'План применён' })
  })

  it('ошибки в items или success=false делают итог неуспешным и показывают message', () => {
    const failed = provisionTaskOutcome(
      task({
        output: JSON.stringify({
          success: true,
          items: [{ status: 'error', error: 'узел недоступен' }],
        }),
        message: 'Готово: создано 0, удалено 0, ошибок 1',
      }),
      'План применён',
    )
    expect(failed).toEqual({
      ok: false,
      message: 'Готово: создано 0, удалено 0, ошибок 1',
    })

    const flagged = provisionTaskOutcome(
      task({ output: JSON.stringify({ success: false, items: [] }), message: 'Ошибка' }),
      'План применён',
    )
    expect(flagged.ok).toBe(false)
  })

  it('статус failed показывает ошибку задачи', () => {
    const failed = provisionTaskOutcome(
      task({ status: 'failed', message: 'Ошибок: 2', error: 'boom' }),
      'План применён',
    )
    expect(failed).toEqual({ ok: false, message: 'Ошибок: 2' })
  })
})
