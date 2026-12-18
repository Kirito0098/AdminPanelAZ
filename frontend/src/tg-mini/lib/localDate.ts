import { activeZoneDateParts, activeZoneIsoDate } from '@/lib/datetime'

function pad(value: number): string {
  return String(value).padStart(2, '0')
}

/** Календарная дата в активном часовом поясе панели — значение для `<input type="date">`. */
export function localIsoDate(date: Date = new Date()): string {
  return activeZoneIsoDate(date)
}

export function localIsoDateOffset(days: number, date: Date = new Date()): string {
  const parts = activeZoneDateParts(date)
  const shifted = new Date(
    parts
      ? Date.UTC(parts.year, parts.month - 1, parts.day + days)
      : Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate() + days),
  )
  return `${shifted.getUTCFullYear()}-${pad(shifted.getUTCMonth() + 1)}-${pad(shifted.getUTCDate())}`
}
