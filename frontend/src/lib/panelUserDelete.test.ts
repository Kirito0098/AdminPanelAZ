import { describe, expect, it } from 'vitest'
import { PANEL_USER_DELETE_CONFIG_WARNING, panelUserDeleteResultMessage } from './panelUserDelete'

describe('panelUserDelete', () => {
  it('warns that VPN configs on servers are deleted with the account', () => {
    expect(PANEL_USER_DELETE_CONFIG_WARNING).toMatch(/VPN-конфиги/)
    expect(PANEL_USER_DELETE_CONFIG_WARNING).toMatch(/сервер/)
  })

  it('prefers the server deletion message', () => {
    expect(
      panelUserDeleteResultMessage('Пользователь и его конфиги на серверах удалены', 'ivan'),
    ).toBe('Пользователь и его конфиги на серверах удалены')
  })

  it('falls back to a message with the username', () => {
    expect(panelUserDeleteResultMessage(undefined, 'ivan')).toBe('Пользователь «ivan» удалён')
    expect(panelUserDeleteResultMessage('   ', 'ivan')).toBe('Пользователь «ivan» удалён')
  })
})
