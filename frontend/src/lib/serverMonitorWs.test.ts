import { describe, expect, it } from 'vitest'

import { buildServerMonitorWsUrl } from './serverMonitorWs'

describe('buildServerMonitorWsUrl', () => {
  it('строит адрес под /api', () => {
    expect(
      buildServerMonitorWsUrl(
        { ticket: 't1', iface: 'eth0' },
        { apiBase: '/api', pageUrl: 'http://panel.example.com/' },
      ),
    ).toBe('ws://panel.example.com/api/server-monitor/ws?ticket=t1&iface=eth0')
  })

  it('сохраняет ACCESS_PATH /panel', () => {
    expect(
      buildServerMonitorWsUrl(
        { ticket: 't1' },
        { apiBase: '/panel/api', pageUrl: 'http://panel.example.com/panel/' },
      ),
    ).toBe('ws://panel.example.com/panel/api/server-monitor/ws?ticket=t1')
  })

  it('не ломается на ACCESS_PATH /api2 (строковый replace дал бы «2/api»)', () => {
    expect(
      buildServerMonitorWsUrl(
        { ticket: 't1' },
        { apiBase: '/api2/api', pageUrl: 'http://panel.example.com/' },
      ),
    ).toBe('ws://panel.example.com/api2/api/server-monitor/ws?ticket=t1')
  })

  it('не ломается на ACCESS_PATH /http', () => {
    expect(
      buildServerMonitorWsUrl(
        { ticket: 't1' },
        { apiBase: '/http/api', pageUrl: 'http://panel.example.com/' },
      ),
    ).toBe('ws://panel.example.com/http/api/server-monitor/ws?ticket=t1')
  })

  it('https-страница даёт wss', () => {
    expect(
      buildServerMonitorWsUrl(
        { ticket: 't1' },
        { apiBase: '/api', pageUrl: 'https://panel.example.com/' },
      ),
    ).toBe('wss://panel.example.com/api/server-monitor/ws?ticket=t1')
  })

  it('не теряет тикет и не подставляет токен доступа', () => {
    const url = buildServerMonitorWsUrl(
      { ticket: 'secret-ticket', iface: 'wg0' },
      { apiBase: '/api', pageUrl: 'http://panel.example.com/' },
    )
    expect(url).toContain('ticket=secret-ticket')
    expect(url).toContain('iface=wg0')
    expect(url).not.toContain('Bearer')
  })
})
