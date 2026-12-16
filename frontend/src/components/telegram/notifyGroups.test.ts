import { describe, expect, it } from 'vitest'
import {
  applyGroupToggle,
  enabledCount,
  isIndeterminate,
  notifyGroupTitle,
  shouldShowGroupToggle,
} from './notifyGroups'

describe('notifyGroups', () => {
  const groups = [
    ['login', 'backup'],
    ['error', 'warning'],
  ]
  const keys = groups.flat()

  it('counts only explicitly enabled keys', () => {
    expect(enabledCount(keys, { login: true, backup: false })).toBe(1)
    expect(enabledCount(keys, {})).toBe(0)
  })

  it('is indeterminate only for a partial group selection', () => {
    expect(isIndeterminate(keys, {})).toBe(false)
    expect(isIndeterminate(keys, { login: true })).toBe(true)
    expect(isIndeterminate(keys, { login: true, backup: true, error: true, warning: true })).toBe(false)
    expect(isIndeterminate([], { login: true })).toBe(false)
  })

  it('applies a group toggle without touching keys outside the group', () => {
    const next = applyGroupToggle({ login: true, error: true }, ['backup', 'warning'], true)
    expect(next).toEqual({ login: true, error: true, backup: true, warning: true })
    expect(next.login).toBe(true)
    const off = applyGroupToggle(next, ['backup'], false)
    expect(off.backup).toBe(false)
    expect(off.warning).toBe(true)
  })

  it('does not mutate the input map', () => {
    const toggles = { login: true }
    const next = applyGroupToggle(toggles, ['login'], false)
    expect(toggles.login).toBe(true)
    expect(next).not.toBe(toggles)
  })

  it('shows a group toggle only when several groups exist', () => {
    expect(shouldShowGroupToggle(0)).toBe(false)
    expect(shouldShowGroupToggle(1)).toBe(false)
    expect(shouldShowGroupToggle(2)).toBe(true)
  })

  it('separates owner reminder and admin user reminder group titles', () => {
    expect(notifyGroupTitle('reminders', 'Напоминания')).toBe('Личные напоминания владельцу')
    expect(notifyGroupTitle('owner_reminders', 'Мои напоминания')).toBe('Напоминания пользователей')
    expect(notifyGroupTitle('login', 'Входы')).toBe('Входы')
  })
})
