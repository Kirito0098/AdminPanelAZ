import { describe, expect, it } from 'vitest'

import { ADMIN_REPLY_PREFIX, MESSAGE_MAX_LEN, feedMaxLength } from '@/tg-mini/lib/messageLimits'

describe('messageLimits', () => {
  it('falls back to the built-in limits when the API gave none', () => {
    expect(feedMaxLength('in')).toBe(MESSAGE_MAX_LEN)
    expect(feedMaxLength('out')).toBe(MESSAGE_MAX_LEN - ADMIN_REPLY_PREFIX.length - 1)
    expect(feedMaxLength('out')).toBeLessThan(feedMaxLength('in'))
  })

  it('takes both limits from the API response when present', () => {
    const limits = { message_max_len: 1000, admin_reply_prefix: 'x', admin_reply_max_len: 900 }
    expect(feedMaxLength('in', limits)).toBe(1000)
    expect(feedMaxLength('out', limits)).toBe(900)
  })
})
