/**
 * Centralised date/time formatting that respects the user's chosen timezone.
 *
 * Backend timestamps are stored as naive UTC (datetime.utcnow), i.e. without a
 * timezone designator. Such strings must be interpreted as UTC and then rendered
 * in the active timezone — otherwise the browser would treat them as local time
 * and show "server time" shifted by the local offset.
 */

const RU_LOCALE = 'ru-RU'

let activeTimeZone: string | undefined

/** Создание форматтера в десятки раз дороже самого форматирования, а дат на странице сотни. */
const displayFormatters = new Map<string, Intl.DateTimeFormat>()

export function getBrowserTimeZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  } catch {
    return 'UTC'
  }
}

/** Set the active timezone. Empty/nullish means "use the browser default". */
export function setActiveTimeZone(tz: string | null | undefined): void {
  const value = (tz ?? '').trim()
  activeTimeZone = value || undefined
  displayFormatters.clear()
}

/** The timezone actually used for formatting (resolves to browser when unset). */
export function getActiveTimeZone(): string {
  return activeTimeZone || getBrowserTimeZone()
}

const ISO_TS_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/
const ZONE_SUFFIX_RE = /(?:Z|[+-]\d{2}:?\d{2})$/i

function toDate(value: string | number | Date | null | undefined): Date | null {
  if (value === null || value === undefined || value === '') return null
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value
  if (typeof value === 'number') {
    const d = new Date(value)
    return Number.isNaN(d.getTime()) ? null : d
  }
  let s = String(value).trim()
  if (!s) return null
  if (/\sUTC$/i.test(s)) {
    // "YYYY-MM-DD HH:MM:SS UTC" -> ISO with an explicit zone.
    s = `${s.slice(0, -4).replace(' ', 'T')}Z`
  } else if (ISO_TS_RE.test(s) && !ZONE_SUFFIX_RE.test(s)) {
    // Naive backend timestamp (no timezone) -> interpret as UTC.
    s = `${s.replace(' ', 'T')}Z`
  }
  const d = new Date(s)
  return Number.isNaN(d.getTime()) ? null : d
}

/** Parse a backend timestamp into a Date, treating naive values as UTC. */
export function parseTimestamp(value: string | number | Date | null | undefined): Date | null {
  return toDate(value)
}

const DATE_FIELDS = ['weekday', 'year', 'month', 'day'] as const
const TIME_FIELDS = ['dayPeriod', 'hour', 'minute', 'second'] as const
const DATE_DEFAULTS = { year: 'numeric', month: 'numeric', day: 'numeric' } as const
const TIME_DEFAULTS = { hour: 'numeric', minute: 'numeric', second: 'numeric' } as const

type DisplayKind = 'datetime' | 'date' | 'time'

/** Те же поля по умолчанию, что у toLocaleString / toLocaleDateString / toLocaleTimeString. */
function displayOptions(kind: DisplayKind, opts?: Intl.DateTimeFormatOptions): Intl.DateTimeFormatOptions {
  const options: Intl.DateTimeFormatOptions = activeTimeZone ? { timeZone: activeTimeZone, ...opts } : { ...opts }
  if (options.dateStyle || options.timeStyle) return options
  const hasDate = DATE_FIELDS.some((field) => options[field] !== undefined)
  const hasTime = TIME_FIELDS.some((field) => options[field] !== undefined)
  if (kind === 'date') return hasDate ? options : { ...options, ...DATE_DEFAULTS }
  if (kind === 'time') return hasTime ? options : { ...options, ...TIME_DEFAULTS }
  return hasDate || hasTime ? options : { ...options, ...DATE_DEFAULTS, ...TIME_DEFAULTS }
}

function formatDisplay(
  kind: DisplayKind,
  value: DateInput,
  opts: Intl.DateTimeFormatOptions | undefined,
  fallback: string,
): string {
  const d = toDate(value)
  if (!d) return fallback
  try {
    const key = opts ? `${kind}|${JSON.stringify(opts)}` : kind
    let formatter = displayFormatters.get(key)
    if (!formatter) {
      formatter = new Intl.DateTimeFormat(RU_LOCALE, displayOptions(kind, opts))
      displayFormatters.set(key, formatter)
    }
    return formatter.format(d)
  } catch {
    return fallback
  }
}

type DateInput = string | number | Date | null | undefined

interface ZoneParts {
  year: number
  month: number
  day: number
  hour: number
  minute: number
  second: number
}

const zonePartsFormatters = new Map<string, Intl.DateTimeFormat>()

