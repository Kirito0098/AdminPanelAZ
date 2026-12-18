import { describe, expect, it } from 'vitest'
import { newPasswordError } from './passwordPolicy'

const cases: Array<{ name: string; value: string; confirm?: string; rejected: boolean }> = [
  { name: 'empty password', value: '', rejected: true },
  { name: 'password shorter than the universal server floor', value: 'abc', rejected: true },
  { name: 'password at the floor', value: 'abcd', rejected: false },
  { name: 'mismatched confirmation', value: 'abcd', confirm: 'abce', rejected: true },
  { name: 'matching confirmation', value: 'abcd', confirm: 'abcd', rejected: false },
  { name: 'omitted confirmation', value: 'abcd', rejected: false },
]

describe('newPasswordError', () => {
  it('rejects empty, short and mismatched passwords and accepts valid input', () => {
    for (const item of cases) {
      expect(newPasswordError(item.value, item.confirm) !== null, item.name).toBe(item.rejected)
    }
  })
})
