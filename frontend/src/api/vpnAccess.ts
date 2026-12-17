import { apiFetch } from './http'
import type { ClientsTrafficPeriod } from '../lib/clientsTrafficPeriod'
import type { ClientPoliciesResponseEntry } from '../types'

export async function getClientPolicies(
  clients: string | string[],
  trafficPeriod?: ClientsTrafficPeriod,
) {
  const names = (Array.isArray(clients) ? clients : clients.split(','))
    .map((name) => name.trim())
    .filter(Boolean)
  const body: { clients: string[]; traffic_period?: ClientsTrafficPeriod } = { clients: names }
  if (trafficPeriod) body.traffic_period = trafficPeriod
  return apiFetch<Record<string, ClientPoliciesResponseEntry>>('/client-access/policies', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export async function openvpnTempBlock(clientName: string, days: number) {
  return apiFetch('/client-access/openvpn/temp-block', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName, days }),
  })
}

export async function openvpnUnblock(clientName: string) {
  return apiFetch('/client-access/openvpn/unblock', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName }),
  })
}

export async function openvpnPermanentBlock(clientName: string) {
  return apiFetch('/client-access/openvpn/permanent-block', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName }),
  })
}

export async function wgSetExpiry(
  clientName: string,
  days: number,
  extend = false,
  confirmOverride = false,
) {
  return apiFetch('/client-access/wireguard/set-expiry', {
    method: 'POST',
    body: JSON.stringify({
      client_name: clientName,
      days,
      extend,
      confirm_override: confirmOverride,
    }),
  })
}

export async function wgTempBlock(clientName: string, days: number) {
  return apiFetch('/client-access/wireguard/temp-block', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName, days }),
  })
}

export async function wgUnblock(clientName: string) {
  return apiFetch('/client-access/wireguard/unblock', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName }),
  })
}

export async function wgPermanentBlock(clientName: string) {
  return apiFetch('/client-access/wireguard/permanent-block', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName }),
  })
}

export async function awg2TempBlock(clientName: string, days: number) {
  return apiFetch('/client-access/amneziawg2/temp-block', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName, days }),
  })
}

export async function awg2Unblock(clientName: string) {
  return apiFetch('/client-access/amneziawg2/unblock', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName }),
  })
}

export async function awg2PermanentBlock(clientName: string) {
  return apiFetch('/client-access/amneziawg2/permanent-block', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName }),
  })
}

export async function openvpnSetTrafficLimit(
  clientName: string,
  limitValue: number,
  limitUnit = 'MB',
  limitPeriodDays?: number | null,
) {
  return apiFetch('/client-access/openvpn/set-traffic-limit', {
    method: 'POST',
    body: JSON.stringify({
      client_name: clientName,
      limit_value: limitValue,
      limit_unit: limitUnit,
      limit_period_days: limitPeriodDays ?? null,
    }),
  })
}

export async function openvpnClearTrafficLimit(clientName: string) {
  return apiFetch('/client-access/openvpn/clear-traffic-limit', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName }),
  })
}

export async function wgSetTrafficLimit(
  clientName: string,
  limitValue: number,
  limitUnit = 'MB',
  limitPeriodDays?: number | null,
) {
  return apiFetch('/client-access/wireguard/set-traffic-limit', {
    method: 'POST',
    body: JSON.stringify({
      client_name: clientName,
      limit_value: limitValue,
      limit_unit: limitUnit,
      limit_period_days: limitPeriodDays ?? null,
    }),
  })
}

export async function wgClearTrafficLimit(clientName: string) {
  return apiFetch('/client-access/wireguard/clear-traffic-limit', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName }),
  })
}

export async function awg2SetTrafficLimit(
  clientName: string,
  limitValue: number,
  limitUnit = 'MB',
  limitPeriodDays?: number | null,
) {
  return apiFetch('/client-access/amneziawg2/set-traffic-limit', {
    method: 'POST',
    body: JSON.stringify({
      client_name: clientName,
      limit_value: limitValue,
      limit_unit: limitUnit,
      limit_period_days: limitPeriodDays ?? null,
    }),
  })
}

export async function awg2ClearTrafficLimit(clientName: string) {
  return apiFetch('/client-access/amneziawg2/clear-traffic-limit', {
    method: 'POST',
    body: JSON.stringify({ client_name: clientName }),
  })
}

export async function openvpnDisconnect(clientName: string, nodeId?: number | null) {
  return apiFetch('/client-access/openvpn/disconnect', {
    method: 'POST',
    body: JSON.stringify({
      client_name: clientName,
      ...(nodeId != null ? { node_id: nodeId } : {}),
    }),
  })
}

/** Disconnect ONE device (session) of an OpenVPN client; no cooldown, no policy change. */
export async function openvpnDisconnectSession(
  profile: string,
  clientId: string | number,
  nodeId?: number | null,
  options?: { clientName?: string; blockMinutes?: number },
) {
  return apiFetch('/client-access/openvpn/disconnect-session', {
    method: 'POST',
    body: JSON.stringify({
      profile,
      client_id: Number(clientId),
      node_id: nodeId ?? null,
      client_name: options?.clientName ?? null,
      block_minutes: options?.blockMinutes ?? null,
    }),
  })
}
