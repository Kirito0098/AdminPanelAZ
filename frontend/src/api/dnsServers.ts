import { apiFetch } from './http'
import type { CustomDns, DnsServersState } from '@/types'

export async function getDnsServers(): Promise<DnsServersState> {
  return apiFetch<DnsServersState>('/dns-servers')
}

export async function applyDnsServers(
  antizapret: number | 'custom',
  vpn: number | 'custom',
  custom?: CustomDns,
): Promise<DnsServersState> {
  return apiFetch<DnsServersState>('/dns-servers', {
    method: 'PUT',
    body: JSON.stringify({ antizapret, vpn, custom }),
  })
}
