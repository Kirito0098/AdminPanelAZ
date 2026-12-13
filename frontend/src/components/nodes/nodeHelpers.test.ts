import { describe, expect, it } from 'vitest'
import { isBareHost, sharedDomainError } from './nodeHelpers'

describe('isBareHost', () => {
  it.each([
    'ovpn.example.com',
    '10.0.0.5',
    'пример.рф',
    'host-1.example.com',
  ])('%s — допустимый домен', (value) => {
    expect(isBareHost(value)).toBe(true)
  })

  it.each([
    'https://ovpn.example.com/',
    'ovpn.example.com:443',
    'ovpn.example.com/path',
    'ovpn.example.com?x=1',
    'ovpn.example.com#x',
    'user@ovpn.example.com',
    'ovpn example.com',
    '.ovpn.example.com',
    'ovpn.example.com.',
    'ovpn..example.com',
    '-ovpn.example.com',
    '',
  ])('%s — недопустимый ввод', (value) => {
    expect(isBareHost(value)).toBe(false)
  })
})

describe('sharedDomainError', () => {
  it('объясняет формат домена по-русски', () => {
    expect(sharedDomainError('https://ovpn.example.com/')).toBe(
      'Домен должен быть именем хоста или IPv4 без схемы, порта и пути (например ovpn.example.com или 10.0.0.5)',
    )
    expect(sharedDomainError('ovpn.example.com')).toBeNull()
    expect(sharedDomainError('   ')).toBeNull()
  })

  it('не блокирует сохранённое легаси-значение', () => {
    expect(sharedDomainError('https://legacy.example.com/', 'https://legacy.example.com/')).toBeNull()
  })
})
