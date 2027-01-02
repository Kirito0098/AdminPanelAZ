import type { BackgroundTask } from '@/types'
import { taskResult } from '@/lib/taskResult'

export type BulkOpNoticeType = 'success' | 'warning' | 'error'

export interface BulkOpNotice {
  type: BulkOpNoticeType
  message: string
}

interface BulkOpEntry {
  client_name?: unknown
  config_id?: unknown
  error?: unknown
  warning?: unknown
}

interface BulkOpResult {
  operation?: unknown
  node_id?: unknown
  total?: unknown
  succeeded?: unknown
  failed?: unknown
  /** Сколько записей сервер убрал из каждого списка, чтобы итог поместился. */
  truncated?: { succeeded?: number; failed?: number }
}

/** Never infer failures by subtracting successes: the task store may trim either list. */
export function bulkRetryIds(
  task: BackgroundTask,
  expected: { taskId: string; nodeId: number; action: string; targets: { id: number; client_name: string }[] },
): Set<number> | null {
  const result = taskResult<BulkOpResult>(task)
  if (task.task_id !== expected.taskId || task.task_type !== 'config_bulk_op' || task.status !== 'completed' ||
      result?.operation !== expected.action || result.node_id !== expected.nodeId ||
      result.total !== expected.targets.length || !Array.isArray(result.failed) || !Array.isArray(result.succeeded) ||
      result.truncated?.failed || (result.truncated !== undefined && (!result.truncated || typeof result.truncated !== 'object'))) {
    return null
  }
  const omitted = result.truncated?.succeeded ?? 0
  if (!Number.isSafeInteger(omitted) || omitted < 0) return null
  const remaining = new Map(expected.targets.map((target) => [target.id, target.client_name]))
  const retry = new Set<number>()
  for (const [rows, ok] of [[result.succeeded, true], [result.failed, false]] as const) {
    for (const row of rows) {
      if (!row || row.ok !== ok || !remaining.has(row.config_id) ||
          (row.client_name !== undefined && row.client_name !== remaining.get(row.config_id))) return null
      remaining.delete(row.config_id)
      if (!ok && (row.retryable === undefined || row.retryable === true)) retry.add(row.config_id)
    }
  }
  return remaining.size === omitted ? retry : null
}

function failedLabel(entry: BulkOpEntry): string {
  const name =
    typeof entry.client_name === 'string' && entry.client_name.trim()
      ? entry.client_name.trim()
      : typeof entry.config_id === 'number'
        ? `конфиг #${entry.config_id}`
        : 'клиент'
  const error =
    typeof entry.error === 'string' && entry.error.trim() ? `: ${entry.error.trim()}` : ''
  return `${name}${error}`
}

export function describeBulkConfigOpTask(
  task: BackgroundTask,
  fallbackMessage = 'Массовая операция завершена',
): BulkOpNotice {
  const summary = task.message?.trim() || fallbackMessage
  if (task.status === 'failed') {
    return { type: 'error', message: task.error?.trim() || summary }
  }
  const result = taskResult<BulkOpResult>(task)
  if (!Array.isArray(result?.failed) || !Array.isArray(result.succeeded) ||
      [...result.failed, ...result.succeeded].some((row) => !row || typeof row !== 'object')) {
    return { type: 'error', message: 'Нет полного результата операции. Проверьте состояние профилей.' }
  }
  const failed = Array.isArray(result?.failed) ? (result.failed as BulkOpEntry[]) : []
  const succeeded = Array.isArray(result?.succeeded) ? (result.succeeded as BulkOpEntry[]) : []
  const total =
    typeof result?.total === 'number' ? result.total : succeeded.length + failed.length
  const failedCount = failed.length + (result?.truncated?.failed ?? 0)
  const succeededCount = succeeded.length + (result?.truncated?.succeeded ?? 0)
  const missing = Math.max(0, total - succeededCount - failedCount)
  if (failedCount > 0 || missing > 0) {
    const shown = failed.slice(0, 3).map(failedLabel)
    if (result.truncated?.failed) shown.push(`без подробностей: ${result.truncated.failed}`)
    if (failed.some((entry) => 'retryable' in entry && entry.retryable === false)) {
      shown.push('перед повтором проверьте состояние профилей на узле')
    }
    if (missing > 0) shown.push(`без результата: ${missing}`)
    const more = failed.length > 3 ? ` и ещё ${failed.length - 3}` : ''
    const details = `. Не выполнено: ${shown.join('; ')}${more}`
    return {
      type: succeededCount > 0 ? 'warning' : 'error',
      message: `${summary}${details}`,
    }
  }
  if (succeeded.some((item) => typeof item.warning === 'string' && item.warning.trim())) {
    return { type: 'warning', message: summary }
  }
  return { type: 'success', message: summary }
}
