import { describe, expect, it } from 'vitest'
import {
  PASSWORD_MIN_LOCAL_LENGTH,
  PASSWORD_POLICY_HINT,
  newPasswordError,
} from './passwordPolicy'

describe('newPasswordError', () => {
  it('rejects an empty password', () => {
    expect(newPasswordError('')).toBe('Введите пароль')
  })

  it('rejects a password shorter than the universal server floor', () => {
    expect(newPasswordError('abc')).toBe(
      `Пароль должен содержать не менее ${PASSWORD_MIN_LOCAL_LENGTH} символов`,
    )
  })

  it('accepts a password at the floor (server decides the rest)', () => {
    expect(newPasswordError('abcd')).toBeNull()
  })

  it('enforces confirmation match only when provided', () => {
    expect(newPasswordError('abcd', 'abce')).toBe('Пароли не совпадают')
    expect(newPasswordError('abcd', 'abcd')).toBeNull()
    expect(newPasswordError('abcd')).toBeNull()
  })

  it('does not promise rules the client cannot verify', () => {
    expect(PASSWORD_POLICY_HINT).not.toContain('8 символов')
    expect(PASSWORD_POLICY_HINT).not.toContain('буквы и цифры')
  })
})
