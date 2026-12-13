export interface NotifyRecipientSummary {
  hasRecipients: boolean
  usesAllAdmins: boolean
}

/**
 * Пустая настройка получателей на сервере означает «все привязанные администраторы»
 * (`telegram_recipients.filter_notify_recipients`). Панель не должна выдавать это за «никому».
 */
export function notifyRecipientsSummary(
  recipientIds: number[],
  allAdmins: boolean,
  linkedAdminCount: number,
): NotifyRecipientSummary {
  if (recipientIds.length > 0) return { hasRecipients: true, usesAllAdmins: false }
  if (allAdmins && linkedAdminCount > 0) return { hasRecipients: true, usesAllAdmins: true }
  return { hasRecipients: false, usesAllAdmins: false }
}
