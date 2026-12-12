import { describe, expect, it } from 'vitest'
import { formatHaBadgeLabel, formatHaSharedDomains, haBadgeTitle } from '@/lib/haBadgeLabel'

describe('formatHaBadgeLabel', () => {
  it('uses the shared domain when WG and OpenVPN domains match', () => {
    const ha = { shared_domain: 'a.example', shared_domain_wireguard: 'a.example', node_count: 2 }

    expect(formatHaBadgeLabel(ha)).toBe('HA: a.example · 2 узла')
    expect(formatHaSharedDomains(ha)).toBe('a.example')
  })

  it('shows both domains when the group has its own WG domain', () => {
    const ha = { shared_domain: 'a.example', shared_domain_wireguard: 'b.example', node_count: 3 }

    expect(formatHaBadgeLabel(ha)).toBe('HA: a.example / b.example · 3 узла')
    expect(haBadgeTitle(ha)).toContain('3 узла')
  })

  it('falls back to the OpenVPN domain when WG is empty', () => {
    const ha = { shared_domain: 'a.example', shared_domain_wireguard: null, node_count: 2 }

    expect(formatHaBadgeLabel(ha)).toBe('HA: a.example · 2 узла')
  })
})
