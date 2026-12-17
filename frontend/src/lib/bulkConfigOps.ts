import type { VpnConfig } from '@/types'

export interface BulkTargets {
  configIds: number[]
  tagIds: number[]
  bySelection: boolean
  tagTargetCount: number
}

export function parseBulkActionDays(raw: string): number | null {
  const days = Number.parseInt(raw, 10)
  if (!Number.isFinite(days) || days < 1 || days > 3650) return null
  return days
}

export function resolveBulkTargets(
  configs: VpnConfig[],
  selectedIds: Iterable<number>,
  tagFilterIds: number[],
): BulkTargets {
  const configIds = [...new Set(selectedIds)]
  const bySelection = configIds.length > 0
  const tagIds = bySelection ? [] : tagFilterIds
  const activeTagIds = new Set(tagFilterIds)
  const tagTargetCount =
    activeTagIds.size === 0
      ? 0
      : configs.filter((config) =>
          (config.tags ?? []).some((tag) => activeTagIds.has(tag.id)),
        ).length
  return { configIds, tagIds, bySelection, tagTargetCount }
}
