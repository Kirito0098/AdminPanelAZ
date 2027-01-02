import { apiFetch } from './http'
import type { OpenVpnTuningState } from '@/types'

export async function getOpenVpnTuning(): Promise<OpenVpnTuningState> {
  return apiFetch<OpenVpnTuningState>('/openvpn-tuning')
}

export async function applyOpenVpnTuning(duplicate: boolean, logs: boolean): Promise<OpenVpnTuningState> {
  return apiFetch<OpenVpnTuningState>('/openvpn-tuning', {
    method: 'PUT',
    body: JSON.stringify({ duplicate, logs }),
  })
}

export async function applyOpenVpnMtu(values: {
  openvpn?: number | null
  wireguard?: number | null
}): Promise<OpenVpnTuningState> {
  return apiFetch<OpenVpnTuningState>('/openvpn-tuning/mtu', {
    method: 'PUT',
    body: JSON.stringify({ openvpn: values.openvpn ?? null, wireguard: values.wireguard ?? null }),
  })
}

export async function applyOpenVpnDco(enabled: boolean): Promise<OpenVpnTuningState> {
  return apiFetch<OpenVpnTuningState>('/openvpn-tuning/dco', {
    method: 'PUT',
    body: JSON.stringify({ enabled }),
  })
}

export async function applyOpenVpnProtocols(units: Record<string, boolean>): Promise<OpenVpnTuningState> {
  return apiFetch<OpenVpnTuningState>('/openvpn-tuning/protocols', {
    method: 'PUT',
    body: JSON.stringify({ units }),
  })
}

export async function applyOpenVpnPatch(algorithm: number): Promise<OpenVpnTuningState> {
  return apiFetch<OpenVpnTuningState>('/openvpn-tuning/patch', {
    method: 'POST',
    body: JSON.stringify({ algorithm }),
  })
}

export type OpenVpnValues = Partial<Pick<OpenVpnTuningState, 'mtu_openvpn' | 'mtu_wireguard' | 'dco'>>
export interface OpenVpnComparison {
  node_id: number
  name: string
  current: OpenVpnValues
  auto: boolean
  captured_at: string | null
  snapshot: OpenVpnValues | null
  baseline: OpenVpnValues | null
  baseline_at: string | null
  baseline_source: 'install' | 'observed' | null
  desired: OpenVpnValues | null
  replicas: { id: number; name: string; values: OpenVpnValues | null }[]
}
export function getOpenVpnComparison() {
  return apiFetch<OpenVpnComparison>('/openvpn-tuning/comparison')
}
export function applyOpenVpnSnapshot(
  data: OpenVpnComparison,
  source: 'snapshot' | 'desired' | 'align' | 'capture' | 'baseline',
  target: OpenVpnValues,
) {
  return apiFetch<{ tasks: string[] }>('/openvpn-tuning/snapshot', {
    method: 'PUT',
    body: JSON.stringify({
      node_id: data.node_id, current: data.current, replicas: data.replicas.map(r => r.id), source, target,
      auto: data.auto, captured_at: data.captured_at,
      replica_values: Object.fromEntries(data.replicas.map(r => [r.id, r.values])),
    }),
  })
}
