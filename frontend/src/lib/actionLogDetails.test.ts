import { describe, expect, it } from 'vitest'
import { actionLogDetailsLabel } from './actionLogDetails'

describe('actionLogDetailsLabel: узел, с которым работал администратор', () => {
  it.each([
    ['openvpn_temp_block', 'ivan 7d; Узел: Второй', 'Клиент ivan, 7 дн.; Узел: Второй'],
    ['settings_run_doall', 'Узел: Второй', 'Узел: Второй'],
    ['openvpn_temp_block', 'ivan 7d', 'Клиент ivan, 7 дн.'],
  ])('%s: %s', (action, details, expected) => {
    expect(actionLogDetailsLabel(action, details)).toBe(expected)
  })
})
