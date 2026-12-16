import { describe, expect, it } from 'vitest'
import { notifyRecipientsSummary } from './notifyRecipients'

describe('notifyRecipientsSummary', () => {
  it('пустой список при привязанных админах означает «все»', () => {
    expect(notifyRecipientsSummary([], 2)).toEqual({ hasRecipients: true, usesAllAdmins: true })
  })

  it('пустой список без привязанных админов означает «никому»', () => {
    expect(notifyRecipientsSummary([], 0)).toEqual({ hasRecipients: false, usesAllAdmins: false })
  })

  it('явный список важнее семантики «все»', () => {
    expect(notifyRecipientsSummary([7], 2)).toEqual({ hasRecipients: true, usesAllAdmins: false })
  })
})
