import type { SiteDiagnosticsCheck, SiteDiagnosticsReport, SiteDiagnosticsStatus, SiteDiagnosticsStep } from '@/types'

export const HISTORY_LIMIT = 12
type Outcome = Pick<SiteDiagnosticsStep, 'id' | 'title' | 'status'>
export type Snapshot = {
  data: SiteDiagnosticsReport
  source: string
  duration: number
  time: number
  known: Map<string, Outcome>
  changes: string[]
}

export function recordDiagnostics(
  history: Snapshot[],
  entry: Pick<Snapshot, 'data' | 'source' | 'duration' | 'time'>,
  // Closing IP access updates only one category in a copy of the previous report.
  refreshedCategory?: string,
): Snapshot[] {
  const known = new Map(history[0]?.known)
  const checked = new Set<string>()
  const changes: string[] = []
  for (const { id, title, status } of entry.data.steps) {
    if (id === 'summary' || (refreshedCategory && id !== refreshedCategory)) continue
    const before = known.get(id)
    if (status !== 'ok') {
      const label = !before ? 'Обнаружено' : before.status === 'ok' ? 'Новая проблема' : 'Осталась проблема'
      changes.push(`${label} · ${title} · ${status === 'fail' ? 'Ошибка' : 'Внимание'}`)
    } else if (before && before.status !== 'ok') {
      changes.push(`Исправлено · ${title}`)
    }
    checked.add(id)
    known.set(id, { id, title, status })
  }
  for (const step of known.values()) {
    if (!checked.has(step.id) && step.status !== 'ok') changes.push(`Не перепроверено · ${step.title}`)
  }
  return [{ ...entry, known, changes }, ...history].slice(0, HISTORY_LIMIT)
}

export function problemSteps(snapshot?: Snapshot) {
  return Array.from(snapshot?.known.values() ?? []).filter((step) => step.status !== 'ok').map((step) => step.id)
}

const SUMMARY_TITLES: Record<SiteDiagnosticsStatus, string> = {
  fail: 'Диагностика завершена с ошибками',
  warn: 'Диагностика завершена с предупреждениями',
  ok: 'Диагностика: критических проблем не найдено',
}

function worstStatus(checks: SiteDiagnosticsCheck[]): SiteDiagnosticsStatus {
  if (checks.some((check) => check.status === 'fail')) return 'fail'
  if (checks.some((check) => check.status === 'warn')) return 'warn'
  return 'ok'
}

function countStatus(checks: SiteDiagnosticsCheck[], status: SiteDiagnosticsStatus) {
  return checks.filter((check) => check.status === status).length
}

/**
 * Replaces the check with the same id and recounts step statuses, the «Итог» check and the summary
 * the same way the backend builds them after a full run.
 */
export function replaceDiagnosticsCheck(
  report: SiteDiagnosticsReport,
  next: SiteDiagnosticsCheck,
): SiteDiagnosticsReport {
  if (!next.id) return report
  const body = report.results
    .filter((check) => check.category !== 'summary')
    .map((check) => (check.id === next.id ? next : check))
  const bodyCounts = `ok=${countStatus(body, 'ok')}, warn=${countStatus(body, 'warn')}, fail=${countStatus(body, 'fail')}`
  const overall = worstStatus(body)
  const fix = (check: SiteDiagnosticsCheck): SiteDiagnosticsCheck => {
    if (check.id === next.id) return next
    if (check.category === 'summary') {
      return { ...check, status: overall, title: SUMMARY_TITLES[overall], detail: bodyCounts }
    }
    return check
  }
  const results = report.results.map(fix)
  const steps = report.steps.map((step) => {
    const checks = step.checks.map(fix)
    return { ...step, duration_ms: undefined, checks, status: worstStatus(checks) }
  })
  const fail = countStatus(results, 'fail')
  return {
    ...report,
    steps,
    results,
    success: fail === 0,
    summary: { ok: countStatus(results, 'ok'), warn: countStatus(results, 'warn'), fail, has_failures: fail > 0 },
  }
}
