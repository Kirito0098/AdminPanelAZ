import { afterAll, afterEach, beforeEach, describe, expect, it } from 'vitest'

import { setActiveTimeZone } from '@/lib/datetime'
import { localIsoDate, localIsoDateOffset } from '@/tg-mini/lib/localDate'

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

describe('localIsoDate', () => {
  it('formats the calendar day in the panel timezone, not the device', () => {
    process.env.TZ = 'Asia/Tokyo'
    setActiveTimeZone('Europe/Moscow')
    expect(localIsoDate(new Date('2026-12-31T20:59:59.999Z'))).toBe('2026-12-31')
  })

  it('falls back to the browser zone when the panel has none', () => {
    process.env.TZ = 'Asia/Tokyo'
    expect(localIsoDate(new Date('2026-12-31T20:59:59.999Z'))).toBe('2027-01-01')
  })
})

describe('localIsoDateOffset', () => {
  it('adds calendar days in the panel timezone, not the device', () => {
    process.env.TZ = 'Asia/Tokyo'
    setActiveTimeZone('Europe/Moscow')
    expect(localIsoDateOffset(30, new Date('2026-12-31T20:59:59.999Z'))).toBe('2027-01-30')
  })

  it('adds calendar days in the browser zone when the panel has none', () => {
    process.env.TZ = 'Asia/Tokyo'
    expect(localIsoDateOffset(1, new Date('2026-12-31T20:59:59.999Z'))).toBe('2027-01-02')
  })
})
