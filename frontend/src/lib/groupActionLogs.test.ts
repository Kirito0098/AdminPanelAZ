import { describe, expect, it } from 'vitest'
import { actionSearchScopeHint } from '@/lib/groupActionLogs'

describe('actionSearchScopeHint', () => {
  it('is silent while the journal fits the page and warns once the page is full', () => {
    expect(actionSearchScopeHint(40, 100)).toBeNull()
    expect(actionSearchScopeHint(100, 100)).not.toBeNull()
  })
})
