// @vitest-environment node
import { afterAll, beforeAll, describe, expect, it } from 'vitest'

import { clientStatus, isExpired } from '@/tg-mini/lib/clientStatus'

const originalTz = process.env.TZ

beforeAll(() => {
  process.env.TZ = 'Europe/Moscow'
})

afterAll(() => {
  process.env.TZ = originalTz
})

describe('clientStatus', () => {
  it('reads access_until as UTC, not as local time', () => {
    // 10:00 naive UTC = 13:00 MSK; now = 12:00 MSK. Локальный парс считал бы срок истёкшим.
    const now = Date.parse('2026-12-12T09:00:00Z')

    expect(isExpired({ access_until: '2026-12-12T10:00:00' }, now)).toBe(false)
    expect(
      clientStatus({ access_until: '2026-12-12T10:00:00', suspended_at: null }, now),
    ).toBe('active')
  })

  it('marks an access_until already in the past as expired', () => {
    const now = Date.parse('2026-12-12T12:00:00Z')
    expect(isExpired({ access_until: '2026-12-12T10:00:00' }, now)).toBe(true)
  })

  it('keeps suspended above expired', () => {
    expect(
      clientStatus(
        { access_until: '2020-01-01T00:00:00', suspended_at: '2026-12-01T00:00:00' },
        Date.parse('2026-12-12T00:00:00Z'),
      ),
    ).toBe('suspended')
  })

  it('treats a missing access_until as not expired', () => {
    expect(isExpired({ access_until: null })).toBe(false)
    expect(clientStatus({ access_until: undefined, suspended_at: null })).toBe('active')
  })
})
