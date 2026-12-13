import { describe, expect, it } from 'vitest'

import { parseTrafficLimitGb } from '@/tg-mini/lib/trafficLimit'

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
})
