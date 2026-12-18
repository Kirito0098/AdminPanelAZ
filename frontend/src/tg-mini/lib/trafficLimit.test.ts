import { describe, expect, it } from 'vitest'

import { parseTrafficLimitGb } from '@/tg-mini/lib/trafficLimit'

const GB = 1_073_741_824

describe('parseTrafficLimitGb', () => {
  it('treats a comma as the decimal separator, like the panel input', () => {
    // Панель (UserTrafficSection) делает replace(',', '.'), поэтому «1,000» — это 1 ГБ.
    expect(parseTrafficLimitGb('1,000')).toEqual({ kind: 'bytes', bytes: GB })
    expect(parseTrafficLimitGb('1,5')).toEqual({ kind: 'bytes', bytes: GB + GB / 2 })
  })

  it('accepts space, nbsp and thin-space thousands separators', () => {
    expect(parseTrafficLimitGb('1 000')).toEqual({ kind: 'bytes', bytes: 1000 * GB })
    expect(parseTrafficLimitGb('1\u00A0000')).toEqual({ kind: 'bytes', bytes: 1000 * GB })
    expect(parseTrafficLimitGb('1\u202F000')).toEqual({ kind: 'bytes', bytes: 1000 * GB })
    expect(parseTrafficLimitGb('1 000 000')).toEqual({ kind: 'bytes', bytes: 1_000_000 * GB })
  })

  it('rejects malformed separators and out-of-range values', () => {
    for (const raw of ['1 00', '1 0000', '1234 567', '0,0000000001', '9000000']) {
      expect(parseTrafficLimitGb(raw)).toEqual({ kind: 'invalid' })
    }
  })

  it('computes bytes without floating-point drift', () => {
    expect(parseTrafficLimitGb('0,1')).toEqual({ kind: 'bytes', bytes: 107_374_182 })
  })
})
