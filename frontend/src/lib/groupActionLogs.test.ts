import { describe, expect, it } from 'vitest'

import { actionSearchScopeHint } from '@/lib/groupActionLogs'

describe('actionSearchScopeHint', () => {
  it('is silent when the whole journal fits into the loaded page', () => {
    expect(actionSearchScopeHint(40, 100)).toBeNull()
  })

  it('warns that search covers only the loaded entries once the page is full', () => {
    expect(actionSearchScopeHint(100, 100)).toContain('100')
  })
})
