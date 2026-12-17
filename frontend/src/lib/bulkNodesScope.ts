import type { BulkNodesScope } from '@/types'

export type BulkNodesScopeMode = 'all' | 'user_ids' | 'filter'

export function defaultBulkNodesScope(params: {
  hasPreset: boolean
  selectedCount: number
  filterActive: boolean
}): BulkNodesScopeMode {
  if (params.hasPreset) return 'all'
  if (params.selectedCount > 0) return 'user_ids'
  if (params.filterActive) return 'filter'
  return 'all'
}

export function isBulkNodesFilterSupported(params: {
  filterActive?: boolean
  filterState?: string
  filterUserIds?: number[]
}): boolean {
  if (params.filterUserIds !== undefined) return Boolean(params.filterActive)
  const state = (params.filterState ?? 'all').trim()
  return state !== 'all' && state !== 'inactive'
}

export function buildBulkNodesScopeRequest(params: {
  mode: BulkNodesScopeMode
  selectedUserIds: number[]
  filterUserIds?: number[]
  filterState?: string
  filterQuery?: string | null
}): BulkNodesScope {
  if (params.mode === 'user_ids') {
    return { mode: 'user_ids', user_ids: params.selectedUserIds }
  }
  if (params.mode === 'filter') {
    if (params.filterUserIds !== undefined) {
      return { mode: 'user_ids', user_ids: params.filterUserIds }
    }
    return {
      mode: 'filter',
      state: (params.filterState ?? 'all').trim(),
      q: params.filterQuery?.trim() || null,
    }
  }
  return { mode: 'all' }
}
