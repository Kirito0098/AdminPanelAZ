import { apiFetch } from './http'

export interface DeliveryPolicy {
  enabled: boolean
  quiet: boolean
  clock: string
  days: string
  start: string
  end: string
  urgent: boolean
  digest: boolean
  merge: boolean
  group: boolean
  recovery: boolean
  limit: number
  escalate: boolean
  primary: number | null
  repeat: number
  everyone: number
}
export interface DeliveryReport {
  policy: DeliveryPolicy
  recipients: { id: number; name: string }[]
  revision: number
  quiet: boolean
  work: { id: number; node_id: number; name: string; reason: string; end: number; count: number }[]
  history: { at: number; title: string; node_id: number | null; reason: string }[]
  pending: { node_id: number; repeat: number; everyone: number; stage: number }[]
}
const base = '/notifications/policy'
export function previewDeliveryPolicy(event: string, ruleId?: number, source = 'host') {
  const query = new URLSearchParams({ event })
  if (ruleId != null) query.set('rule_id', String(ruleId))
  else if (source === 'backend') query.set('backend_cpu', 'true')
  else if (source !== 'host') query.set('node_id', source)
  return apiFetch<{ reason: string | null; recipients: number }>(`${base}/preview?${query}`, { cache: 'no-store' })
}
export const getDeliveryPolicy = () => apiFetch<DeliveryReport>(base)
export const saveDeliveryPolicy = (policy: DeliveryPolicy, revision: number) =>
  apiFetch<DeliveryReport>(base, { method: 'PUT', body: JSON.stringify({ policy, revision }) })
export const startDeliveryWork = (node_id: number, minutes: number, reason: string) =>
  apiFetch<DeliveryReport>(base + '/work', { method: 'POST', body: JSON.stringify({ node_id, minutes, reason }) })
export const finishDeliveryWork = (id: number) => apiFetch<DeliveryReport>(base + '/work/' + id, { method: 'DELETE' })
