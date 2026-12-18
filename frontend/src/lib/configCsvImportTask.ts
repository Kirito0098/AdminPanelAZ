import type { BackgroundTask, ConfigCsvImportResponse } from '@/types'

export type CsvImportNoticeType = 'success' | 'warning' | 'error'

export interface CsvImportNotice {
  type: CsvImportNoticeType
  message: string
}

interface CsvImportSummary {
  total?: unknown
  succeeded?: unknown
  failed?: unknown
}

interface CsvImportFailure {
  line?: unknown
  client_name?: unknown
  error?: unknown
}

function parseTaskResult(task: BackgroundTask): CsvImportSummary | null {
  if (task.result && typeof task.result === 'object') {
    return task.result as CsvImportSummary
  }
  if (!task.output) return null
  try {
    const parsed: unknown = JSON.parse(task.output)
    return parsed && typeof parsed === 'object' ? (parsed as CsvImportSummary) : null
  } catch {
    return null
  }
}

function failureLabel(entry: unknown): string {
  if (!entry || typeof entry !== 'object') return 'строка с ошибкой'
  const item = entry as CsvImportFailure
  const line =
    typeof item.line === 'string' || typeof item.line === 'number'
      ? `строка ${item.line}`
      : ''
  const name =
    typeof item.client_name === 'string' && item.client_name.trim()
      ? item.client_name.trim()
      : ''
  const error = typeof item.error === 'string' && item.error.trim() ? item.error.trim() : ''
  const prefix = line && name ? `${line} (${name})` : line || name
  if (prefix && error) return `${prefix}: ${error}`
  return prefix || error || 'строка с ошибкой'
}

function noticeFromSummary(
  message: string,
  summary: CsvImportSummary | null,
): CsvImportNotice {
  const failed = Array.isArray(summary?.failed) ? summary.failed : []
  const succeeded = Array.isArray(summary?.succeeded) ? summary.succeeded : []
  const summaryMessage = message.trim() || 'Импорт CSV завершён'
  if (failed.length === 0) return { type: 'success', message: summaryMessage }
  const shown = failed.slice(0, 3).map(failureLabel)
  const more = failed.length > 3 ? ` и ещё ${failed.length - 3}` : ''
  return {
    type: succeeded.length > 0 ? 'warning' : 'error',
    message: `${summaryMessage}. Не импортировано: ${shown.join('; ')}${more}`,
  }
}

export function describeConfigCsvImportResponse(
  response: Pick<ConfigCsvImportResponse, 'message' | 'result'>,
): CsvImportNotice {
  return noticeFromSummary(response.message ?? '', response.result ?? null)
}

export function describeConfigCsvImportTask(
  task: BackgroundTask,
  fallbackMessage = 'Импорт CSV завершён',
): CsvImportNotice {
  const message = task.message?.trim() || fallbackMessage
  if (task.status === 'failed') {
    return { type: 'error', message: task.error?.trim() || message }
  }
  return noticeFromSummary(message, parseTaskResult(task))
}
