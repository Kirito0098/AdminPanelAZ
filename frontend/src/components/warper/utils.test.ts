import { describe, expect, it } from 'vitest'
import { countActiveTextLines, extractProxyLink, normalizeOutboundMode, readWarperTraffic } from './utils'
import { buildUserDomainsTextFromItems } from '@/lib/warperDomainsSeed'

describe('extractProxyLink', () => {
  it('вытаскивает ссылку донора и нормализует схему', () => {
    expect(extractProxyLink('ss://YWVzLTI1Ni1nY206cGFzc0BleGFtcGxlLmNvbTo4Mzg4')).toBe(
      'ss://YWVzLTI1Ni1nY206cGFzc0BleGFtcGxlLmNvbTo4Mzg4',
    )
    expect(extractProxyLink("warper slave --link 'vless://uuid@host:443?security=reality' --mode slave")).toBe(
      'vless://uuid@host:443?security=reality',
    )
    expect(extractProxyLink('hy2://pass@host:8443')).toBe('hy2://pass@host:8443')
    expect(extractProxyLink('hysteria2://pass@host:8443')).toBe('hysteria2://pass@host:8443')
    expect(extractProxyLink('SS://abc@host:1')).toBe('ss://abc@host:1')
    expect(extractProxyLink('VLESS://Uuid@Host:443/Path?security=Reality')).toBe(
      'vless://Uuid@Host:443/Path?security=Reality',
    )
    expect(extractProxyLink('http://example.com')).toBe('http://example.com')
    expect(extractProxyLink('   ')).toBe('')
  })
})

describe('countActiveTextLines', () => {
  it('ignores comments and blank lines', () => {
    expect(countActiveTextLines('# header\n\n  a.example.com  \n# note\nb.example.com\n')).toBe(2)
    expect(countActiveTextLines('')).toBe(0)
  })
})

describe('buildUserDomainsTextFromItems', () => {
  it('keeps only user-type items with a label', () => {
    const text = buildUserDomainsTextFromItems([
      { domain: 'a.example.com', type: 'user' },
      { domain: 'builtin.example.com', type: 'builtin' },
      { name: 'b.example.com' },
      'raw.example.com',
    ])
    expect(text).toContain('a.example.com')
    expect(text).toContain('b.example.com')
    expect(text).toContain('raw.example.com')
    expect(text).not.toContain('builtin.example.com')
    expect(text.startsWith('# Пользовательские домены:')).toBe(true)
  })
})

describe('readWarperTraffic', () => {
  it('reads the same numbers for the overview card and the traffic tab', () => {
    expect(readWarperTraffic({ period_rx: 10, period_tx: 20 })).toEqual({ rx: 10, tx: 20 })
    expect(readWarperTraffic({ today_rx: 5, today_tx: 7 })).toEqual({ rx: 5, tx: 7 })
    expect(readWarperTraffic({ period_rx: 1, today_rx: 99, period_tx: 2, today_tx: 98 })).toEqual({ rx: 1, tx: 2 })
    expect(readWarperTraffic({ period_rx: '42', period_tx: null })).toEqual({ rx: 42, tx: null })
    expect(readWarperTraffic(null)).toEqual({ rx: null, tx: null })
  })
})

describe('normalizeOutboundMode', () => {
  it('trims and lowercases known modes and rejects unknown values', () => {
    expect(normalizeOutboundMode(' VLESS ')).toBe('vless')
    expect(normalizeOutboundMode('Hysteria2')).toBeNull()
    expect(normalizeOutboundMode('proxy')).toBeNull()
    expect(normalizeOutboundMode(undefined)).toBeNull()
  })
})

import { parseWarpSubnet, warpSubnetOverlap } from './utils'
it.each(['1.2.3.4/33', '1.2.3.256/24', '1.2.3/24'])('invalid subnet %s', (value) =>
  expect(parseWarpSubnet(value)).toBeNull(),
)
it.each([
  ['10.1.1.0/24', true],
  ['10.0.0.0/8', true],
  ['10.2.0.0/16', false],
  ['10.2.1.1/32', false],
] as const)('compares %s with node subnets', (input, match) => {
  expect(Boolean(warpSubnetOverlap(input, '10.2.0.0/16', { vpn: '10.1.0.0/16', fake: '10.2.0.0/16' }))).toBe(match)
})
