import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

import { ADMIN_REPLY_PREFIX, MESSAGE_MAX_LEN, feedMaxLength } from '@/tg-mini/lib/messageLimits'

const backendSource = readFileSync(
  fileURLToPath(new URL('../../../../backend/app/services/user_messages.py', import.meta.url)),
  'utf8',
)

function backendNumber(name: string): number | null {
  const match = new RegExp(`^${name}\\s*=\\s*(\\d+)\\s*$`, 'm').exec(backendSource)
  return match ? Number(match[1]) : null
}

function backendString(name: string): string | null {
  const match = new RegExp(`^${name}\\s*=\\s*["'](.*)["']\\s*$`, 'm').exec(backendSource)
  return match ? match[1] : null
}

describe('messageLimits', () => {
  it('keeps the subscriber limit equal to the server limit', () => {
    expect(feedMaxLength('in')).toBe(MESSAGE_MAX_LEN)
  })

  it('leaves room for the admin reply prefix the server adds', () => {
    expect(feedMaxLength('out')).toBe(MESSAGE_MAX_LEN - ADMIN_REPLY_PREFIX.length - 1)
    expect(feedMaxLength('out')).toBeLessThan(feedMaxLength('in'))
  })

  it('pins MESSAGE_MAX_LEN to the backend constant', () => {
    expect(MESSAGE_MAX_LEN).toBe(backendNumber('MESSAGE_MAX_LEN'))
  })

  it('pins ADMIN_REPLY_PREFIX to the backend REPLY_PREFIX', () => {
    expect(ADMIN_REPLY_PREFIX).toBe(backendString('REPLY_PREFIX'))
  })

  it('reproduces the router formula for the outgoing message limit', () => {
    expect(feedMaxLength('out')).toBe(
      (backendNumber('MESSAGE_MAX_LEN') ?? 0) - (backendString('REPLY_PREFIX') ?? '').length - 1,
    )
  })
})
