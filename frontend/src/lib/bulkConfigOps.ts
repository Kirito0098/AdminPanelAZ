export function parseBulkActionDays(raw: string): number | null {
  const days = Number.parseInt(raw, 10)
  if (!Number.isFinite(days) || days < 1 || days > 3650) return null
  return days
}
