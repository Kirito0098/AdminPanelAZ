import {
  ApiError,
  apiFetch,
} from './http'
import type {
  RoutingOverview,
  RoutingProviderContent,
  RouteResultFileEntry,
  BackgroundTaskAcceptedResponse,
  CidrDbStatus,
  CidrDbSchedule,
  CidrSnapshotInfo,
  CidrDbScheduleUpdate,
  CidrPipelineTask,
  AntifilterStatus,
  CidrDeployPreview,
  BackgroundTask,
  ReplicaApplyTaskRef,
  RouteBudgetInfo,
  ManualCidrEntries,
} from '../types'

export interface CidrPipelineActionResponse {
  success: boolean
  queued?: boolean
  task_id: string
  message: string
  /** Задача этого типа уже выполнялась: панель присоединилась к ней, новой работы не запущено. */
  already_running?: boolean
}

export async function getRoutingOverview() {
  return apiFetch<RoutingOverview>('/routing/overview')
}

export interface RouteForecast {
  node_id: number
  limit: number
  incomplete: string[]
  current_count: number | null
  prepared_count: number | null
  added: string[] | null
  removed: string[] | null
  unchanged: string[] | null
}

export function getRouteForecast(nodeId: number) {
  return apiFetch<RouteForecast>(`/routing/forecast?node_id=${nodeId}`, { cache: 'no-store' })
}

export async function toggleRoutingProvider(filename: string, enabled: boolean) {
  return apiFetch<{ filename: string; enabled: boolean; cidr_count?: number; warnings?: string[] }>(
    `/routing/providers/${encodeURIComponent(filename)}/enabled`,
    {
      method: 'POST',
      body: JSON.stringify({ enabled }),
    },
  )
}

export async function getRoutingProviderContent(filename: string) {
  return apiFetch<RoutingProviderContent>(
    `/routing/providers/${encodeURIComponent(filename)}`,
  )
}

export async function saveRoutingProviderContent(filename: string, content: string) {
  return apiFetch<{ filename: string; cidr_count: number; warnings?: string[] }>(
    `/routing/providers/${encodeURIComponent(filename)}`,
    { method: 'PUT', body: JSON.stringify({ content }) },
  )
}

export async function getRoutingResults() {
  return apiFetch<{ files: RouteResultFileEntry[] }>('/routing/results')
}

export async function getRoutingResultContent(key: string) {
  return apiFetch<{ key: string; filename: string; content: string; line_count: number }>(
    `/routing/results/${encodeURIComponent(key)}`,
  )
}

export async function syncRoutingProviders() {
  return apiFetch<BackgroundTaskAcceptedResponse>('/routing/sync', { method: 'POST' })
}

export interface RoutingApplyAcceptedResponse extends BackgroundTaskAcceptedResponse {
  replica_tasks?: ReplicaApplyTaskRef[]
}

export async function applyRouting() {
  return apiFetch<RoutingApplyAcceptedResponse>('/routing/apply', { method: 'POST' })
}

export async function clearCidrDb(selectedFiles?: string[] | null) {
  return apiFetch<{ success: boolean; message: string }>('/routing/cidr-db/clear', {
    method: 'POST',
    body: JSON.stringify({ selected_files: selectedFiles ?? null }),
  })
}

export async function getCidrDbStatus() {
  return apiFetch<CidrDbStatus>('/routing/cidr-db/status')
}

export async function getCidrDbSchedule() {
  return apiFetch<CidrDbSchedule>('/routing/cidr-db/schedule')
}

