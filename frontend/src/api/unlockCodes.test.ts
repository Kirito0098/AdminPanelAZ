import { describe, expect, it, vi } from 'vitest'

const apiFetch = vi.hoisted(() => vi.fn(async () => [] as unknown[]))

vi.mock('./http', () => ({ apiFetch }))

import { getUnlockCodes } from '@/api/unlockCodes'

describe('getUnlockCodes query building', () => {
  it('keeps the full list by default and passes options as query parameters', async () => {
    const rows: Array<[Parameters<typeof getUnlockCodes>[0], string]> = [
      [undefined, '/unlock-codes'],
      [{ limit: 50 }, '/unlock-codes?limit=50'],
      [{ includeRevoked: true, limit: 20 }, '/unlock-codes?include_revoked=true&limit=20'],
    ]

    for (const [options, path] of rows) {
      await getUnlockCodes(options)
      expect(apiFetch).toHaveBeenLastCalledWith(path)
    }
  })
})
