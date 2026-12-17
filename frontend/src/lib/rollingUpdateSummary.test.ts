import { describe, expect, it } from 'vitest'
import { formatRollingUpdateIssue, parseRollingUpdateSummary } from './rollingUpdateSummary'
import type { BackgroundTask } from '@/types'

function taskWithOutput(output: unknown): BackgroundTask {
  return {
    task_id: 'roll-1',
    task_type: 'node_update_roll',
    status: 'completed',
    message: 'Обновление узлов: 1/3, пропущено: 1, ошибок: 1',
    output: JSON.stringify(output),
  } as BackgroundTask
}

describe('rollingUpdateSummary', () => {
  it('разбирает failed и skipped с именами и причинами', () => {
    const summary = parseRollingUpdateSummary(
      taskWithOutput({
        node_ids: [1, 2, 3],
        total: 3,
        succeeded: [{ node_id: 1, node_name: 'n1', ok: true }],
        failed: [{ node_id: 2, node_name: 'n2', ok: false, error: 'узел недоступен' }],
        skipped: [
          {
            node_id: 3,
            node_name: 'panel-host',
            ok: false,
            skipped: true,
            message: 'Локальный узел обновляется вместе с панелью',
          },
        ],
      }),
    )

    expect(summary).toEqual({
      total: 3,
      succeeded: 1,
      failed: [{ nodeName: 'n2', reason: 'узел недоступен' }],
      skipped: [
        {
          nodeName: 'panel-host',
          reason: 'Локальный узел обновляется вместе с панелью',
        },
      ],
    })
    expect(formatRollingUpdateIssue(summary!.failed[0])).toBe('n2: узел недоступен')
  })

  it('возвращает null, если output отсутствует или повреждён', () => {
    expect(parseRollingUpdateSummary(null)).toBeNull()
    expect(parseRollingUpdateSummary({ ...taskWithOutput({}), output: 'not-json' })).toBeNull()
  })
})
