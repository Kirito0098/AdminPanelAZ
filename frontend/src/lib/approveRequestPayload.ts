import type { ApproveRequest } from '@/types'

export interface ApproveRequestInput {
  mode: 'provision' | 'from_existing'
  username: string
  client_base_name?: string
  node_ids?: number[]
  protocols?: string[]
  config_count?: number
  config_ids?: number[]
  config_quota?: number | null
  access_until?: string | null
  panel_login_enabled: boolean
  password?: string | null
  traffic_limit_bytes?: number | null
}

export function buildApproveRequestPayload(data: ApproveRequestInput): ApproveRequest {
  const common = {
    username: data.username,
    access_until: data.access_until ?? null,
    config_quota: data.config_quota ?? null,
    panel_login_enabled: data.panel_login_enabled,
    password: data.panel_login_enabled ? data.password ?? null : null,
  }
  if (data.mode === 'from_existing') {
    return { config_ids: data.config_ids ?? [], ...common }
  }
  return {
    ...(data.traffic_limit_bytes != null ? { traffic_limit_bytes: data.traffic_limit_bytes } : {}),
    node_ids: data.node_ids ?? [],
    protocols: data.protocols ?? [],
    config_count: data.config_count ?? 1,
    ...(data.client_base_name !== undefined ? { client_base_name: data.client_base_name } : {}),
    ...common,
  }
}
