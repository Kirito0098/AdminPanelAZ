import { afterAll, beforeEach, describe, expect, it } from 'vitest'

import { bandwidthPointLabel } from '@/lib/bandwidthPointLabel'
import { setActiveTimeZone } from '@/lib/datetime'

const originalTz = process.env.TZ

beforeEach(() => {
  process.env.TZ = 'UTC'
  setActiveTimeZone('UTC')
})

afterAll(() => {
  process.env.TZ = originalTz
  setActiveTimeZone(null)
})

describe('bandwidthPointLabel', () => {
  // Node TZ Europe/Moscow: vnStat day 17.12 -> 2026-12-16T21:00:00Z, profile TZ is UTC.
  const dayTimestamp = '2026-12-16T21:00:00Z'

  it('keeps the node calendar day for daily points instead of shifting it into the profile zone', () => {
    expect(bandwidthPointLabel('7d', '17.12', dayTimestamp)).toBe('17.12')
    expect(bandwidthPointLabel('30d', '17.12', dayTimestamp)).toBe('17.12')
  })

  it('renders five-minute points in the profile zone', () => {
    expect(bandwidthPointLabel('1d', '00:00', '2026-12-16T21:05:00Z')).toBe('21:05')
  })

  it('falls back to the label when there is no timestamp', () => {
    expect(bandwidthPointLabel('1d', '10:15', '')).toBe('10:15')
  })
})
