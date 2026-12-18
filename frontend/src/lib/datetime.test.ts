import { afterAll, afterEach, beforeEach, describe, expect, it } from 'vitest'

import { endOfDayIso, setActiveTimeZone } from '@/lib/datetime'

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
