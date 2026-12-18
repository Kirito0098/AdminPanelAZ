import { describe, expect, it } from 'vitest'
import { panelUserDeleteResultMessage } from './panelUserDelete'

describe('panelUserDeleteResultMessage', () => {
  it('prefers the server message and falls back to the username', () => {
    expect(panelUserDeleteResultMessage('  Удалено на серверах  ', 'ivan')).toBe(
      'Удалено на серверах',
    )
    expect(panelUserDeleteResultMessage(undefined, 'ivan')).toContain('ivan')
    expect(panelUserDeleteResultMessage('   ', 'ivan')).toContain('ivan')
  })
})
