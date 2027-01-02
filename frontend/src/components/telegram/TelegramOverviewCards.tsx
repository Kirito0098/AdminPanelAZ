import { Link } from 'react-router-dom'
import { useAuth } from '@/context/AuthContext'
import type { TelegramSection, TelegramSettingsHook } from './useTelegramSettings'
interface TelegramOverviewCardsProps {
  tg: TelegramSettingsHook
  loading?: boolean
  onNavigate: (tab: TelegramSection) => void
}

export default function TelegramOverviewCards({
  tg,
  loading = false,
  onNavigate,
}: TelegramOverviewCardsProps) {
  const { user } = useAuth()
  const profileLinked = Boolean(user && tg.linkedAccounts.some((account) => account.id === user.id))

  if (!tg.settings) return null
  const metrics: Array<[TelegramSection, string, string, boolean]> = [
    [
      'bot',
      'Вход',
      tg.loginConfigured
        ? tg.settings.oidc_enabled
          ? 'OIDC'
          : 'Виджет'
        : tg.settings.auth_method === 'none'
          ? 'Выключен'
          : 'Настроить',
      tg.loginConfigured || !!(tg.settings.bot_token_set && tg.settings.auth_method === 'none'),
    ],
    ['miniapp', 'Mini App', tg.miniAppReady ? 'Настроено' : 'Настроить', tg.miniAppReady],
    [
      'interactive',
      'Команды',
      tg.interactiveEnabled ? (tg.commandsReady ? 'Включены' : 'Нет связи') : 'Выключены',
      tg.interactiveEnabled && tg.commandsReady,
    ],
    [
      'relay',
      'Связь',
      tg.relayError ? 'Ошибка' : tg.relayEnabled ? 'Через узел' : 'Напрямую',
      !!tg.settings.bot_token_set && !tg.relayError,
    ],
    [
      'notify',
      'Уведомления',
      tg.savedNotifyEnabled
        ? tg.hasNotifyRecipients
          ? tg.notifyEventsEnabled + ' из ' + (tg.adminNotify?.events.length ?? 0)
          : 'Нет получателей'
        : 'Выключены',
      tg.savedNotifyEnabled && tg.hasNotifyRecipients,
    ],
  ]
  return (
    <div className="tg-strip">
      {metrics.map(([id, title, value, ready]) => (
        <button disabled={loading} key={id} data-section={id} onClick={() => onNavigate(id)}>
          <span>{title}</span>
          <b data-ready={!!ready}>{value}</b>
        </button>
      ))}
      <Link to="/settings/personal">
        <span>Мой аккаунт ↗</span>
        <b data-ready={profileLinked}>{profileLinked ? 'Привязан' : 'Привязать'}</b>
      </Link>
    </div>
  )
}
