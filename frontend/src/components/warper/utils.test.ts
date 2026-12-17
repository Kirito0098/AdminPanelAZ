import { describe, expect, it } from 'vitest'
import {
  buildUserDomainsTextFromItems,
  countActiveTextLines,
  extractProxyLink,
  normalizeOutboundMode,
  readWarperTraffic,
} from './utils'

describe('extractProxyLink', () => {
  it('returns a bare link unchanged', () => {
    expect(extractProxyLink('ss://YWVzLTI1Ni1nY206cGFzc0BleGFtcGxlLmNvbTo4Mzg4')).toBe(
      'ss://YWVzLTI1Ni1nY206cGFzc0BleGFtcGxlLmNvbTo4Mzg4',
    )
  })

  it('pulls the link out of command output', () => {
    expect(
      extractProxyLink("warper slave --link 'vless://uuid@host:443?security=reality' --mode slave"),
    ).toBe('vless://uuid@host:443?security=reality')
  })

  it('accepts hysteria2 and hy2 schemes', () => {
    expect(extractProxyLink('hy2://pass@host:8443')).toBe('hy2://pass@host:8443')
    expect(extractProxyLink('hysteria2://pass@host:8443')).toBe('hysteria2://pass@host:8443')
  })

  it('lowercases an upper-case scheme but keeps the link body intact', () => {
    expect(extractProxyLink('SS://abc@host:1')).toBe('ss://abc@host:1')
    expect(extractProxyLink('VLESS://Uuid@Host:443/Path?security=Reality')).toBe(
      'vless://Uuid@Host:443/Path?security=Reality',
    )
  })

  it('leaves unknown or empty input as-is', () => {
    expect(extractProxyLink('http://example.com')).toBe('http://example.com')
    expect(extractProxyLink('   ')).toBe('')
  })
})

describe('countActiveTextLines', () => {
  it('ignores comments and blank lines', () => {
    expect(countActiveTextLines('# header\n\n  a.example.com  \n# note\nb.example.com\n')).toBe(2)
  })

  it('returns zero for an empty text', () => {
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
  })

  it('prefers period counters over today counters', () => {
    expect(readWarperTraffic({ period_rx: 1, today_rx: 99, period_tx: 2, today_tx: 98 })).toEqual({
      rx: 1,
      tx: 2,
    })
  })

  it('accepts numeric strings and ignores unknown keys', () => {
    expect(readWarperTraffic({ period_rx: '42', period_tx: null })).toEqual({ rx: 42, tx: null })
    expect(readWarperTraffic(null)).toEqual({ rx: null, tx: null })
  })
})

describe('normalizeOutboundMode', () => {
  it('trims and lowercases known modes', () => {
    expect(normalizeOutboundMode(' VLESS ')).toBe('vless')
    expect(normalizeOutboundMode('Hysteria2')).toBeNull()
  })

  it('rejects unknown values', () => {
    expect(normalizeOutboundMode('proxy')).toBeNull()
    expect(normalizeOutboundMode(undefined)).toBeNull()
  })
})
