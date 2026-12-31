import type { Node } from '@/types'
import { routeTarget } from './infrastructure'
import { describe, expect, it } from 'vitest'
import { isBareHost, sharedDomainError } from './nodeHelpers'

describe('isBareHost', () => {
  it.each(['ovpn.example.com', '10.0.0.5', 'пример.рф', 'host-1.example.com'])('%s — допустимый домен', (value) => {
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
  it('возвращает ошибку для недопустимого домена и пропускает пустой', () => {
    expect(sharedDomainError('https://ovpn.example.com/')).not.toBeNull()
    expect(sharedDomainError('ovpn.example.com')).toBeNull()
    expect(sharedDomainError('   ')).toBeNull()
  })

  it('не блокирует сохранённое легаси-значение', () => {
    expect(sharedDomainError('https://legacy.example.com/', 'https://legacy.example.com/')).toBeNull()
  })
})

describe('routeTarget', () => {
  it('привязка для наблюдения не заменяет единственный адрес назначения прокси', () => {
    const proxy: Node = {
      id: 4,
      name: 'proxy',
      host: '192.0.2.1',
      port: 9101,
      status: 'online',
      is_local: false,
      mtls_enabled: false,
      node_kind: 'proxy',
      linked_vpn_node_id: 2,
      destination_ip: '192.0.2.3',
      metadata: {},
      created_at: '',
      updated_at: '',
    }
    const vpn: Node = {
      ...proxy,
      id: 3,
      node_kind: 'vpn',
      host: 'vpn.example.test',
      metadata: { server_ip: '192.0.2.3' },
    }
    const link: Node = { ...vpn, id: 2, host: '192.0.2.2', metadata: {} }
    expect(routeTarget(proxy, [proxy, vpn, link])).toBe(vpn)
    expect(routeTarget(proxy, [link])).toBeNull()
    expect(routeTarget(proxy, [vpn, { ...link, host: '192.0.2.3' }])).toBeNull()
  })
})
