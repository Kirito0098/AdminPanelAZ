import { describe, expect, it } from 'vitest'
import { notifyRecipientsSummary } from './notifyRecipients'

describe('notifyRecipientsSummary', () => {
  it('пустой список при привязанных админах означает «все»', () => {
    expect(notifyRecipientsSummary([], [1, 2])).toEqual({ hasRecipients: true, usesAllAdmins: true })
  })

  it('пустой список без привязанных админов означает «никому»', () => {
    expect(notifyRecipientsSummary([], [])).toEqual({ hasRecipients: false, usesAllAdmins: false })
  })

  it('явный список важнее семантики «все»', () => {
    expect(notifyRecipientsSummary([7], [7, 2])).toEqual({ hasRecipients: true, usesAllAdmins: false })
  })

  it('не считает получателями устаревшие ID отвязанных администраторов', () => {
    expect(notifyRecipientsSummary([99], [1, 2])).toEqual({
      hasRecipients: false,
      usesAllAdmins: false,
    })
  })

  it('считает получателями только пересечение с привязанными администраторами', () => {
    expect(notifyRecipientsSummary([7, 99], [7, 2])).toEqual({
      hasRecipients: true,
      usesAllAdmins: false,
    })
  })

  it('при недоступном списке администраторов опирается на непустой список получателей', () => {
    expect(notifyRecipientsSummary([99], null)).toEqual({
      hasRecipients: true,
      usesAllAdmins: false,
    })
    expect(notifyRecipientsSummary([], null)).toEqual({
      hasRecipients: true,
      usesAllAdmins: true,
    })
  })
})
