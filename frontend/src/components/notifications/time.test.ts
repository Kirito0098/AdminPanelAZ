import { beforeEach, describe, expect, it } from 'vitest'

import { setActiveTimeZone } from '@/lib/datetime'
import { SNOOZE_PRESETS, dayKey, dayLabel, isSnoozed, snoozeUntil } from './time'

const NOW = Date.parse('2026-12-12T10:00:00Z')

beforeEach(() => {
  setActiveTimeZone('UTC')
})

describe('dayKey/dayLabel', () => {
  it('группирует по дням в активном поясе', () => {
    expect(dayKey('2026-12-12T23:30:00')).toBe('12.12.2026')
    expect(dayLabel('2026-12-12T09:00:00', NOW)).toBe('Сегодня')
    expect(dayLabel('2026-12-11T09:00:00', NOW)).toBe('Вчера')
    expect(dayLabel('2026-12-01T09:00:00', NOW)).toBe('1 декабря')
  })

  it('«Вчера» не ломается в узком окне после перехода на летнее время', () => {
    setActiveTimeZone('Europe/Berlin')
    // 00:30 30 марта по Берлину (29 марта был 23-часовой день).
    const now = Date.parse('2026-03-29T22:30:00Z')
    expect(dayLabel('2026-03-29T12:00:00Z', now)).toBe('Вчера')
  })
})

describe('snoozeUntil', () => {
  it('все пресеты в будущем', () => {
    for (const preset of SNOOZE_PRESETS) {
      expect(Date.parse(snoozeUntil(preset.id, new Date(NOW)))).toBeGreaterThan(NOW)
    }
  })

  it('относительные пресеты считают часы и дни', () => {
    expect(Date.parse(snoozeUntil('1h', new Date(NOW)))).toBe(NOW + 3_600_000)
    expect(Date.parse(snoozeUntil('3h', new Date(NOW)))).toBe(NOW + 3 * 3_600_000)
    expect(Date.parse(snoozeUntil('3d', new Date(NOW)))).toBe(NOW + 3 * 86_400_000)
  })

  it('«завтра 9:00» — 09:00 активного пояса панели, а не браузера', () => {
    setActiveTimeZone('Europe/Moscow')
    expect(snoozeUntil('tomorrow9', new Date(NOW))).toBe('2026-12-13T06:00:00.000Z')
  })

  it('«завтра 9:00» учитывает переход на летнее время в активном поясе', () => {
    setActiveTimeZone('Europe/Berlin')
    // 28 марта 13:00 CET; 29 марта 09:00 — уже CEST (UTC+2).
    const now = new Date('2026-03-28T12:00:00Z')
    expect(snoozeUntil('tomorrow9', now)).toBe('2026-03-29T07:00:00.000Z')
  })

  it('«через 3 дня» сохраняет местное время сквозь переход на летнее время', () => {
    setActiveTimeZone('Europe/Berlin')
    const now = new Date('2026-03-28T12:00:00Z')
    // 31 марта 13:00 CEST = 11:00 UTC (на 71 час, а не на 72).
    expect(snoozeUntil('3d', now)).toBe('2026-03-31T11:00:00.000Z')
  })

  it('даже в UTC-окружении использует активный пояс для «завтра 9:00»', () => {
    setActiveTimeZone('Europe/Moscow')
    expect(snoozeUntil('tomorrow9', new Date(NOW))).not.toBe('2026-12-13T09:00:00.000Z')
  })
})

describe('isSnoozed', () => {
  it('true только для будущего срока', () => {
    expect(isSnoozed(new Date(NOW + 1000).toISOString(), NOW)).toBe(true)
    expect(isSnoozed(new Date(NOW - 1000).toISOString(), NOW)).toBe(false)
    expect(isSnoozed(null, NOW)).toBe(false)
  })
})
