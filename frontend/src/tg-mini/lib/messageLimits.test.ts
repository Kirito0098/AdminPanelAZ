import { describe, expect, it } from 'vitest'

import { ADMIN_REPLY_PREFIX, MESSAGE_MAX_LEN, feedMaxLength } from '@/tg-mini/lib/messageLimits'

describe('messageLimits', () => {
  it('keeps the subscriber limit equal to the server limit', () => {
    expect(feedMaxLength('in')).toBe(MESSAGE_MAX_LEN)
  })

  it('leaves room for the admin reply prefix the server adds', () => {
    expect(feedMaxLength('out')).toBe(MESSAGE_MAX_LEN - ADMIN_REPLY_PREFIX.length - 1)
    expect(feedMaxLength('out')).toBeLessThan(feedMaxLength('in'))
  })
})
