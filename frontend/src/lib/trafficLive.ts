import type { TrafficActiveClients, TrafficClientRow } from '@/types'

type LiveStatusSource = Pick<TrafficActiveClients, 'active_clients' | 'active_clients_by_protocol'>

/**
 * Онлайн-статус строк по live-ответу: клиент онлайн, только если его имя активно именно в протоколе
 * строки (одно имя бывает и в OpenVPN, и в WireGuard). Без active_clients_by_protocol
 * (старый бэкенд) — прежнее поведение по одному имени.
 */
export function applyLiveActiveStatus(
  rows: TrafficClientRow[],
  live: LiveStatusSource,
): TrafficClientRow[] {
  const byProtocol = live.active_clients_by_protocol
  if (byProtocol) {
    const sets = new Map<string, Set<string>>()
    for (const [protocol, names] of Object.entries(byProtocol)) {
      sets.set(protocol, new Set((names ?? []).map((name) => name.toLowerCase())))
    }
    return rows.map((row) => ({
      ...row,
      is_active: sets.get(row.protocol_type)?.has(row.common_name.toLowerCase()) ?? false,
    }))
  }
  const names = new Set((live.active_clients ?? []).map((name) => name.toLowerCase()))
  return rows.map((row) => ({ ...row, is_active: names.has(row.common_name.toLowerCase()) }))
}

export function countActiveRows(rows: TrafficClientRow[]): number {
  return rows.reduce((sum, row) => sum + (row.is_active ? 1 : 0), 0)
}

export function countDistinctClients(rows: TrafficClientRow[]): number {
  return new Set(rows.map((row) => row.common_name.toLowerCase())).size
}

export function resetWarnings(response: unknown): string[] {
  if (!response || typeof response !== 'object') return []
  const detail = (response as { detail?: unknown }).detail
  if (!detail || typeof detail !== 'object') return []
  const warnings = (detail as { warnings?: unknown }).warnings
  if (!Array.isArray(warnings)) return []
  return warnings.filter((w): w is string => typeof w === 'string' && w.trim() !== '')
}

export function chartIsForClient(chartClient: string | null | undefined, selectedClient: string): boolean {
  return (chartClient ?? '').toLowerCase() === selectedClient.toLowerCase()
}
