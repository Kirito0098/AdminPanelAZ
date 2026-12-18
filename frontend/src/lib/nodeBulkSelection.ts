export type BulkSelectionScope = {
  selectedIds: number[]
  selectedCount: number
  visibleCount: number
  allSelected: boolean
}

export function scopeBulkSelection(
  visibleIds: readonly number[],
  selectedIds: readonly number[],
): BulkSelectionScope {
  const selectedSet = new Set(selectedIds)
  const scopedSelectedIds = visibleIds.filter((id) => selectedSet.has(id))
  return {
    selectedIds: scopedSelectedIds,
    selectedCount: scopedSelectedIds.length,
    visibleCount: visibleIds.length,
    allSelected: visibleIds.length > 0 && scopedSelectedIds.length === visibleIds.length,
  }
}
