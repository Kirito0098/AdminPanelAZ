import { formatDate, getActiveTimeZone, getBrowserTimeZone, parseTimestamp } from '@/lib/datetime'

export type SnoozePreset = '1h' | '3h' | 'tomorrow9' | '3d'

export const SNOOZE_PRESETS: { id: SnoozePreset; label: string }[] = [
  { id: '1h', label: 'Через 1 час' },
  { id: '3h', label: 'Через 3 часа' },
  { id: 'tomorrow9', label: 'Завтра 9:00' },
  { id: '3d', label: 'Через 3 дня' },
]

interface ZonedParts {
  year: number
  month: number
  day: number
  hour: number
  minute: number
  second: number
}

const partsFormatters = new Map<string, Intl.DateTimeFormat>()

function getPartsFormatter(timeZone: string): Intl.DateTimeFormat | null {
  const cached = partsFormatters.get(timeZone)
  if (cached) return cached
  try {
    const formatter = new Intl.DateTimeFormat('en-US', {
      timeZone,
      hourCycle: 'h23',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
    partsFormatters.set(timeZone, formatter)
    return formatter
  } catch {
    return null
  }
}

function zonedParts(instant: Date, timeZone: string): ZonedParts | null {
  const formatter = getPartsFormatter(timeZone)
  if (!formatter) return null
  try {
    const parts = formatter.formatToParts(instant)
    const pick = (type: string) => Number(parts.find((part) => part.type === type)?.value)
    const hour = pick('hour')
    const value: ZonedParts = {
      year: pick('year'),
      month: pick('month'),
      day: pick('day'),
      hour: hour === 24 ? 0 : hour,
      minute: pick('minute'),
      second: pick('second'),
    }
    return Object.values(value).every((part) => Number.isFinite(part)) ? value : null
  } catch {
    return null
  }
}

function effectiveTimeZone(): string {
  const active = getActiveTimeZone()
  if (getPartsFormatter(active)) return active
  const browser = getBrowserTimeZone()
  return getPartsFormatter(browser) ? browser : 'UTC'
}

function wallTimeToUtc(fields: ZonedParts, timeZone: string, millisecond = 0): Date {
  const target = Date.UTC(fields.year, fields.month - 1, fields.day, fields.hour, fields.minute, fields.second)
  let ts = target
  for (let i = 0; i < 4; i += 1) {
    const zone = zonedParts(new Date(ts), timeZone)
    if (!zone) break
    const asUtc = Date.UTC(zone.year, zone.month - 1, zone.day, zone.hour, zone.minute, zone.second)
    const diff = target - asUtc
    if (diff === 0) break
    ts += diff
  }
  return new Date(ts + millisecond)
}

function dateKeyFromParts(parts: ZonedParts): string {
  const day = String(parts.day).padStart(2, '0')
  const month = String(parts.month).padStart(2, '0')
  return `${day}.${month}.${parts.year}`
}

/** Ключ для группировки ленты по дням в активном поясе. */
export function dayKey(value: string): string {
  const parsed = parseTimestamp(value)
  const parts = parsed ? zonedParts(parsed, effectiveTimeZone()) : null
  if (parts) return dateKeyFromParts(parts)
  return formatDate(value, { year: 'numeric', month: '2-digit', day: '2-digit' })
}

export function dayLabel(value: string, now = Date.now()): string {
  const parsed = parseTimestamp(value)
  const timeZone = effectiveTimeZone()
  const valueParts = parsed ? zonedParts(parsed, timeZone) : null
  const nowParts = zonedParts(new Date(now), timeZone)
  if (valueParts && nowParts) {
    const sameDay =
      valueParts.year === nowParts.year &&
      valueParts.month === nowParts.month &&
      valueParts.day === nowParts.day
    if (sameDay) return 'Сегодня'
    const yesterday = new Date(Date.UTC(nowParts.year, nowParts.month - 1, nowParts.day - 1))
    if (
      valueParts.year === yesterday.getUTCFullYear() &&
      valueParts.month === yesterday.getUTCMonth() + 1 &&
      valueParts.day === yesterday.getUTCDate()
    ) {
      return 'Вчера'
    }
  }
  return formatDate(value, { day: 'numeric', month: 'long' })
}

/** Пресет откладывания → UTC ISO с Z (сервер принимает только будущее). */
export function snoozeUntil(preset: SnoozePreset, now = new Date()): string {
  if (preset === '1h') return new Date(now.getTime() + 3_600_000).toISOString()
  if (preset === '3h') return new Date(now.getTime() + 3 * 3_600_000).toISOString()

  const timeZone = effectiveTimeZone()
  const nowParts = zonedParts(now, timeZone) ?? zonedParts(now, 'UTC')
  if (!nowParts) {
    const fallbackMs = preset === '3d' ? 3 * 86_400_000 : 86_400_000
    return new Date(now.getTime() + fallbackMs).toISOString()
  }
  if (preset === '3d') {
    const target = wallTimeToUtc(
      { ...nowParts, day: nowParts.day + 3 },
      timeZone,
      now.getUTCMilliseconds(),
    )
    return target.toISOString()
  }
  const tomorrow = new Date(Date.UTC(nowParts.year, nowParts.month - 1, nowParts.day + 1))
  const target = wallTimeToUtc(
    {
      year: tomorrow.getUTCFullYear(),
      month: tomorrow.getUTCMonth() + 1,
      day: tomorrow.getUTCDate(),
      hour: 9,
      minute: 0,
      second: 0,
    },
    timeZone,
  )
  return target.toISOString()
}

export function isSnoozed(snoozedUntil: string | null, now = Date.now()): boolean {
  return snoozedUntil !== null && Date.parse(snoozedUntil) > now
}
