import type { BackgroundTask } from '@/types'

export interface RollingUpdateIssue {
  nodeName: string
  reason: string
}

export interface RollingUpdateSummary {
  total: number
  succeeded: number
  failed: RollingUpdateIssue[]
  skipped: RollingUpdateIssue[]
}

function issueNodeName(item: Record<string, unknown>): string {
  if (typeof item.node_name === 'string' && item.node_name.trim()) return item.node_name
  if (typeof item.node_id === 'number' || typeof item.node_id === 'string') {
    return String(item.node_id)
  }
  return 'узел'
}

function issueReason(item: Record<string, unknown>, fallback: string): string {
  if (typeof item.error === 'string' && item.error.trim()) return item.error
  if (Array.isArray(item.errors) && typeof item.errors[0] === 'string' && item.errors[0].trim()) {
    return item.errors[0]
  }
  if (typeof item.message === 'string' && item.message.trim()) return item.message
  return fallback
}

function toIssue(value: unknown, fallback: string): RollingUpdateIssue {
  const item = value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
  return { nodeName: issueNodeName(item), reason: issueReason(item, fallback) }
}

export function parseRollingUpdateSummary(
  task: BackgroundTask | null | undefined,
): RollingUpdateSummary | null {
  const raw = task?.output
  if (!raw) return null
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    return null
  }
  if (!parsed || typeof parsed !== 'object') return null
  const payload = parsed as Record<string, unknown>
  const succeeded = Array.isArray(payload.succeeded) ? payload.succeeded : null
  const failed = Array.isArray(payload.failed) ? payload.failed : null
  const skipped = Array.isArray(payload.skipped) ? payload.skipped : null
  if (!succeeded && !failed && !skipped) return null
  const failedIssues = (failed ?? []).map((item) => toIssue(item, 'ошибка'))
  const skippedIssues = (skipped ?? []).map((item) => toIssue(item, 'пропущено'))
  const total =
    typeof payload.total === 'number'
      ? payload.total
      : (succeeded?.length ?? 0) + failedIssues.length + skippedIssues.length
  return {
    total,
    succeeded: succeeded?.length ?? 0,
    failed: failedIssues,
    skipped: skippedIssues,
  }
}

export function formatRollingUpdateIssue(issue: RollingUpdateIssue): string {
  return `${issue.nodeName}: ${issue.reason}`
}
