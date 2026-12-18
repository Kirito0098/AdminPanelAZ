import { describe, expect, it } from 'vitest'

import { formatDurationShort } from '@/lib/formatTraffic'

describe('formatDurationShort', () => {
  it('keeps minutes and hours under one day', () => {
    expect(formatDurationShort(59)).toBe('<1м')
    expect(formatDurationShort(37 * 60)).toBe('37м')
    expect(formatDurationShort(4 * 3600 + 12 * 60)).toBe('4ч 12м')
    expect(formatDurationShort(2 * 3600)).toBe('2ч')
  })

  it('shows days for sessions longer than a day', () => {
    expect(formatDurationShort(145 * 3600 + 47 * 60)).toBe('6 дн 1 ч')
    expect(formatDurationShort(48 * 3600)).toBe('2 дн')
    expect(formatDurationShort(50 * 3600 + 30 * 60)).toBe('2 дн 2 ч')
  })

  it('returns a dash for invalid values', () => {
    expect(formatDurationShort(null)).toBe('—')
    expect(formatDurationShort(undefined)).toBe('—')
    expect(formatDurationShort(-1)).toBe('—')
    expect(formatDurationShort(Number.NaN)).toBe('—')
  })
})
