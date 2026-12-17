import type { SelfServiceQuota } from '@/types'

export interface DashboardCreateAvailabilityInput {
  isAdmin: boolean
  quota: SelfServiceQuota | null
  quotaLoaded: boolean
  quotaFailed: boolean
}

export interface DashboardCreateAvailability {
  subscriptionExpired: boolean
  quotaReached: boolean
  createBlocked: boolean
  createDisabledByAdmin: boolean
  quotaFailed: boolean
  quotaUnknown: boolean
}

export function resolveDashboardCreateAvailability({
  isAdmin,
  quota,
  quotaLoaded,
  quotaFailed,
}: DashboardCreateAvailabilityInput): DashboardCreateAvailability {
  if (isAdmin) {
    return {
      subscriptionExpired: false,
      quotaReached: false,
      createBlocked: false,
      createDisabledByAdmin: false,
      quotaFailed: false,
      quotaUnknown: false,
    }
  }
  const subscriptionExpired = quota?.subscription_expired === true
  const quotaReached = Boolean(
    quota &&
      !subscriptionExpired &&
      quota.limit != null &&
      quota.used >= quota.limit,
  )
  const createBlocked =
    quotaFailed || !quotaLoaded || quota == null || !quota.can_create
  const createDisabledByAdmin = Boolean(
    quota &&
      !subscriptionExpired &&
      !quotaReached &&
      quota.can_create === false,
  )
  return {
    subscriptionExpired,
    quotaReached,
    createBlocked,
    createDisabledByAdmin,
    quotaFailed,
    quotaUnknown: !quotaFailed && !quotaLoaded,
  }
}
