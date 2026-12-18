import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, getAdminNotifySettings } from '@/api/client'
import { startBulkNotify } from '@/api/users'
import AppDialog from '@/components/shared/AppDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNotifications } from '@/context/NotificationContext'
import type { User } from '@/types'

const MAX_LEN = 1000
const MAX_RECIPIENTS = 200
type NotifyScope = 'selected' | 'filter'

interface BulkUsersNotifyDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  users: User[]
  selectedIds: number[]
  onStarted: (taskId: string) => void
}

/** Текст и предпросмотр аудитории; отправка — фоновой задачей. */
export default function BulkUsersNotifyDialog({
  open,
  onOpenChange,
  users,
  selectedIds,
  onStarted,
}: BulkUsersNotifyDialogProps) {
  const { error: notifyError } = useNotifications()
  const { isEnabled } = useFeatureModules()
  const telegramEnabled = isEnabled('telegram')
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [botTokenSet, setBotTokenSet] = useState<boolean | null>(null)
  const [checkingBot, setCheckingBot] = useState(false)
  const [botCheckError, setBotCheckError] = useState<string | null>(null)
  // Область рассылки видна явно: без выбора запрещено молча брать весь фильтр.
  const [scope, setScope] = useState<NotifyScope>(selectedIds.length > 0 ? 'selected' : 'filter')

  const checkBot = useCallback(async () => {
    setBotCheckError(null)
    if (!telegramEnabled) {
      setBotTokenSet(null)
      setCheckingBot(false)
      return
    }
    setCheckingBot(true)
    try {
      const data = await getAdminNotifySettings()
      setBotTokenSet(data.bot_token_set)
    } catch (err) {
      setBotTokenSet(null)
      setBotCheckError(
        err instanceof ApiError ? err.message : 'Не удалось проверить настройки Telegram',
      )
    } finally {
      setCheckingBot(false)
    }
  }, [telegramEnabled])

  useEffect(() => {
    if (open) setScope(selectedIds.length > 0 ? 'selected' : 'filter')
  }, [open, selectedIds.length])

  useEffect(() => {
    if (open) void checkBot()
  }, [open, checkBot])

  const target = useMemo(
    () => (scope === 'selected' ? users.filter((u) => selectedIds.includes(u.id)) : users),
    [users, selectedIds, scope],
  )
  const recipients = useMemo(
    () => target.filter((u) => (u.telegram_id ?? '').trim()),
    [target],
  )
  const withoutTelegram = target.length - recipients.length
  const overLimit = recipients.length > MAX_RECIPIENTS
  const recipientsPreview = recipients.slice(0, 5).map((u) => u.username)
  const recipientsRest = recipients.length - recipientsPreview.length
  const botReady = telegramEnabled && !checkingBot && !botCheckError && botTokenSet === true
  const canSubmit =
    Boolean(text.trim()) && recipients.length > 0 && !overLimit && botReady && !busy

  const handleSubmit = async () => {
    const value = text.trim()
    if (!value || !canSubmit) return
    setBusy(true)
    try {
      const { task_id } = await startBulkNotify({
        user_ids: recipients.map((u) => u.id),
        text: value,
      })
      setText('')
      onOpenChange(false)
      onStarted(task_id)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось запустить рассылку')
    } finally {
      setBusy(false)
    }
  }

  return (
    <AppDialog
      open={open}
      onOpenChange={onOpenChange}
      title="Уведомить в Telegram"
      description="Сообщение получат только абоненты с привязанным Telegram"
      size="lg"
    >
      <div className="space-y-4">
        <div className="space-y-2 rounded-lg border bg-muted/30 p-3 text-sm">
          <Label>Кому</Label>
          <label className="flex items-center gap-2">
            <input
              type="radio"
              name="bulk-notify-scope"
              className="h-4 w-4"
              disabled={selectedIds.length === 0}
              checked={scope === 'selected'}
              onChange={() => setScope('selected')}
            />
            <span>Выбранные ({selectedIds.length})</span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="radio"
              name="bulk-notify-scope"
              className="h-4 w-4"
              checked={scope === 'filter'}
              onChange={() => setScope('filter')}
            />
            <span>Всем в фильтре ({users.length})</span>
          </label>
          <p className="text-xs text-muted-foreground">
            Получатели:{' '}
            {recipientsPreview.length > 0
              ? `${recipientsPreview.join(', ')}${recipientsRest > 0 ? ` и ещё ${recipientsRest}` : ''}`
              : target.length > 0
                ? 'в выбранной области нет абонентов с Telegram'
                : 'никого — выберите другую область'}
          </p>
          <p className="text-xs text-muted-foreground">
            С Telegram: <strong>{recipients.length}</strong> · без Telegram:{' '}
            <strong>{withoutTelegram}</strong>
          </p>
          {overLimit && (
            <p role="alert" className="text-xs font-medium text-destructive">
              За один раз можно уведомить не более {MAX_RECIPIENTS} получателей с Telegram — сузьте
              выбор (сейчас {recipients.length}).
            </p>
          )}
        </div>
        {!telegramEnabled && (
          <SettingsAlert variant="warning" title="Модуль Telegram выключен">
            Включите модуль <strong>Telegram</strong> в{' '}
            <Link
              to="/settings/modules"
              className="font-medium text-primary underline-offset-4 hover:underline"
            >
              Настройки → Модули
            </Link>
            , чтобы отправлять рассылки.
          </SettingsAlert>
        )}
        {telegramEnabled && checkingBot && (
          <p className="text-xs text-muted-foreground">Проверка настроек Telegram…</p>
        )}
        {telegramEnabled && botCheckError && (
          <SettingsAlert variant="warning" title="Не удалось проверить настройки Telegram">
            <div className="space-y-2">
              <p>{botCheckError}</p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void checkBot()}
              >
                Повторить
              </Button>
            </div>
          </SettingsAlert>
        )}
        {telegramEnabled && !checkingBot && !botCheckError && botTokenSet === false && (
          <SettingsAlert variant="warning" title="Telegram-бот не настроен">
            Укажите токен бота на вкладке{' '}
            <Link
              to="/telegram?tab=bot"
              className="font-medium text-primary underline-offset-4 hover:underline"
            >
              Бот и авторизация
            </Link>
            .
          </SettingsAlert>
        )}
        <div className="space-y-1.5">
          <label htmlFor="bulk-notify-text" className="text-sm font-medium">
            Текст сообщения
          </label>
          <textarea
            id="bulk-notify-text"
            value={text}
            onChange={(e) => setText(e.target.value.slice(0, MAX_LEN))}
            rows={6}
            maxLength={MAX_LEN}
            className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
            placeholder="Например: завтра с 03:00 до 04:00 возможны перебои…"
          />
          <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
            <span>Получатель увидит подпись «📢 Уведомление от администратора» и ниже ваш текст</span>
            <span>
              {text.length} / {MAX_LEN}
            </span>
          </div>
        </div>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
            Отмена
          </Button>
          <Button type="button" onClick={() => void handleSubmit()} disabled={!canSubmit}>
            {busy ? 'Запуск…' : 'Отправить'}
          </Button>
        </div>
      </div>
    </AppDialog>
  )
}
