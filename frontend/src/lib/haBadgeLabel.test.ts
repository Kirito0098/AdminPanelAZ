import { describe, expect, it } from 'vitest'
import { formatHaBadgeLabel, formatHaSharedDomains, haBadgeTitle } from '@/lib/haBadgeLabel'

describe('formatHaBadgeLabel', () => {
  it('uses one shared domain when WG matches or is empty', () => {
    for (const shared_domain_wireguard of ['a.example', null]) {
      const ha = { shared_domain: 'a.example', shared_domain_wireguard, node_count: 2 }

      expect(formatHaSharedDomains(ha)).toBe('a.example')
      expect(formatHaBadgeLabel(ha)).toContain('a.example')
      expect(formatHaBadgeLabel(ha)).toContain('2')
    }
  })

  it('shows both domains when the group has its own WG domain', () => {
    const ha = { shared_domain: 'a.example', shared_domain_wireguard: 'b.example', node_count: 3 }

    expect(formatHaSharedDomains(ha)).toBe('a.example / b.example')
    expect(formatHaBadgeLabel(ha)).toContain('a.example / b.example')
    expect(formatHaBadgeLabel(ha)).toContain('3')
    expect(haBadgeTitle(ha)).toContain('3')
  })
})
