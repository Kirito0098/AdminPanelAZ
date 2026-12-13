import { describe, expect, it } from 'vitest'
import { notifyRecipientsSummary } from './notifyRecipients'

describe('notifyRecipientsSummary', () => {
  it('пустой список при серверной семантике «все» и привязанных админах имеет получателей', () => {
    expect(notifyRecipientsSummary([], true, 2)).toEqual({ hasRecipients: true, usesAllAdmins: true })
  })

  it('пустой список без привязанных админов означает «никому»', () => {
    expect(notifyRecipientsSummary([], true, 0)).toEqual({ hasRecipients: false, usesAllAdmins: false })
  })

  it('явный список важнее флага «все»', () => {
    expect(notifyRecipientsSummary([7], true, 2)).toEqual({ hasRecipients: true, usesAllAdmins: false })
  })

  it('явный пустой список без флага «все» не имеет получателей', () => {
    expect(notifyRecipientsSummary([], false, 2)).toEqual({ hasRecipients: false, usesAllAdmins: false })
  })
})
