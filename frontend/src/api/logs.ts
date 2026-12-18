import {
  apiFetch,
  apiFetchResponse,
} from './http'
import type {
  OpenVpnSocketStatus,
  ActionLogEntry,
  OpenVpnEventProfile,
} from '../types'

export async function getOpenVpnSockets() {
  return apiFetch<{ sockets: OpenVpnSocketStatus[]; timestamp: string }>(
    '/logs/openvpn-sockets',
  )
}

export const ACTION_LOG_LIMIT = 100

export async function getActionLogs(limit = ACTION_LOG_LIMIT) {
  return apiFetch<ActionLogEntry[]>(`/logs/actions?limit=${limit}`)
}

export function downloadActionLogsExport() {
  return apiFetchResponse('/logs/action-logs/export')
}

export async function getOpenVpnEvents() {
  return apiFetch<{ profiles: OpenVpnEventProfile[]; timestamp: string }>('/logs/openvpn-events')
}
