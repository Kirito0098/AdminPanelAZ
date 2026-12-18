import { ApiError } from '@/api/http'
import { getActiveTimeZone, parseTimestamp } from '@/lib/datetime'
import type { ClientAccessUntilConflictPayload } from '@/types'

interface ZoneParts {
  year: number
  month: number
  day: number
  hour: number
  minute: number
  second: number
}

function zoneParts(instant: Date, timeZone: string): ZoneParts | null {
  try {
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone,
      hourCycle: 'h23',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    }).formatToParts(instant)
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

function parseDateInput(value: string): { year: number; month: number; day: number } | null {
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
  return { year, month, day }
}

/** UTC instant of 23:59:59.999 on the given calendar day in `timeZone` (DST-aware). */
function endOfDayUtc(
  year: number,
  month: number,
  day: number,
  timeZone: string,
): Date {
  const target = Date.UTC(year, month - 1, day, 23, 59, 59)
  let ts = target
  for (let i = 0; i < 4; i += 1) {
    const parts = zoneParts(new Date(ts), timeZone)
    if (!parts) break
    const asUtc = Date.UTC(
      parts.year,
      parts.month - 1,
      parts.day,
      parts.hour,
      parts.minute,
      parts.second,
    )
    const diff = target - asUtc
    if (diff === 0) break
    ts += diff
  }
  return new Date(ts + 999)
}

/**
 * Дата из `<input type="date">` → конец выбранного дня (23:59:59.999) в часовом поясе
 * панели, как явный ISO-момент. Сервер хранит naive UTC, поэтому панель при чтении
 * возвращает тот же календарный день и «прочитать → сохранить» не сдвигает срок.
 */
export function accessDateToIso(value: string): string | null {
  const parsed = parseDateInput(value)
  if (!parsed) return null
  return endOfDayUtc(parsed.year, parsed.month, parsed.day, getActiveTimeZone()).toISOString()
}

/** Обратное преобразование: серверный timestamp → значение для date-picker в поясе панели. */
export function isoToDateInput(value: string | null | undefined): string {
  const date = parseTimestamp(value ?? null)
  if (!date) return ''
  const parts = zoneParts(date, getActiveTimeZone())
  if (!parts) {
    const year = date.getFullYear()
    const month = String(date.getMonth() + 1).padStart(2, '0')
    const day = String(date.getDate()).padStart(2, '0')
    return `${year}-${month}-${day}`
  }
  return `${parts.year}-${String(parts.month).padStart(2, '0')}-${String(parts.day).padStart(2, '0')}`
}

/**
 * Разбирает 409 `access_until_conflict`. Принимает как `ApiError` от apiFetch,
 * так и уже разобранный payload — чтобы перебрасывание ошибки между слоями
 * не ломало флоу подтверждения.
 */
export function parseAccessUntilConflict(err: unknown): ClientAccessUntilConflictPayload | null {
  let payload: unknown
  if (err instanceof ApiError) {
    if (err.status !== 409) return null
    payload = err.payload
  } else {
    payload = err
  }
  if (!payload || typeof payload !== 'object') return null
  const raw = payload as Record<string, unknown>
  if (raw.code !== 'access_until_conflict') return null
  return {
    code: 'access_until_conflict',
    user_access_until: typeof raw.user_access_until === 'string' ? raw.user_access_until : null,
    client_access_until: typeof raw.client_access_until === 'string' ? raw.client_access_until : null,
  }
}
