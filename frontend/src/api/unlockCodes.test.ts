import { describe, expect, it, vi } from 'vitest'

const apiFetch = vi.hoisted(() => vi.fn(async () => [] as unknown[]))

vi.mock('./http', () => ({ apiFetch }))

import { getUnlockCodes } from '@/api/unlockCodes'

describe('getUnlockCodes query building', () => {
  it('keeps the full list when called without options', async () => {
    await getUnlockCodes()
    expect(apiFetch).toHaveBeenLastCalledWith('/unlock-codes')
  })

  it('passes an explicit limit for the Mini App', async () => {
    await getUnlockCodes({ limit: 50 })
    expect(apiFetch).toHaveBeenLastCalledWith('/unlock-codes?limit=50')
  })

  it('combines the limit with include_revoked', async () => {
    await getUnlockCodes({ includeRevoked: true, limit: 20 })
    expect(apiFetch).toHaveBeenLastCalledWith('/unlock-codes?include_revoked=true&limit=20')
  })
})
