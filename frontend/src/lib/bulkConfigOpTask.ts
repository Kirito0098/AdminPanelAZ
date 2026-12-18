import type { BackgroundTask } from '@/types'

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
  total?: unknown
  succeeded?: unknown
  failed?: unknown
}

function parseResult(task: BackgroundTask): BulkOpResult | null {
  if (task.result && typeof task.result === 'object') {
    return task.result as BulkOpResult
  }
  if (!task.output) return null
  try {
    const parsed: unknown = JSON.parse(task.output)
    return parsed && typeof parsed === 'object' ? (parsed as BulkOpResult) : null
  } catch {
    return null
  }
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
  const result = parseResult(task)
  const failed = Array.isArray(result?.failed) ? (result.failed as BulkOpEntry[]) : []
  const succeeded = Array.isArray(result?.succeeded) ? (result.succeeded as BulkOpEntry[]) : []
  const total =
    typeof result?.total === 'number' ? result.total : succeeded.length + failed.length
  const missing = Math.max(0, total - succeeded.length - failed.length)
  if (failed.length > 0 || missing > 0) {
    const shown = failed.slice(0, 3).map(failedLabel)
    if (missing > 0) shown.push(`без результата: ${missing}`)
    const more = failed.length > 3 ? ` и ещё ${failed.length - 3}` : ''
    const details = `. Не выполнено: ${shown.join('; ')}${more}`
    return {
      type: succeeded.length > 0 ? 'warning' : 'error',
      message: `${summary}${details}`,
    }
  }
  if (succeeded.some((item) => typeof item.warning === 'string' && item.warning.trim())) {
    return { type: 'warning', message: summary }
  }
  return { type: 'success', message: summary }
}