function zoneParts(instant: Date, timeZone: string): ZoneParts | null {
  try {
    let formatter = zonePartsFormatters.get(timeZone)
    if (!formatter) {
      formatter = new Intl.DateTimeFormat('en-US', {
        timeZone,
        hourCycle: 'h23',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      })
      zonePartsFormatters.set(timeZone, formatter)
    }
    const parts = formatter.formatToParts(instant)
    const pick = (type: string) => Number(parts.find((part) => part.type === type)?.value)
    const value: ZoneParts = {
      year: pick('year'),
      month: pick('month'),
      day: pick('day'),
      hour: pick('hour'),
      minute: pick('minute'),
      second: pick('second'),
    }
    return Object.values(value).every((n) => Number.isFinite(n)) ? value : null
  } catch {
    return null
  }
}

function endOfDayInZone(year: number, month: number, day: number, timeZone: string): Date | null {
  const target = Date.UTC(year, month - 1, day, 23, 59, 59)
  let ts = target
  for (let i = 0; i < 4; i += 1) {
    const parts = zoneParts(new Date(ts), timeZone)
    if (!parts) return null
    const asUtc = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second)
    const diff = target - asUtc
    if (diff === 0) break
    ts += diff
  }
  return new Date(ts + 999)
}

function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

export interface ActiveZoneDateParts {
  year: number
  month: number
  day: number
}

export function activeZoneDateParts(instant: Date = new Date()): ActiveZoneDateParts | null {
  const parts = zoneParts(instant, getActiveTimeZone())
  if (!parts) return null
  return { year: parts.year, month: parts.month, day: parts.day }
}

export function activeZoneIsoDate(instant: Date = new Date()): string {
  const parts = activeZoneDateParts(instant)
  if (!parts) {
    return `${instant.getUTCFullYear()}-${pad2(instant.getUTCMonth() + 1)}-${pad2(instant.getUTCDate())}`
  }
  return `${parts.year}-${pad2(parts.month)}-${pad2(parts.day)}`
}

/** `<input type="date">` (`YYYY-MM-DD`) → ISO конца этого дня в активном поясе панели. */
export function endOfDayIso(value: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim())
  if (!match) return null
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  const probe = new Date(Date.UTC(year, month - 1, day))
  if (
    probe.getUTCFullYear() !== year ||
    probe.getUTCMonth() !== month - 1 ||
    probe.getUTCDate() !== day
  ) {
    return null
  }
  const end = endOfDayInZone(year, month, day, getActiveTimeZone())
  return (end ?? endOfDayInZone(year, month, day, 'UTC'))?.toISOString() ?? null
}

/** Full date + time, e.g. "18.06.2026, 11:45:00" in the active timezone. */
export function formatDateTime(value: DateInput, opts?: Intl.DateTimeFormatOptions, fallback = '—'): string {
  return formatDisplay('datetime', value, opts, fallback)
}

/** Date only, e.g. "18.06.2026". */
export function formatDate(value: DateInput, opts?: Intl.DateTimeFormatOptions, fallback = '—'): string {
  return formatDisplay('date', value, opts, fallback)
}

/** Time only, e.g. "11:45:00". */
export function formatTime(value: DateInput, opts?: Intl.DateTimeFormatOptions, fallback = '—'): string {
  return formatDisplay('time', value, opts, fallback)
}

const MINUTE_MS = 60_000
const HOUR_MS = 60 * MINUTE_MS
const DAY_MS = 24 * HOUR_MS

/**
 * Относительное время в активном поясе: «только что», «5 мин назад», «2 ч назад»,
 * «вчера», «3 дн назад», иначе дата. Для дат из будущего/рассинхрона — «только что».
 */
export function formatRelative(value: DateInput, now: number = Date.now(), fallback = '—'): string {
  const d = toDate(value)
  if (!d) return fallback
  const diff = now - d.getTime()
  if (diff < MINUTE_MS) return 'только что'
  if (diff < HOUR_MS) return `${Math.floor(diff / MINUTE_MS)} мин назад`
  if (diff < DAY_MS) return `${Math.floor(diff / HOUR_MS)} ч назад`
  const days = Math.floor(diff / DAY_MS)
  if (days === 1) return 'вчера'
  if (days < 30) return `${days} дн назад`
  return formatDate(value)
}

/** Short label of the active timezone, e.g. "UTC+3" / "MSK", for hints. */
export function getTimeZoneLabel(tz?: string): string {
  const zone = tz || getActiveTimeZone()
  try {
    const parts = new Intl.DateTimeFormat(RU_LOCALE, {
      timeZone: zone,
      timeZoneName: 'shortOffset',
    }).formatToParts(new Date())
    const name = parts.find((p) => p.type === 'timeZoneName')?.value
    return name || zone
  } catch {
    return zone
  }
}
