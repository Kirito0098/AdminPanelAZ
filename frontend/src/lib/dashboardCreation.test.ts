import { describe, expect, it } from 'vitest'
import { resolveDashboardCreateAvailability } from '@/lib/dashboardCreation'
import type { SelfServiceQuota } from '@/types'

function quota(partial: Partial<SelfServiceQuota>): SelfServiceQuota {
  return {
    used: 0,
    limit: 5,
    remaining: 5,
    unlimited: false,
    subscription_expired: false,
    can_create: true,
    ...partial,
  }
}

describe('resolveDashboardCreateAvailability', () => {
  it('reports admin-disabled creation when can_create is false and the quota is not reached', () => {
    const state = resolveDashboardCreateAvailability({
      isAdmin: false,
      quota: quota({ used: 1, limit: 5, can_create: false }),
      quotaLoaded: true,
      quotaFailed: false,
    })

    expect(state.subscriptionExpired).toBe(false)
    expect(state.quotaReached).toBe(false)
    expect(state.createBlocked).toBe(true)
    expect(state.createDisabledByAdmin).toBe(true)
  })

  it('reports quota reached when used >= limit', () => {
    const state = resolveDashboardCreateAvailability({
      isAdmin: false,
      quota: quota({ used: 5, limit: 5, remaining: 0, can_create: false }),
      quotaLoaded: true,
      quotaFailed: false,
    })

    expect(state.quotaReached).toBe(true)
    expect(state.createDisabledByAdmin).toBe(false)
  })

  it('does not mask an expired subscription with the admin-disabled reason', () => {
    const state = resolveDashboardCreateAvailability({
      isAdmin: false,
      quota: quota({ used: 1, limit: 5, subscription_expired: true, can_create: false }),
      quotaLoaded: true,
      quotaFailed: false,
    })

    expect(state.subscriptionExpired).toBe(true)
    expect(state.createDisabledByAdmin).toBe(false)
  })

  it('fails closed while quota is unknown or failed', () => {
    const loadingState = resolveDashboardCreateAvailability({
      isAdmin: false,
      quota: null,
      quotaLoaded: false,
      quotaFailed: false,
    })
    const failedState = resolveDashboardCreateAvailability({
      isAdmin: false,
      quota: null,
      quotaLoaded: false,
      quotaFailed: true,
    })

    expect(loadingState.createBlocked).toBe(true)
    expect(loadingState.quotaUnknown).toBe(true)
    expect(failedState.createBlocked).toBe(true)
    expect(failedState.quotaFailed).toBe(true)
  })

  it('never blocks an admin', () => {
    const state = resolveDashboardCreateAvailability({
      isAdmin: true,
      quota: null,
      quotaLoaded: false,
      quotaFailed: true,
    })

    expect(state.createBlocked).toBe(false)
    expect(state.createDisabledByAdmin).toBe(false)
  })
})
