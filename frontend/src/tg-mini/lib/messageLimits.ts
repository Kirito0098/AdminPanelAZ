/**
 * Лимиты поля чата Mini App — зеркало `backend/app/services/user_messages.py`.
 * Сообщение абонента ограничено `MESSAGE_MAX_LEN`; ответ админа бэкенд
 * отправляет в Telegram с префиксом `REPLY_PREFIX`, поэтому в него влезает
 * на `len(REPLY_PREFIX) + 1` символов меньше. Менять вместе с бэкендом.
 */
export const MESSAGE_MAX_LEN = 4096
export const ADMIN_REPLY_PREFIX = 'Сообщение от администратора:'

export function feedMaxLength(ownDirection: 'in' | 'out'): number {
  if (ownDirection === 'out') return MESSAGE_MAX_LEN - ADMIN_REPLY_PREFIX.length - 1
  return MESSAGE_MAX_LEN
}
