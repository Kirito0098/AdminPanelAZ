import { ApiError } from '@/api/http'
import { activeZoneIsoDate, endOfDayIso, parseTimestamp } from '@/lib/datetime'
import type { ClientAccessUntilConflictPayload } from '@/types'

/**
 * Дата из `<input type="date">` → конец выбранного дня (23:59:59.999) в часовом поясе
 * панели, как явный ISO-момент. Сервер хранит naive UTC, поэтому панель при чтении
 * возвращает тот же календарный день и «прочитать → сохранить» не сдвигает срок.
 */
export function accessDateToIso(value: string): string | null {
  return endOfDayIso(value)
}

/** Обратное преобразование: серверный timestamp → значение для date-picker в поясе панели. */
export function isoToDateInput(value: string | null | undefined): string {
  const date = parseTimestamp(value ?? null)
  return date ? activeZoneIsoDate(date) : ''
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
