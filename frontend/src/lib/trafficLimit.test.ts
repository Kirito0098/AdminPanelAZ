import { describe, expect, it } from 'vitest'
import { parseTrafficLimitGb } from './trafficLimit'

const GB = 1_073_741_824

describe('parseTrafficLimitGb', () => {
  it('treats an empty field as removing the limit', () => {
    expect(parseTrafficLimitGb('')).toEqual({ kind: 'unset' })
    expect(parseTrafficLimitGb('   ')).toEqual({ kind: 'unset' })
  })

  it.each(['0', '-1', 'abc', '10abc', '1e3', '0x10'])(
    'rejects %j instead of clearing or silently accepting it',
    (raw) => {
      expect(parseTrafficLimitGb(raw)).toEqual({ kind: 'invalid' })
    },
  )

  it('accepts positive decimal gigabytes', () => {
    expect(parseTrafficLimitGb('100')).toEqual({ kind: 'bytes', bytes: 100 * GB })
    expect(parseTrafficLimitGb('0,5')).toEqual({ kind: 'bytes', bytes: 536_870_912 })
    expect(parseTrafficLimitGb('1.25')).toEqual({ kind: 'bytes', bytes: 1_342_177_280 })
  })
})
