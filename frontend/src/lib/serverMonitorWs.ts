import { apiBase } from '@/lib/panelBase'

export const SERVER_MONITOR_WS_PATH = '/server-monitor/ws'

export type ServerMonitorWsParams = {
  ticket: string
  iface?: string
}

export type ServerMonitorWsBase = {
  apiBase: string
  pageUrl?: string
}

function defaultPageUrl(): string {
  return typeof window !== 'undefined' ? window.location.href : 'http://localhost/'
}

/** WS-адрес под тем же API-префиксом, что и HTTP; `/api` нельзя вырезать replace — ACCESS_PATH бывает `/api2`. */
export function buildServerMonitorWsUrl(
  params: ServerMonitorWsParams,
  base: ServerMonitorWsBase = { apiBase },
): string {
  const url = new URL(`${base.apiBase}${SERVER_MONITOR_WS_PATH}`, base.pageUrl ?? defaultPageUrl())
  const search = new URLSearchParams()
  search.set('ticket', params.ticket)
  if (params.iface) search.set('iface', params.iface)
  url.search = search.toString()
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return url.toString()
}
