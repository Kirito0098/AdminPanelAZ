import type { BackgroundTask } from '@/types'
import { taskResult } from '@/lib/taskResult'

export interface ProvisionTaskOutcome {
  ok: boolean
  message: string
}

/** Итог фоновой задачи провижининга по статусу и output (items/errors), без доверия телу текста. */
export function provisionTaskOutcome(
  task: BackgroundTask | null | undefined,
  successMessage: string,
): ProvisionTaskOutcome {
  const result = taskResult<{ success: unknown; items: unknown }>(task)
  const errors = Array.isArray(result?.items)
    ? result.items.filter((item) => (item as { status?: unknown } | null)?.status === 'error').length
    : 0
  const failed =
    task?.status === 'failed' || Boolean(task?.error) || result?.success === false || errors > 0
  if (!failed) return { ok: true, message: successMessage }
  const detail = task?.message?.trim() || task?.error?.trim()
  return {
    ok: false,
    message: detail || (errors > 0 ? `Ошибок: ${errors}` : 'План применён с ошибками'),
  }
}
