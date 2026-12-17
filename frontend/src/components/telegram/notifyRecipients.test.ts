import { describe, expect, it } from 'vitest'
import { notifyRecipientsSummary } from './notifyRecipients'

describe('notifyRecipientsSummary', () => {
  it('явный режим «всем» при привязанных админах', () => {
    expect(notifyRecipientsSummary([], [1, 2], true)).toEqual({
      hasRecipients: true,
      usesAllAdmins: true,
    })
  })

  it('«всем» без привязанных админов означает «никому»', () => {
    expect(notifyRecipientsSummary([], [], true)).toEqual({
      hasRecipients: false,
      usesAllAdmins: false,
    })
  })

  it('пустой список без режима «всем» означает «никому»', () => {
    expect(notifyRecipientsSummary([], [1, 2], false)).toEqual({
      hasRecipients: false,
      usesAllAdmins: false,
    })
  })

  it('явный список важнее семантики «все»', () => {
    expect(notifyRecipientsSummary([7], [7, 2], false)).toEqual({
      hasRecipients: true,
      usesAllAdmins: false,
    })
  })

  it('не считает получателями устаревшие ID отвязанных администраторов', () => {
    expect(notifyRecipientsSummary([99], [1, 2], false)).toEqual({
      hasRecipients: false,
      usesAllAdmins: false,
    })
  })

  it('считает получателями только пересечение с привязанными администраторами', () => {
    expect(notifyRecipientsSummary([7, 99], [7, 2], false)).toEqual({
      hasRecipients: true,
      usesAllAdmins: false,
    })
  })

  it('при недоступном списке администраторов опирается на непустой список получателей', () => {
    expect(notifyRecipientsSummary([99], null, false)).toEqual({
      hasRecipients: true,
      usesAllAdmins: false,
    })
    expect(notifyRecipientsSummary([], null, true)).toEqual({
      hasRecipients: true,
      usesAllAdmins: true,
    })
  })
})
