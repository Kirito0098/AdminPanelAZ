export const PANEL_USER_DELETE_CONFIG_WARNING =
  'Его VPN-конфиги будут удалены на серверах без возможности восстановления. Если у него есть план, конфиги вне плана перейдут вам заблокированными.'

export function panelUserDeleteResultMessage(
  serverMessage: string | null | undefined,
  username: string,
): string {
  const message = (serverMessage ?? '').trim()
  return message || `Пользователь «${username}» удалён`
}
