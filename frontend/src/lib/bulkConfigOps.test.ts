import { describe, expect, it } from 'vitest'
import { resolveBulkTargets } from '@/lib/bulkConfigOps'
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
