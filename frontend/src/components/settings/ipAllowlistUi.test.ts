import { describe, expect, it } from 'vitest'
import { allowlistSaveError, isValidAllowlistEntry, parseAllowlistInput } from './ipAllowlistUi'

describe('isValidAllowlistEntry', () => {
  it('accepts the forms the server parser accepts', () => {
    expect(isValidAllowlistEntry('10.0.0.0/255.255.255.0')).toBe(true)
    expect(isValidAllowlistEntry('10.0.0.0/24')).toBe(true)
    expect(isValidAllowlistEntry('10.0.0.5/24')).toBe(true)
    expect(isValidAllowlistEntry('10.0.0.5/255.255.255.0')).toBe(true)
    expect(isValidAllowlistEntry('10.0.0.0/0.0.0.0')).toBe(true)
    expect(isValidAllowlistEntry('10.0.0.0/255.255.255.255')).toBe(true)
    expect(isValidAllowlistEntry('10.0.0.0/128.0.0.0')).toBe(true)
    expect(isValidAllowlistEntry('10.0.0.0')).toBe(true)
    expect(isValidAllowlistEntry('::1')).toBe(true)
    expect(isValidAllowlistEntry('fe80::1')).toBe(true)
    expect(isValidAllowlistEntry('2001:db8::/32')).toBe(true)
    expect(isValidAllowlistEntry('::ffff:192.0.2.1')).toBe(true)
    expect(isValidAllowlistEntry('::')).toBe(true)
  })

  it('rejects forms the server parser rejects', () => {
    expect(isValidAllowlistEntry('10.0.0.0/33')).toBe(false)
    expect(isValidAllowlistEntry('10.0.0.0/255.0.255.0')).toBe(false)
    expect(isValidAllowlistEntry('10.0.0.0/255.255.255.1')).toBe(false)
    expect(isValidAllowlistEntry('1.2.3.4/')).toBe(false)
    expect(isValidAllowlistEntry('1.2.3.4/24/8')).toBe(false)
    expect(isValidAllowlistEntry('10.0.0.0/128')).toBe(false)
    expect(isValidAllowlistEntry('010.0.0.1')).toBe(false)
    expect(isValidAllowlistEntry('1.2.3')).toBe(false)
    expect(isValidAllowlistEntry('мусор')).toBe(false)
    expect(isValidAllowlistEntry('')).toBe(false)
  })

  it('rejects IPv6 zone ids, which never match a client address', () => {
    expect(isValidAllowlistEntry('fe80::1%eth0')).toBe(false)
    expect(isValidAllowlistEntry('fe80::1%eth0/64')).toBe(false)
  })
})

describe('parseAllowlistInput', () => {
  it('splits entries on commas, spaces and newlines', () => {
    expect(parseAllowlistInput('1.2.3.4 5.6.7.8\n10.0.0.0/8')).toEqual({
      entries: ['1.2.3.4', '5.6.7.8', '10.0.0.0/8'],
      invalid: [],
    })
    expect(parseAllowlistInput('1.2.3.4,5.6.7.8')).toEqual({
      entries: ['1.2.3.4', '5.6.7.8'],
      invalid: [],
    })
    expect(parseAllowlistInput('1.2.3.4, 5.6.7.8\n10.0.0.0/8')).toEqual({
      entries: ['1.2.3.4', '5.6.7.8', '10.0.0.0/8'],
      invalid: [],
    })
  })

  it('keeps a server-valid netmask entry and reports only real typos', () => {
    expect(parseAllowlistInput('10.0.0.0/255.255.255.0, fe80::1%eth0, мусор')).toEqual({
      entries: ['10.0.0.0/255.255.255.0'],
      invalid: ['fe80::1%eth0', 'мусор'],
    })
  })
})

describe('allowlistSaveError', () => {
  it('не считает серверную маску ошибкой, а пустой список — ошибкой только при включённом ограничении', () => {
    expect(allowlistSaveError(parseAllowlistInput('10.0.0.0/255.255.255.0'), true)).toBeNull()
    expect(allowlistSaveError(parseAllowlistInput(''), false)).toBeNull()
    expect(allowlistSaveError(parseAllowlistInput(''), true)).not.toBeNull()
  })
})
