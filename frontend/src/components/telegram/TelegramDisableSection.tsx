import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Power, Puzzle } from 'lucide-react'
import { ApiError, updateFeatureToggles } from '@/api/client'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import { SettingsDangerZone } from '@/components/settings/SettingsChrome'
import { Button } from '@/components/ui/button'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNotifications } from '@/context/NotificationContext'

export default function TelegramDisableSection() {
  const { isEnabled, refresh } = useFeatureModules()
  const { success, error: notifyError } = useNotifications()
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [disabling, setDisabling] = useState(false)

  if (!isEnabled('telegram')) {
    return null
  }

  const handleDisable = async () => {
    setDisabling(true)
    try {
      const result = await updateFeatureToggles({ telegram: false })
      await refresh()
      if (result.telegram_webhook_deleted === false) {
        notifyError(
          'Telegram отключён, но снять webhook не удалось — проверьте доступ к Bot API. Перезапустите панель для полного применения.',
        )
      } else {
        success('Telegram отключён. Перезапустите панель для полного применения.')
      }
      setConfirmOpen(false)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось отключить модуль')
    } finally {
      setDisabling(false)
    }
  }

  return (
    <>
      <SettingsDangerZone
        title="Отключить Telegram?"
        description="Если интеграция не нужна, можно выключить модуль — панель перестанет принимать сообщения от бота и открывать приложение в Telegram. Все настройки сохранятся, их можно включить снова позже."
      >
        <Button type="button" size="sm" variant="secondary" onClick={() => setConfirmOpen(true)}>
          <Power className="mr-1.5 h-4 w-4" />
          Отключить Telegram
        </Button>
        <Button type="button" size="sm" variant="outline" asChild>
          <Link to="/settings/modules">
            <Puzzle className="mr-1.5 h-4 w-4" />
            Все модули
          </Link>
        </Button>
      </SettingsDangerZone>

      <ConfirmDialog
        open={confirmOpen}
        onOpenChange={setConfirmOpen}
        title="Отключить интеграцию Telegram?"
        description="Бот перестанет отвечать на команды и присылать уведомления. Для полного применения может понадобиться перезапуск панели."
        confirmLabel="Отключить"
        destructive
        loading={disabling}
        onConfirm={() => void handleDisable()}
        alert={{
          variant: 'warning',
          title: 'После отключения',
          children: (
            <span>
              Перезапустите панель на странице{' '}
              <Link to="/settings/panel_ops" className="font-medium text-foreground underline underline-offset-4">
                Настройки → Перезапуск и пересборка
              </Link>
              . Раздел Telegram исчезнет из меню.
            </span>
          ),
        }}
      />
    </>
  )
}
