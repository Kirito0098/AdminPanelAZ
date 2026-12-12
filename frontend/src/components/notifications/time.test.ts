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

  it('«завтра 9:00» — на следующий день в 09:00 локального пояса', () => {
    const target = new Date(snoozeUntil('tomorrow9', new Date(NOW)))
    const expected = new Date(NOW)
    expected.setDate(expected.getDate() + 1)
    expected.setHours(9, 0, 0, 0)
    expect(target.getTime()).toBe(expected.getTime())
  })
})

describe('isSnoozed', () => {
  it('true только для будущего срока', () => {
    expect(isSnoozed(new Date(NOW + 1000).toISOString(), NOW)).toBe(true)
    expect(isSnoozed(new Date(NOW - 1000).toISOString(), NOW)).toBe(false)
    expect(isSnoozed(null, NOW)).toBe(false)
  })
})
