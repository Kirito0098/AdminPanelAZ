import { describe, expect, it } from 'vitest'
import { parseBulkActionDays } from '@/lib/bulkConfigOps'

describe('parseBulkActionDays', () => {
  it('accepts whole days from 1 to 3650', () => {
    expect(parseBulkActionDays('7')).toBe(7)
    expect(parseBulkActionDays('3650')).toBe(3650)
  })

  it('rejects empty, non-numeric and out-of-range values', () => {
    expect(parseBulkActionDays('')).toBeNull()
    expect(parseBulkActionDays('abc')).toBeNull()
    expect(parseBulkActionDays('0')).toBeNull()
    expect(parseBulkActionDays('-1')).toBeNull()
    expect(parseBulkActionDays('3651')).toBeNull()
  })
})
