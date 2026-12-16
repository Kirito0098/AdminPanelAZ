import { describe, expect, it } from 'vitest'

import { parseTrafficLimitGb } from '@/tg-mini/lib/trafficLimit'

const GB = 1_073_741_824

describe('parseTrafficLimitGb', () => {
  it('treats an empty field as "remove the limit"', () => {
    expect(parseTrafficLimitGb('')).toEqual({ kind: 'unset' })
    expect(parseTrafficLimitGb('   ')).toEqual({ kind: 'unset' })
  })

  it.each(['0', '0,5x', '-3', 'abc'])('rejects %j instead of removing the limit', (raw) => {
    expect(parseTrafficLimitGb(raw)).toEqual({ kind: 'invalid' })
  })

  it('accepts fractional gigabytes with dot or comma', () => {
    expect(parseTrafficLimitGb('0,5')).toEqual({ kind: 'bytes', bytes: 536_870_912 })
    expect(parseTrafficLimitGb('0.5')).toEqual({ kind: 'bytes', bytes: 536_870_912 })
    expect(parseTrafficLimitGb('10')).toEqual({ kind: 'bytes', bytes: 10_737_418_240 })
  })

  it('rejects exponent and hex forms instead of reading them as numbers', () => {
    expect(parseTrafficLimitGb('1e3')).toEqual({ kind: 'invalid' })
    expect(parseTrafficLimitGb('1E3')).toEqual({ kind: 'invalid' })
    expect(parseTrafficLimitGb('0x10')).toEqual({ kind: 'invalid' })
  })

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

  it('rejects malformed thousands separators', () => {
    expect(parseTrafficLimitGb('1 00')).toEqual({ kind: 'invalid' })
    expect(parseTrafficLimitGb('1 0000')).toEqual({ kind: 'invalid' })
    expect(parseTrafficLimitGb('1234 567')).toEqual({ kind: 'invalid' })
  })

  it('rejects values that round to zero bytes', () => {
    expect(parseTrafficLimitGb('0,0000000001')).toEqual({ kind: 'invalid' })
  })

  it('rejects values beyond the safe integer range', () => {
    expect(parseTrafficLimitGb('9000000')).toEqual({ kind: 'invalid' })
  })

  it('computes bytes without floating-point drift', () => {
    expect(parseTrafficLimitGb('0,1')).toEqual({ kind: 'bytes', bytes: 107_374_182 })
    expect(parseTrafficLimitGb('1.25')).toEqual({ kind: 'bytes', bytes: 1_342_177_280 })
  })
})
