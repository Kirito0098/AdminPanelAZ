import { afterAll, afterEach, beforeEach, describe, expect, it } from 'vitest'

import { endOfDayIso, formatDate, formatDateTime, formatTime, setActiveTimeZone } from '@/lib/datetime'

const originalTz = process.env.TZ

beforeEach(() => {
  process.env.TZ = 'UTC'
  setActiveTimeZone(null)
})

afterEach(() => {
  setActiveTimeZone(null)
  process.env.TZ = originalTz
})

afterAll(() => {
  process.env.TZ = originalTz
})

describe('endOfDayIso', () => {
  it('uses the end of the chosen day in the panel timezone, not UTC', () => {
    setActiveTimeZone('Europe/Moscow')
    expect(endOfDayIso('2026-12-31')).toBe('2026-12-31T20:59:59.999Z')
  })

  it('ignores the device timezone', () => {
    process.env.TZ = 'Asia/Tokyo'
    setActiveTimeZone('America/New_York')
    expect(endOfDayIso('2026-12-31')).toBe('2027-01-01T04:59:59.999Z')
  })

  it('follows DST offsets in the panel timezone', () => {
    setActiveTimeZone('Europe/Berlin')
    expect(endOfDayIso('2026-03-29')).toBe('2026-03-29T21:59:59.999Z')
    expect(endOfDayIso('2026-10-25')).toBe('2026-10-25T22:59:59.999Z')
  })

  it('falls back to the browser zone when the panel has none', () => {
    process.env.TZ = 'Asia/Tokyo'
    expect(endOfDayIso('2026-12-31')).toBe('2026-12-31T14:59:59.999Z')
  })

  it('rejects empty and impossible dates', () => {
    setActiveTimeZone('Europe/Moscow')
    expect(endOfDayIso('')).toBeNull()
    expect(endOfDayIso('31.12.2026')).toBeNull()
    expect(endOfDayIso('2026-02-30')).toBeNull()
  })
})

describe('форматирование дат', () => {
  const instant = new Date('2026-06-18T21:45:07Z')

  it.each([
    undefined,
    { day: '2-digit', month: '2-digit' },
    { hour: '2-digit', minute: '2-digit' },
    { dateStyle: 'medium' },
  ] satisfies Array<Intl.DateTimeFormatOptions | undefined>)('совпадает с toLocale*String, поля %o', (opts) => {
    for (const timeZone of ['Europe/Moscow', 'America/New_York']) {
      setActiveTimeZone(timeZone)
      const options = { timeZone, ...opts }
      expect(formatDateTime(instant, opts)).toBe(instant.toLocaleString('ru-RU', options))
      expect(formatDate(instant, opts)).toBe(instant.toLocaleDateString('ru-RU', options))
      if (!opts?.dateStyle) expect(formatTime(instant, opts)).toBe(instant.toLocaleTimeString('ru-RU', options))
    }
  })
})
