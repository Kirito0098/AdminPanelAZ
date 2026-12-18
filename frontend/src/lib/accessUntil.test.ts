import { afterAll, afterEach, beforeEach, describe, expect, it } from 'vitest'
import { accessDateToIso, isoToDateInput } from '@/lib/accessUntil'
import { setActiveTimeZone } from '@/lib/datetime'

/**
 * Panel timezone ≠ browser timezone: the browser (process TZ) must not leak into
 * either direction. The stored value is naive UTC; the date-picker value is the
 * calendar day in the panel timezone.
 */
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

describe('accessDateToIso', () => {
  it('uses the end of the chosen day in the panel timezone, not UTC', () => {
    setActiveTimeZone('Europe/Moscow')
    expect(accessDateToIso('2026-12-31')).toBe('2026-12-31T20:59:59.999Z')
  })

  it('ignores the browser timezone', () => {
    process.env.TZ = 'Asia/Tokyo'
    setActiveTimeZone('America/New_York')
    expect(accessDateToIso('2026-12-31')).toBe('2027-01-01T04:59:59.999Z')
  })

  it('follows DST offsets in the panel timezone', () => {
    setActiveTimeZone('Europe/Berlin')
    // Spring forward: 29.03.2026 is already UTC+2.
    expect(accessDateToIso('2026-03-29')).toBe('2026-03-29T21:59:59.999Z')
    // Fall back: 25.10.2026 is still UTC+1.
    expect(accessDateToIso('2026-10-25')).toBe('2026-10-25T22:59:59.999Z')
  })

  it('falls back to the browser zone when the panel has none', () => {
    process.env.TZ = 'Asia/Tokyo'
    expect(accessDateToIso('2026-12-31')).toBe('2026-12-31T14:59:59.999Z')
  })

  it('rejects empty and impossible dates', () => {
    setActiveTimeZone('Europe/Moscow')
    expect(accessDateToIso('')).toBeNull()
    expect(accessDateToIso('31.12.2026')).toBeNull()
    expect(accessDateToIso('2026-02-30')).toBeNull()
  })
})

describe('isoToDateInput', () => {
  it('maps a stored deadline back to its panel-timezone calendar day', () => {
    process.env.TZ = 'Asia/Tokyo'
    setActiveTimeZone('Europe/Moscow')
    expect(isoToDateInput('2026-12-31T20:59:59.999')).toBe('2026-12-31')
  })

  it('keeps the day for a panel-timezone end-of-day deadline in a negative zone', () => {
    process.env.TZ = 'Asia/Tokyo'
    setActiveTimeZone('America/New_York')
    expect(isoToDateInput('2027-01-01T04:59:59.999')).toBe('2026-12-31')
  })

  it('round-trips without drift', () => {
    const zones = ['Europe/Moscow', 'America/New_York', 'Asia/Tokyo', 'Europe/Berlin']
    const dates = ['2026-01-01', '2026-03-29', '2026-10-25', '2026-12-31']
    for (const zone of zones) {
      setActiveTimeZone(zone)
      for (const date of dates) {
        const iso = accessDateToIso(date)
        expect(iso, `${zone} ${date}`).not.toBeNull()
        expect(isoToDateInput(iso), `${zone} ${date}`).toBe(date)
        // A second load → save cycle must not move the deadline.
        expect(accessDateToIso(isoToDateInput(iso)!), `${zone} ${date}`).toBe(iso)
      }
    }
  })

  it('returns an empty value for empty or unparsable timestamps', () => {
    setActiveTimeZone('Europe/Moscow')
    expect(isoToDateInput(null)).toBe('')
    expect(isoToDateInput('')).toBe('')
    expect(isoToDateInput('not-a-date')).toBe('')
  })
})
