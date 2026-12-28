import { Archive, Bell, Info, Users } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useEffect, useState } from 'react'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { cn } from '@/lib/utils'
import type { TelegramLinkedUser } from '@/types'

interface TelegramRecipientsPanelProps {
  admins: TelegramLinkedUser[]
  notifyRecipientIds: number[]
  onNotifyRecipientIdsChange: (ids: number[]) => void
  onRecipientsAllChange: (all: boolean) => void
  /** Явный режим «всем привязанным администраторам». */
  recipientsAll: boolean
  chatIds: string[]
  onChatIdsChange: (ids: string[]) => void
  linkedUsersError?: string | null
  onRetryLinkedUsers?: () => void
}

function adminTelegramIdSet(admins: TelegramLinkedUser[]) {
  return new Set(admins.map((admin) => admin.telegram_id!).filter(Boolean))
}

export default function TelegramRecipientsPanel({
  admins,
  notifyRecipientIds,
  onNotifyRecipientIdsChange,
  onRecipientsAllChange,
  recipientsAll,
  chatIds,
  onChatIdsChange,
  linkedUsersError,
  onRetryLinkedUsers,
}: TelegramRecipientsPanelProps) {
  const linkedTelegramIds = adminTelegramIdSet(admins)
  const manualChatIds = chatIds.filter((item) => !linkedTelegramIds.has(item))
  const adminChatIds = chatIds.filter((item) => linkedTelegramIds.has(item))

  const toggleNotify = (admin: TelegramLinkedUser, checked: boolean) => {
    const next = checked
      ? [...new Set([...notifyRecipientIds, admin.id])]
      : notifyRecipientIds.filter((id) => id !== admin.id)
    onNotifyRecipientIdsChange(next)
  }

  const toggleBackup = (admin: TelegramLinkedUser, checked: boolean) => {
    const tgId = admin.telegram_id!
    const next = checked
      ? [...new Set([...chatIds, tgId])]
      : chatIds.filter((item) => item !== tgId)
    onChatIdsChange(next)
  }

  const selectAllNotify = () => onRecipientsAllChange(true)
  const selectAllBackup = () =>
    onChatIdsChange([...new Set([...admins.map((admin) => admin.telegram_id!), ...manualChatIds])])
  const clearNotify = () => {
    onRecipientsAllChange(false)
    onNotifyRecipientIdsChange([])
  }
  const clearBackup = () => onChatIdsChange(manualChatIds)
  const syncBackupFromNotify = () => {
    const selectedAdmins = recipientsAll
      ? admins
      : admins.filter((admin) => notifyRecipientIds.includes(admin.id))
    const fromNotify = selectedAdmins
      .map((admin) => admin.telegram_id!)
      .filter(Boolean)
    onChatIdsChange([...new Set([...fromNotify, ...manualChatIds])])
  }

  const setManualChatIds = (raw: string) => {
    const manual = raw
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean)
    onChatIdsChange([...new Set([...adminChatIds, ...manual])])
  }

  const manualValue = manualChatIds.join(', ')
  const [manualDraft, setManualDraft] = useState(manualValue)
  useEffect(() => {
    setManualDraft(manualValue)
  }, [manualValue])

  const commitManualDraft = () => {
    if (manualDraft === manualValue) return
    setManualChatIds(manualDraft)
  }

  const manualChatIdsBlock = (
    <div className="space-y-2 rounded-lg border border-dashed bg-background/40 p-3">
      <Label htmlFor="manual-chat-ids" className="text-xs font-medium">
        Группа или канал для бэкапов <span className="font-normal text-muted-foreground">(необязательно)</span>
      </Label>
      <Input
        id="manual-chat-ids"
        value={manualDraft}
        onChange={(e) => setManualDraft(e.target.value)}
        onBlur={commitManualDraft}
        onKeyDown={(event) => {
          if (event.key !== 'Enter') return
          event.preventDefault()
          commitManualDraft()
        }}
        placeholder="-1001234567890"
        className="h-9 w-full font-mono text-sm"
      />
      <p className="text-xs text-muted-foreground">
        Chat ID через запятую — применится после ухода из поля или Enter. Если архивы нужны в общий чат, а не в
        личку администратора.
      </p>
    </div>
  )

  if (admins.length === 0) {
    return (
      <div className="space-y-3 rounded-lg border bg-muted/20 p-4">
        <div className="flex items-center gap-2">
          <Users size={16} className="text-muted-foreground" />
          <p className="text-sm font-semibold">Получатели</p>
        </div>
        {linkedUsersError ? (
          <SettingsAlert variant="danger" title="Не удалось загрузить администраторов">
            <div className="space-y-2">
              <p>{linkedUsersError}</p>
              {onRetryLinkedUsers && (
                <Button type="button" variant="outline" size="sm" onClick={onRetryLinkedUsers}>
                  Повторить
                </Button>
              )}
            </div>
          </SettingsAlert>
        ) : (
          <SettingsAlert variant="warning" title="Нет администраторов с Telegram ID">
            Укажите Telegram ID в{' '}
            <Link to="/settings/users" className="font-medium text-primary underline-offset-4 hover:underline">
              Настройки → Пользователи панели
            </Link>{' '}
            для нужных администраторов.
          </SettingsAlert>
        )}
        {manualChatIdsBlock}
      </div>
    )
  }

  const linkedAdminIds = new Set(admins.map((admin) => admin.id))
  const notifyCount = notifyRecipientIds.filter((id) => linkedAdminIds.has(id)).length
  const staleNotifyCount = notifyRecipientIds.length - notifyCount
  const backupAdminCount = adminChatIds.length
  const backupTotalCount = chatIds.length

  return (
    <div className="space-y-4 rounded-lg border bg-muted/20 p-4">
      {linkedUsersError && (
        <SettingsAlert variant="warning" title="Не удалось обновить список администраторов">
          <div className="space-y-2">
            <p>{linkedUsersError} — показан последний загруженный список.</p>
            {onRetryLinkedUsers && (
              <Button type="button" variant="outline" size="sm" onClick={onRetryLinkedUsers}>
                Повторить
              </Button>
            )}
          </div>
        </SettingsAlert>
      )}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <Users size={16} className="text-muted-foreground" />
            <p className="text-sm font-semibold">Получатели</p>
          </div>
          <p className="text-xs text-muted-foreground">
            Отметьте, кто получает алерты и архивы бэкапов. Можно выбрать нескольких.
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {notifyCount > 0 && (
            <Badge variant="outline" className="gap-1">
              <Bell size={12} />
              {notifyCount}
            </Badge>
          )}
          {backupTotalCount > 0 && (
            <Badge variant="outline" className="gap-1">
              <Archive size={12} />
              {backupTotalCount}
            </Badge>
          )}
        </div>
      </div>

      <label htmlFor="notify-all-admins" className="flex cursor-pointer items-center gap-2 text-sm">
        <Checkbox
          id="notify-all-admins"
          checked={recipientsAll}
          onCheckedChange={(value) => onRecipientsAllChange(value === true)}
        />
        <span>Всем привязанным администраторам</span>
      </label>

      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" size="sm" onClick={selectAllNotify}>
          Всем — уведомления
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={selectAllBackup}>
          Все — бэкапы
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={syncBackupFromNotify}>
          Бэкапы как уведомления
        </Button>
        {(notifyRecipientIds.length > 0 || backupAdminCount > 0) && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="text-muted-foreground"
            onClick={() => {
              clearNotify()
              clearBackup()
            }}
          >
            Сбросить
          </Button>
        )}
      </div>

      {staleNotifyCount > 0 && (
        <SettingsAlert variant="warning" title="Выбранные получатели отвязаны от Telegram">
          <div className="space-y-2">
            <p>
              {staleNotifyCount} из {notifyRecipientIds.length} выбранных получателей больше не привязаны к Telegram и
              не получат уведомления. Сбросьте выбор или отметьте привязанных администраторов.
            </p>
            <Button type="button" variant="outline" size="sm" onClick={clearNotify}>
              Сбросить выбор
            </Button>
          </div>
        </SettingsAlert>
      )}

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {admins.map((admin) => {
          const notifyChecked = recipientsAll || notifyRecipientIds.includes(admin.id)
          const backupChecked = chatIds.includes(admin.telegram_id!)
          return (
            <div
              key={admin.id}
              className={cn(
                'rounded-lg border bg-background/60 p-3 transition-colors',
                (notifyChecked || backupChecked) && 'border-primary/30 bg-primary/5',
              )}
            >
              <div className="mb-3 min-w-0">
                <p className="truncate font-medium leading-snug">{admin.username}</p>
                <p className="font-mono text-xs text-muted-foreground">{admin.telegram_id}</p>
              </div>
              <div className="flex flex-col gap-2 sm:flex-row">
                <label
                  htmlFor={`notify-${admin.id}`}
                  className={cn(
                    'flex w-full cursor-pointer items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs transition-colors sm:min-w-[7.5rem] sm:flex-1',
                    notifyChecked
                      ? 'border-sky-500/40 bg-sky-500/10 text-foreground'
                      : 'border-transparent bg-muted/40 text-muted-foreground hover:bg-muted/60',
                  )}
                >
                  <Checkbox
                    id={`notify-${admin.id}`}
                    checked={notifyChecked}
                    disabled={recipientsAll}
                    onCheckedChange={(value) => toggleNotify(admin, value === true)}
                    className="h-3.5 w-3.5 rounded-[3px]"
                  />
                  <Bell size={13} className="shrink-0" />
                  <span>Уведомления</span>
                </label>
                <label
                  htmlFor={`backup-${admin.id}`}
                  className={cn(
                    'flex w-full cursor-pointer items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs transition-colors sm:min-w-[7.5rem] sm:flex-1',
                    backupChecked
                      ? 'border-emerald-500/40 bg-emerald-500/10 text-foreground'
                      : 'border-transparent bg-muted/40 text-muted-foreground hover:bg-muted/60',
                  )}
                >
                  <Checkbox
                    id={`backup-${admin.id}`}
                    checked={backupChecked}
                    onCheckedChange={(value) => toggleBackup(admin, value === true)}
                    className="h-3.5 w-3.5 rounded-[3px]"
                  />
                  <Archive size={13} className="shrink-0" />
                  <span>Бэкапы</span>
                </label>
              </div>
            </div>
          )
        })}
      </div>

      {manualChatIdsBlock}

      {notifyCount === 0 && recipientsAll && (
        <p className="flex items-start gap-1.5 rounded-md bg-sky-500/10 px-2.5 py-2 text-xs text-muted-foreground">
          <Info size={14} className="mt-0.5 shrink-0" />
          Получатели не выбраны — уведомления уходят всем привязанным администраторам (сейчас {admins.length}).
          Отметьте конкретных, чтобы ограничить рассылку.
        </p>
      )}
    </div>
  )
}