export async function updateCidrDbSchedule(payload: CidrDbScheduleUpdate) {
  return apiFetch<CidrDbSchedule>('/routing/cidr-db/schedule', {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export async function getCidrDbStatusSummary() {
  return apiFetch<{
    success: boolean
    total_cidrs: number
    active_task?: CidrPipelineTask | null
  }>('/routing/cidr-db/status/summary')
}

export async function getAntifilterStatus() {
  return apiFetch<AntifilterStatus>('/routing/cidr-db/antifilter/status')
}

export async function refreshCidrDb(options?: {
  selectedFiles?: string[] | null
  retryFailedMode?: 'last' | 'selected'
  dryRun?: boolean
}) {
  return apiFetch<CidrPipelineActionResponse>('/routing/cidr-db/refresh', {
    method: 'POST',
    body: JSON.stringify({
      selected_files: options?.selectedFiles ?? null,
      retry_failed_mode: options?.retryFailedMode ?? null,
      dry_run: options?.dryRun ?? false,
    }),
  })
}

export async function getCidrSnapshotInfo() {
  return apiFetch<CidrSnapshotInfo>('/routing/cidr-db/snapshot/info')
}

export async function checkCidrSnapshot() {
  return apiFetch<CidrSnapshotInfo>('/routing/cidr-db/snapshot/check', { method: 'POST' })
}

export async function downloadCidrSnapshot() {
  return apiFetch<CidrPipelineActionResponse>('/routing/cidr-db/snapshot/download', {
    method: 'POST',
  })
}

export async function refreshAntifilter() {
  return apiFetch<CidrPipelineActionResponse>('/routing/cidr-db/antifilter/refresh', {
    method: 'POST',
  })
}

export async function generateCidrFromDb(options?: {
  regions?: string[] | null
  filter_by_antifilter?: boolean
  exclude_ru_cidrs?: boolean
  apply_after?: boolean
  deploy_after?: boolean
  target_node_id?: number | null
  sync_after?: boolean
}) {
  return apiFetch<CidrPipelineActionResponse>('/routing/cidr-db/generate', {
    method: 'POST',
    body: JSON.stringify({
      action: 'generate',
      regions: options?.regions ?? null,
      filter_by_antifilter: options?.filter_by_antifilter ?? false,
      exclude_ru_cidrs: options?.exclude_ru_cidrs ?? false,
      apply_after: options?.apply_after ?? false,
      deploy_after: options?.deploy_after ?? false,
      target_node_id: options?.target_node_id ?? null,
      sync_after: options?.sync_after ?? false,
    }),
  })
}

export async function estimateCidrFromDb(options?: {
  regions?: string[] | null
  filter_by_antifilter?: boolean
  exclude_ru_cidrs?: boolean
}) {
  return apiFetch<CidrPipelineActionResponse>(
    '/routing/cidr-db/generate',
    {
      method: 'POST',
      body: JSON.stringify({
        action: 'estimate',
        regions: options?.regions ?? null,
        filter_by_antifilter: options?.filter_by_antifilter ?? false,
        exclude_ru_cidrs: options?.exclude_ru_cidrs ?? false,
      }),
    },
  )
}

export async function deployCidrToNode(options?: {
  target_node_id?: number | null
  target_node_ids?: number[] | null
  all_online?: boolean
  sync_after?: boolean
  apply_after?: boolean
  selected_files?: string[] | null
}) {
  return apiFetch<CidrPipelineActionResponse>('/routing/cidr-db/deploy', {
    method: 'POST',
    body: JSON.stringify({
      target_node_id: options?.target_node_id ?? null,
      target_node_ids: options?.target_node_ids ?? null,
      all_online: options?.all_online ?? false,
      sync_after: options?.sync_after ?? true,
      apply_after: options?.apply_after ?? false,
      selected_files: options?.selected_files ?? null,
    }),
  })
}

export async function previewCidrDeploy(options?: {
  target_node_id?: number | null
  target_node_ids?: number[] | null
  all_online?: boolean
  selected_files?: string[] | null
}) {
  return apiFetch<CidrDeployPreview>('/routing/cidr-db/deploy/preview', {
    method: 'POST',
    body: JSON.stringify({
      target_node_id: options?.target_node_id ?? null,
      target_node_ids: options?.target_node_ids ?? null,
      all_online: options?.all_online ?? false,
      selected_files: options?.selected_files ?? null,
    }),
  })
}

export async function rollbackCidrFromBackup(options: {
  backup_stamp: string
  selected_files?: string[] | null
  redeploy_after?: boolean
  target_node_id?: number | null
  target_node_ids?: number[] | null
  all_online?: boolean
  sync_after?: boolean
  apply_after?: boolean
}) {
  return apiFetch<CidrPipelineActionResponse>('/routing/cidr-db/rollback', {
    method: 'POST',
    body: JSON.stringify({
      backup_stamp: options.backup_stamp,
      selected_files: options.selected_files ?? null,
      redeploy_after: options.redeploy_after ?? true,
      target_node_id: options.target_node_id ?? null,
      target_node_ids: options.target_node_ids ?? null,
      all_online: options.all_online ?? false,
      sync_after: options.sync_after ?? true,
      apply_after: options.apply_after ?? false,
    }),
  })
}

export async function addCustomCidrProviderEntries(
  providerKey: string,
  payload: { cidrs?: string[]; cidrs_text?: string; asns?: string[] },
) {
  return apiFetch<{
    success: boolean
    message: string
    provider_key: string
    cidrs_added: number
    asns_added: number
    total_cidrs?: number
    active_asn_count?: number
    rejected?: string[]
  }>(`/routing/cidr-db/providers/${encodeURIComponent(providerKey)}/custom`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function getManualCidrEntries(providerKey: string) {
  return apiFetch<ManualCidrEntries>(
    `/routing/cidr-db/providers/${encodeURIComponent(providerKey)}/custom`,
  )
}

export async function removeManualCidrEntries(
  providerKey: string,
  payload: { cidrs?: string[]; asns?: number[] },
) {
  return apiFetch<{ success: boolean; message: string }>(
    `/routing/cidr-db/providers/${encodeURIComponent(providerKey)}/custom/remove`,
    { method: 'POST', body: JSON.stringify(payload) },
  )
}

export async function getCidrBackgroundTask(taskId: string) {
  const resp = await apiFetch<
    { success?: boolean; task?: BackgroundTask } & BackgroundTask
  >(`/routing/cidr-db/tasks/${encodeURIComponent(taskId)}`)
  if (resp?.task?.task_id) return resp.task
  if (resp?.task_id) return resp as BackgroundTask
  throw new ApiError('Некорректный ответ сервера о статусе задачи', 500)
}

export async function getRouteBudget() {
  return apiFetch<RouteBudgetInfo>('/routing/cidr-db/route-budget')
}
