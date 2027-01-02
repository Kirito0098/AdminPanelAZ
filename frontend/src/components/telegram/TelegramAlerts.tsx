import { Link } from 'react-router-dom'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'
import type { TelegramSettingsHook } from './useTelegramSettings'

interface TelegramAlertsProps {
  tg: TelegramSettingsHook
}

export default function TelegramAlerts({ tg }: TelegramAlertsProps) {
  if (tg.loading) return null
  if (tg.loadError && !tg.settings) {
    return (
      <SettingsAlert variant="warning" title="Не удалось проверить состояние Telegram-уведомлений">
        {tg.loadError}
      </SettingsAlert>
    )
  }
  if (!tg.settings) return null

  return (
    <div className="space-y-3">
      {tg.linkedUsersError && (
        <SettingsAlert variant="warning" title="Не удалось загрузить список администраторов">
          <div className="space-y-2">
            <p>{tg.linkedUsersError} — состав получателей может быть неполным.</p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void tg.loadUsers()}
              disabled={tg.loading}
            >
              Повторить
            </Button>
          </div>
        </SettingsAlert>
      )}
      {!tg.settings.bot_token_set && (
        <SettingsAlert variant="warning" title="Сначала настройте бота">
          Укажите токен и имя бота на вкладке <strong>Бот и вход</strong> — без этого не заработают вход,
          приложение и команды.
        </SettingsAlert>
      )}

      {tg.interactiveEnabled && !tg.commandsConnected && tg.settings.bot_token_set && (
        <SettingsAlert variant="warning" title="Команды и связь не подключены">
          Вы включили ответы бота, но связь с панелью ещё не настроена. Нажмите «Подключить бота» на вкладке{' '}
          <strong>Команды и связь</strong> (нужен доступ к панели по HTTPS из интернета) или включите{' '}
          <strong>Связь через узел</strong>, если панель в РФ.
        </SettingsAlert>
      )}

      {tg.interactiveEnabled && tg.settings.bot_token_set && tg.relayError && (
        <SettingsAlert variant="danger" title="Связь с Telegram через узел не работает">
          {tg.relayError} — пока узел не ответит, бот не получит команды. Проверьте узлы на вкладке{' '}
          <strong>Связь через узел</strong>.
        </SettingsAlert>
      )}

      {tg.savedNotifyOnBackup && !tg.hasBackupRecipients && (
        <SettingsAlert variant="info" title="Укажите получателей бэкапов">
          Отправка архивов включена — выберите администраторов на вкладке <strong>Уведомления</strong>.
        </SettingsAlert>
      )}

      {tg.savedNotifyEnabled &&
        !tg.hasNotifyRecipients &&
        !tg.linkedUsersError &&
        tg.notifyRecipientIds.length > 0 &&
        tg.linkedAdmins.length > 0 && (
          <SettingsAlert variant="warning" title="Выбранные получатели отвязаны от Telegram">
            <div className="space-y-2">
              <p>
                Ни у одного из выбранных администраторов нет привязанного Telegram — уведомлять некого.
                Сбросьте выбор, чтобы слать всем привязанным администраторам.
              </p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => tg.selectAllNotifyRecipients()}
              >
                Сбросить выбор
              </Button>
            </div>
          </SettingsAlert>
        )}

      {tg.savedNotifyEnabled &&
        !tg.hasNotifyRecipients &&
        !tg.linkedUsersError &&
        !(tg.notifyRecipientIds.length > 0 && tg.linkedAdmins.length > 0) &&
        (tg.linkedAdmins.length === 0 ? (
          <SettingsAlert variant="info" title="Уведомления включены, но получателей нет">
            Ни у одного администратора не указан Telegram ID — уведомлять некого. Привяжите Telegram в{' '}
            <Link
              to="/settings/users"
              className="font-medium text-primary underline-offset-4 hover:underline"
            >
              Настройки → Пользователи панели
            </Link>{' '}
            или отправьте боту <code>/link</code>.
          </SettingsAlert>
        ) : (
          <SettingsAlert variant="info" title="Получатели не выбраны">
            Уведомления включены, но никому не отправляются. Отметьте получателей на вкладке{' '}
            <strong>Уведомления</strong> или включите «Всем привязанным администраторам».
          </SettingsAlert>
        ))}

      {!tg.savedNotifyEnabled && tg.notifyEventsEnabled > 0 && (
        <SettingsAlert variant="info" title="Уведомления сохранены, но выключены">
          Вы выбрали типы событий, но общий переключатель выключен. Включите его на вкладке{' '}
          <strong>Уведомления</strong>.
        </SettingsAlert>
      )}
    </div>
  )
}
