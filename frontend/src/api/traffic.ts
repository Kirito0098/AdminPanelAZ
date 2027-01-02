import { apiFetch } from './http'
import { WORK_NODE_HEADER } from '@/lib/expectedNode'
import type { OverviewPreset } from '@/lib/trafficPeriod'
import type {
  TrafficActiveClients,
  TrafficResetResponse,
  TrafficOverview,
  TrafficChartData,
  TrafficClientSessions,
  TrafficNeverConnectedResponse,
} from '../types'

export async function getTrafficOverview(
  live = true,
  opts?: { period?: OverviewPreset; from?: string; to?: string },
) {
  const params = new URLSearchParams({ live: String(live) })
  if (opts?.from && opts?.to) {
    params.set('from', opts.from)
    params.set('to', opts.to)
  } else if (opts?.period) {
    params.set('period', opts.period)
  }
  return apiFetch<TrafficOverview>(`/traffic/overview?${params}`)
}

export async function getTrafficActiveClients() {
  return apiFetch<TrafficActiveClients>('/traffic/active-clients')
}

export async function getTrafficChart(
  client: string,
  opts: { range?: string; from?: string; to?: string; protocol?: string } = {},
) {
  const params = new URLSearchParams({ client, protocol: opts.protocol ?? 'all' })
  if (opts.from && opts.to) {
    params.set('from', opts.from)
    params.set('to', opts.to)
  } else {
    params.set('range', opts.range ?? '7d')
  }
  return apiFetch<TrafficChartData>(`/traffic/chart?${params}`)
}

export async function getTrafficClientSessions(client: string, protocol = 'all') {
  const params = new URLSearchParams({ client, protocol })
  return apiFetch<TrafficClientSessions>(`/traffic/client-sessions?${params}`)
}

export async function resetTraffic(scope: 'all' | 'openvpn' | 'wireguard' | 'amneziawg2', workNodeId: number) {
  return apiFetch<TrafficResetResponse>('/traffic/reset', {
    method: 'POST',
    headers: { [WORK_NODE_HEADER]: String(workNodeId) },
    body: JSON.stringify({ scope }),
  })
}

export async function getDeletedClientTraffic() {
  return apiFetch<{
    node_id?: number
    rows: Array<{
      common_name: string
      protocol_type: string
      total_received: number
      total_sent: number
      total_bytes: number
      last_seen_at?: string | null
    }>
    summary: { users_count: number; rows_count: number; total_bytes: number }
  }>('/traffic/deleted-clients')
}

export async function getNeverConnectedClientTraffic() {
  return apiFetch<TrafficNeverConnectedResponse>('/traffic/never-connected-clients')
}

export async function deleteDeletedClientTraffic(clientName: string, workNodeId: number) {
  return apiFetch('/traffic/delete-deleted-client', {
    method: 'POST',
    headers: { [WORK_NODE_HEADER]: String(workNodeId) },
    body: JSON.stringify({ client_name: clientName }),
  })
}
