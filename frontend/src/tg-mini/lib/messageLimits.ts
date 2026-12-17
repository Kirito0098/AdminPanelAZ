/** Лимиты поля чата Mini App из `GET /me/messages/limits`. */
export interface MessageLimits {
  message_max_len: number
  admin_reply_prefix: string
  admin_reply_max_len: number
}

/** Запасные значения для старого бэкенда без `/me/messages/limits`. */
export const MESSAGE_MAX_LEN = 4096
export const ADMIN_REPLY_PREFIX = 'Сообщение от администратора:'

export function feedMaxLength(ownDirection: 'in' | 'out', limits?: MessageLimits): number {
  if (ownDirection === 'out') {
    return limits?.admin_reply_max_len ?? MESSAGE_MAX_LEN - ADMIN_REPLY_PREFIX.length - 1
  }
  return limits?.message_max_len ?? MESSAGE_MAX_LEN
}
