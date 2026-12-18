import type { BackgroundTask } from '@/types'

export interface ProvisionTaskOutcome {
  ok: boolean
  message: string
}

/** Итог фоновой задачи провижининга по статусу и output (items/errors), без доверия телу текста. */
export function provisionTaskOutcome(
  task: BackgroundTask | null | undefined,
  successMessage: string,
): ProvisionTaskOutcome {
  let errors = 0
  let outputSuccess: boolean | undefined
  if (task?.output) {
    try {
      const parsed = JSON.parse(task.output) as { success?: unknown; items?: unknown }
      if (typeof parsed.success === 'boolean') outputSuccess = parsed.success
      if (Array.isArray(parsed.items)) {
        errors = parsed.items.filter(
          (item) =>
            item != null &&
            typeof item === 'object' &&
            (item as { status?: unknown }).status === 'error',
        ).length
      }
    } catch {
      // output старой задачи мог быть просто текстом
    }
  }
  const failed =
    task?.status === 'failed' || Boolean(task?.error) || outputSuccess === false || errors > 0
  if (!failed) return { ok: true, message: successMessage }
  const detail = task?.message?.trim() || task?.error?.trim()
  return {
    ok: false,
    message: detail || (errors > 0 ? `Ошибок: ${errors}` : 'План применён с ошибками'),
  }
}
