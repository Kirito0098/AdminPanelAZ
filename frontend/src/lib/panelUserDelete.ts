export const PANEL_USER_DELETE_CONFIG_WARNING =
  'VPN-конфиги пользователя на серверах (если есть) тоже будут удалены без возможности восстановления.'

export function panelUserDeleteResultMessage(
  serverMessage: string | null | undefined,
  username: string,
): string {
  const message = (serverMessage ?? '').trim()
  return message || `Пользователь «${username}» удалён`
}
