import type { OpenVpnToggleState, OpenVpnTuningState } from '@/types'

export const OPENVPN_MTU_MIN = 1280
export const OPENVPN_MTU_MAX = 1420

export type OpenVpnTuningFormState = {
  duplicate: boolean
  logs: boolean
  mtuOpenvpn: string
  mtuWireguard: string
  dco: boolean
  patchAlgorithm: string
  protocols: Record<string, boolean>
}

export type OpenVpnTuningFormScope = 'toggles' | 'mtu' | 'dco' | 'protocols'

export const ALL_OPENVPN_FORM_SCOPES: OpenVpnTuningFormScope[] = ['toggles', 'mtu', 'dco', 'protocols']

export const DEFAULT_OPENVPN_TUNING_FORM: OpenVpnTuningFormState = {
  duplicate: true,
  logs: false,
  mtuOpenvpn: '1420',
  mtuWireguard: '1420',
  dco: true,
  patchAlgorithm: '2',
  protocols: {},
}

export function toggleValueFromState(state: OpenVpnToggleState): boolean {
  return state === 'on'
}

export function toggleChangeNeeded(selected: boolean, state: OpenVpnToggleState): boolean {
  if (state === 'on' || state === 'off') return selected !== (state === 'on')
  return true
}

export function mtuInputFromState(value: number | 'mixed' | null | undefined): string {
  return typeof value === 'number' ? String(value) : ''
}

export function parseMtuInput(raw: string): { empty: boolean; value: number | null; error: boolean } {
  const text = raw.trim()
  if (!text) return { empty: true, value: null, error: false }
  if (!/^\d+$/.test(text)) return { empty: false, value: null, error: true }
  const value = Number(text)
  if (value < OPENVPN_MTU_MIN || value > OPENVPN_MTU_MAX) {
    return { empty: false, value: null, error: true }
  }
  return { empty: false, value, error: false }
}

export type OpenVpnMtuChanges = {
  openvpn?: number
  wireguard?: number
}

export function computeMtuChanges(
  state: Pick<OpenVpnTuningState, 'mtu_openvpn' | 'mtu_wireguard'>,
  rawOpenvpn: string,
  rawWireguard: string,
): { changes: OpenVpnMtuChanges; dirty: boolean; invalid: boolean } {
  const changes: OpenVpnMtuChanges = {}
  let dirty = false
  let invalid = false
  const entries = [
    ['openvpn', rawOpenvpn, state.mtu_openvpn],
    ['wireguard', rawWireguard, state.mtu_wireguard],
  ] as const
  for (const [key, raw, current] of entries) {
    const parsed = parseMtuInput(raw)
    if (parsed.empty) continue
    if (parsed.error || parsed.value == null) {
      dirty = true
      invalid = true
      continue
    }
    if (typeof current === 'number' ? parsed.value !== current : true) {
      changes[key] = parsed.value
      dirty = true
    }
  }
  return { changes, dirty, invalid }
}

export function syncFieldsForAction(action: string): OpenVpnTuningFormScope[] {
  if (action === 'mtu') return ['mtu']
  if (action === 'dco') return ['dco']
  if (action === 'protocols') return ['protocols']
  if (action === 'patch') return []
  return ['toggles']
}

export function mergeOpenVpnTuningForm(
  current: OpenVpnTuningFormState,
  data: OpenVpnTuningState,
  scopes: OpenVpnTuningFormScope[],
): OpenVpnTuningFormState {
  const next = { ...current }
  if (scopes.includes('toggles')) {
    next.duplicate = toggleValueFromState(data.duplicate_cn)
    next.logs = toggleValueFromState(data.logs)
  }
  if (scopes.includes('mtu')) {
    next.mtuOpenvpn = mtuInputFromState(data.mtu_openvpn)
    next.mtuWireguard = mtuInputFromState(data.mtu_wireguard)
  }
  if (scopes.includes('dco')) next.dco = toggleValueFromState(data.dco)
  if (scopes.includes('protocols')) {
    next.protocols = Object.fromEntries(data.protocols.map((item) => [item.unit, item.enabled === true]))
  }
  return next
}
