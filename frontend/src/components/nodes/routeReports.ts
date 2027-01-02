import { apiBase } from '@/lib/panelBase'
import { createStorage } from '@/lib/safeStorage'
import type { Node, User } from '@/types'

export interface RouteReport {
  at: string
  nodeId: number
  createdAt: string
  node: string
  path: string
  checks: { name: string; detail: string; snapshot: string; result: 'ok' | 'error' | 'unknown' }[]
}

export const reportLimit = 12
const storage = createStorage(`route-reports:v1:${apiBase}`)

function key(user: User, node: Pick<RouteReport, 'nodeId' | 'createdAt'>) {
  return JSON.stringify([user.id, user.username, node.nodeId, node.createdAt])
}

function readReports(id: string): RouteReport[] {
  try {
    const data = JSON.parse(storage.read(id) || '[]')
    if (!Array.isArray(data)) return []
    return data.slice(0, reportLimit).filter((r) =>
      typeof r?.node === 'string' && typeof r.path === 'string' && typeof r.at === 'string' &&
      Array.isArray(r.checks) && r.checks.length > 0 && r.checks.every((line: RouteReport['checks'][number]) =>
        typeof line?.name === 'string' && typeof line.detail === 'string' && typeof line.snapshot === 'string' &&
        ['ok', 'error', 'unknown'].includes(line.result),
      ),
    )
  } catch {
    return []
  }
}

export function loadReports(user: User, node: Node) {
  const scope = { nodeId: node.id, createdAt: node.created_at }
  return readReports(key(user, scope)).filter((r) => r.nodeId === node.id && r.createdAt === node.created_at)
}

export function saveReport(user: User, report: RouteReport) {
  const id = key(user, report)
  const checks = report.checks.map(({ name, result, snapshot }) => ({ name, result, snapshot, detail: snapshot }))
  const reports = [{ ...report, checks }, ...readReports(id)].slice(0, reportLimit)
  const value = JSON.stringify(reports)
  storage.write(id, value)
  return { reports, saved: storage.read(id) === value }
}

const reasons = new Map([
  ['node_auth', 'Агент отклонил авторизацию'],
  ['node_tls_mismatch', 'Настройки TLS панели и агента различаются'],
  ['node_unreachable', 'Агент недоступен'],
  ['node_timeout', 'Тайм-аут подключения к агенту'],
  ['node_ssh_auth', 'Ошибка авторизации SSH'],
  ['node_ssh_unreachable', 'SSH недоступен'],
  ['node_ssh_tunnel', 'Ошибка туннеля SSH'],
  ['node_busy', 'Агент занят'],
  ['node_error', 'Ошибка агента'],
])

// Agent messages, HTTP payloads and HA summaries can contain arbitrary command output.
export function linkReason(payload: unknown, fallback: string) {
  if (!payload || typeof payload !== 'object') return fallback
  const code = 'error_code' in payload ? payload.error_code : 'code' in payload ? payload.code : null
  return typeof code === 'string' ? reasons.get(code) ?? fallback : fallback
}
