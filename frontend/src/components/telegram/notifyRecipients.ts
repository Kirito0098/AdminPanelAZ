export interface NotifyRecipientSummary {
  hasRecipients: boolean
  usesAllAdmins: boolean
}

/**
 * Пустая настройка получателей на сервере означает «все привязанные администраторы»
 * (`telegram_recipients.filter_notify_recipients`). Непустой список сервер хранит как есть
 * (в том числе ID после отвязки Telegram) и оставляет только пересечение с администраторами
 * с текущим Telegram ID. `linkedAdminIds === null` — список администраторов ещё не загружен
 * или недоступен, поэтому ориентируемся на непустой список, как сервер без фильтра.
 */
export function notifyRecipientsSummary(
  recipientIds: readonly number[],
  linkedAdminIds: readonly number[] | null,
  allAdmins = false,
): NotifyRecipientSummary {
  if (allAdmins) {
    const hasRecipients = linkedAdminIds === null || linkedAdminIds.length > 0
    return { hasRecipients, usesAllAdmins: hasRecipients }
  }
  if (linkedAdminIds === null) {
    return { hasRecipients: recipientIds.length > 0, usesAllAdmins: false }
  }
  const linked = new Set(linkedAdminIds)
  return {
    hasRecipients: recipientIds.some((id) => linked.has(id)),
    usesAllAdmins: false,
  }
}
