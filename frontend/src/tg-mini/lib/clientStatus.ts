import { parseTimestamp } from '@/lib/datetime'
import type { User } from '@/types'

export type ClientStatus = 'active' | 'suspended' | 'expired'

type AccessUntilCarrier = Pick<User, 'access_until'>

/** `access_until` приходит как naive UTC — `parseTimestamp` переинтерпретирует его как UTC. */
export function isExpired(user: AccessUntilCarrier, now: number = Date.now()): boolean {
  const until = parseTimestamp(user.access_until)
  return until != null && until.getTime() < now
}

export function clientStatus(
  user: AccessUntilCarrier & Pick<User, 'suspended_at'>,
  now: number = Date.now(),
): ClientStatus {
  if (user.suspended_at) return 'suspended'
  if (isExpired(user, now)) return 'expired'
  return 'active'
}
