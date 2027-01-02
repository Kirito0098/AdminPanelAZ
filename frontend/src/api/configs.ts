import { apiFetch, apiFetchResponse } from './http'
import type {
  VpnConfig,
  SelfServiceQuota,
  EffectiveVisibleVpnProfilesResponse,
  VpnType,
  ConfigTag,
  ConfigCsvImportResponse,
} from '../types'

export async function getConfigs(includeFiles = false, tagIds?: number[]) {
  const params = new URLSearchParams()
  if (includeFiles) params.set('include_files', 'true')
  if (tagIds?.length) tagIds.forEach((id) => params.append('tag_ids', String(id)))
  const query = params.toString() ? `?${params.toString()}` : ''
  return apiFetch<VpnConfig[]>(`/configs${query}`)
}

/** Admin: primary configs on all nodes (create-user «привязать существующие»). */
type AssignableConfig = {
  id: number
  client_name: string
  vpn_type: string
  node_id: number
  node_name: string
  owner_id: number | null
  owner_username?: string | null
  owner_is_admin: boolean
  description?: string | null
}

export async function getAssignableConfigs() {
  return apiFetch<AssignableConfig[]>('/configs/assignable')
}

export async function downloadProfileFile(configId: number, path: string) {
  return apiFetchResponse(`/configs/${configId}/profile-file?path=${encodeURIComponent(path)}`)
}

export async function getConfigQuota() {
  return apiFetch<SelfServiceQuota>('/configs/quota')
}

export async function getEffectiveVisibleVpnProfiles() {
  return apiFetch<EffectiveVisibleVpnProfilesResponse>('/configs/visible-vpn-profiles')
}

export async function getConfigProfileFiles() {
  return apiFetch<Record<string, VpnConfig['profile_files']>>('/configs/profile-files')
}

export async function createConfig(data: {
  device?: string | null
  os?: string | null
  client_name: string
  vpn_type: VpnType
  cert_expire_days?: number
  ttl?: string
  description?: string
  owner_id?: number
}) {
  return apiFetch<VpnConfig>('/configs', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function deleteConfig(id: number) {
  return apiFetch(`/configs/${id}`, { method: 'DELETE' })
}

export async function updateConfig(
  id: number,
  data: { device?: string | null; os?: string | null; description?: string; cert_expire_days?: number; owner_id?: number },
) {
  return apiFetch<VpnConfig>(`/configs/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

/** Клиенты активного узла, которых нет в панели. */
export async function getUnmanagedClients() {
  return apiFetch<{ client_name: string; vpn_type: VpnType }[]>('/configs/unmanaged')
}

/** Без подтверждения сервер отвечает 409 `sync_removes_clients`, если из панели пропадут клиенты. */
export async function syncConfigs(confirmRemoved = 0) {
  return apiFetch<{ message: string }>(`/configs/sync?confirm_removed=${confirmRemoved}`, { method: 'POST' })
}

export async function getConfigTags() {
  return apiFetch<ConfigTag[]>('/config-tags')
}

export async function createConfigTag(data: { name: string; color?: string }) {
  return apiFetch<ConfigTag>('/config-tags', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function deleteConfigTag(id: number) {
  return apiFetch(`/config-tags/${id}`, { method: 'DELETE' })
}

export async function setConfigTags(configId: number, tagIds: number[]) {
  return apiFetch<ConfigTag[]>(`/config-tags/configs/${configId}/tags`, {
    method: 'PUT',
    body: JSON.stringify({ tag_ids: tagIds }),
  })
}

export async function bulkConfigOp(data: {
  operation: 'block_temp' | 'block_perm' | 'unblock' | 'delete' | 'renew_cert' | 'change_owner'
  expected?: {
    node_id: number
    targets: Pick<VpnConfig, 'id' | 'client_name' | 'vpn_type' | 'owner_id' | 'created_at' | 'updated_at'>[]
  }
  config_ids?: number[]
  tag_ids?: number[]
  block_days?: number
  renew_cert_days?: number
  owner_id?: number
}) {
  return apiFetch<{ task_id: string; queued: boolean; status_url: string }>('/configs/bulk', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export function downloadConfigsExport() {
  return apiFetchResponse('/configs/export')
}

export async function importConfigsCsv(file: File) {
  const form = new FormData()
  form.append('file', file)
  return apiFetch<ConfigCsvImportResponse>('/configs/import', {
    method: 'POST',
    body: form,
  })
}
