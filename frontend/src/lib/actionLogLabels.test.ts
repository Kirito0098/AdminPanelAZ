import { describe, expect, it } from 'vitest'
import { actionLogLabel } from './actionLogLabels'

describe('actionLogLabel fallback', () => {
  it('turns an unknown action code into readable text', () => {
    expect(actionLogLabel('some_new_action')).toBe('some new action')
  })
})
