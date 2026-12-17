import { describe, expect, it } from 'vitest'
import { parseBulkActionDays, resolveBulkTargets } from '@/lib/bulkConfigOps'
import type { ConfigTag, VpnConfig } from '@/types'

const VIP: ConfigTag = { id: 1, name: 'vip' }
const OFFICE: ConfigTag = { id: 2, name: 'office' }

function config(id: number, tags: ConfigTag[] = []): VpnConfig {
  return {
    id,
    client_name: `client-${id}`,
    vpn_type: 'openvpn',
    owner_id: 1,
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
    profile_files: [],
    tags,
  }
}

describe('resolveBulkTargets', () => {
  it('sends only selected ids when a selection exists, even with an active tag filter', () => {
    const targets = resolveBulkTargets(
      [config(1, [VIP]), config(2, [VIP]), config(3, [OFFICE])],
      new Set([1]),
      [VIP.id],
    )

    expect(targets.configIds).toEqual([1])
    expect(targets.tagIds).toEqual([])
    expect(targets.bySelection).toBe(true)
    expect(targets.tagTargetCount).toBe(2)
  })

  it('uses tag targets when nothing is selected', () => {
    const targets = resolveBulkTargets(
      [config(1, [VIP]), config(2, [OFFICE]), config(3, [VIP, OFFICE])],
      new Set<number>(),
      [VIP.id],
    )

    expect(targets.configIds).toEqual([])
    expect(targets.tagIds).toEqual([1])
    expect(targets.bySelection).toBe(false)
    expect(targets.tagTargetCount).toBe(2)
  })

  it('counts every client matching any active tag', () => {
    const targets = resolveBulkTargets(
      [config(1, [VIP]), config(2, [OFFICE]), config(3, [VIP, OFFICE])],
      new Set<number>(),
      [VIP.id, OFFICE.id],
    )

    expect(targets.tagTargetCount).toBe(3)
  })
})

describe('parseBulkActionDays', () => {
  it('accepts whole days from 1 to 3650', () => {
    expect(parseBulkActionDays('7')).toBe(7)
    expect(parseBulkActionDays('3650')).toBe(3650)
  })

  it('rejects empty, non-numeric and out-of-range values', () => {
    expect(parseBulkActionDays('')).toBeNull()
    expect(parseBulkActionDays('abc')).toBeNull()
    expect(parseBulkActionDays('0')).toBeNull()
    expect(parseBulkActionDays('-1')).toBeNull()
    expect(parseBulkActionDays('3651')).toBeNull()
  })
})
