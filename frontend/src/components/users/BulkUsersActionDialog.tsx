import { useEffect, useRef, useState } from 'react'
import { Users } from 'lucide-react'
import { ApiError } from '@/api/client'
import { bulkUsers } from '@/api/users'
import AppDialog from '@/components/shared/AppDialog'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useNotifications } from '@/context/NotificationContext'
import { parseTrafficLimitGb } from '@/lib/trafficLimit'
import type { BulkUsersAction, BulkUsersRequest, BulkUsersResult } from '@/types'

const ACTIONS: { id: BulkUsersAction; label: string; hint: string }[] = [
  { id: 'extend', label: 'Продлить доступ', hint: 'срок + N дней' },
  { id: 'suspend', label: 'Приостановить', hint: 'заблокировать конфиги' },
  { id: 'resume', label: 'Возобновить', hint: 'снять приостановку' },
  { id: 'set_traffic_limit', label: 'Задать лимит трафика', hint: 'общий на абонента' },
  { id: 'delete', label: 'Удалить', hint: 'необратимо' },
]

const DELETE_PHRASE = 'УДАЛИТЬ'

interface BulkUsersActionDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  userIds: number[]
  /** Абоненты отмечены галочками; false — это весь текущий фильтр, удалять его нельзя. */
  explicitSelection: boolean
  onDone: () => void
}

export default function BulkUsersActionDialog({
  open,
  onOpenChange,
  userIds,
  explicitSelection,
  onDone,
}: BulkUsersActionDialogProps) {
  const { error: notifyError, success } = useNotifications()
  const [action, setAction] = useState<BulkUsersAction>('extend')
  const [days, setDays] = useState('30')
  const [reason, setReason] = useState('')
  const [showReason, setShowReason] = useState(true)
  const [notifyTelegram, setNotifyTelegram] = useState(true)
  const [limitGb, setLimitGb] = useState('')
  const [targetIds, setTargetIds] = useState<number[]>(userIds)
  const [canDelete, setCanDelete] = useState(explicitSelection)
  const [deletePhrase, setDeletePhrase] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [result, setResult] = useState<BulkUsersResult | null>(null)

  const wasOpen = useRef(false)
  useEffect(() => {
    if (open && !wasOpen.current) {
      setTargetIds(userIds)
      setCanDelete(explicitSelection)
      setAction('extend')
      setDeletePhrase('')
      setResult(null)
      setSubmitting(false)
    }
    wasOpen.current = open
  }, [open, userIds, explicitSelection])

  const limitParse = parseTrafficLimitGb(limitGb)
  const limitInvalid = action === 'set_traffic_limit' && limitParse.kind === 'invalid'
  const deleteBlocked =
    action === 'delete' && (!canDelete || result !== null || deletePhrase.trim() !== DELETE_PHRASE)

  const buildRequest = (): BulkUsersRequest => {
    const base: BulkUsersRequest = { action, user_ids: targetIds }
    if (action === 'extend') base.days = Number.parseInt(days, 10) || 30
    if (action === 'suspend') {
      base.reason = reason.trim() || null
      base.show_reason = showReason
      base.notify_telegram = notifyTelegram
    }
    if (action === 'resume') base.notify_telegram = notifyTelegram
    if (action === 'set_traffic_limit') {
      base.traffic_limit_bytes = limitParse.kind === 'bytes' ? limitParse.bytes : null
    }
    if (action === 'delete') {
      base.confirm_count = targetIds.length
      base.confirm_phrase = deletePhrase.trim()
    }
    return base
  }

  const handleSubmit = async () => {
    if (targetIds.length === 0 || limitInvalid || deleteBlocked) return
    setSubmitting(true)
    try {
      const res = await bulkUsers(buildRequest())
      setResult(res)
      if (res.succeeded > 0) {
        success(`Выполнено: ${res.succeeded} из ${res.total}`)
        onDone()
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка массовой операции')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <AppDialog
      open={open}
      onOpenChange={onOpenChange}
      title="Массовые действия"
      description={`Абонентов в выборке: ${targetIds.length}`}
      icon={Users}
      size="lg"
    >
      <div className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor="bulkAction">Действие</Label>
          <select
            id="bulkAction"
            value={action}
            onChange={(e) => setAction(e.target.value as BulkUsersAction)}
            className="flex h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
          >
            {ACTIONS.map((a) => (
              <option key={a.id} value={a.id}>
                {a.label} — {a.hint}
              </option>
            ))}
          </select>
        </div>

        {action === 'extend' && (
          <div className="space-y-1.5">
            <Label htmlFor="bulkDays">Дней</Label>
            <Input
              id="bulkDays"
              type="number"
              min={1}
              value={days}
              onChange={(e) => setDays(e.target.value)}
              className="h-9 w-32"
            />
            <p className="text-xs text-muted-foreground">Бессрочные абоненты останутся бессрочными.</p>
          </div>
        )}

        {action === 'suspend' && (
          <div className="space-y-2">
            <div className="space-y-1.5">
              <Label htmlFor="bulkReason">Причина (необязательно)</Label>
              <Input
                id="bulkReason"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                className="h-9"
              />
            </div>
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={showReason} onCheckedChange={(v) => setShowReason(v === true)} />
              Показывать причину абоненту
            </label>
          </div>
        )}

        {(action === 'suspend' || action === 'resume') && (
          <label className="flex items-center gap-2 text-sm">
            <Checkbox
              checked={notifyTelegram}
              onCheckedChange={(v) => setNotifyTelegram(v === true)}
            />
            Уведомить в Telegram
          </label>
        )}

        {action === 'set_traffic_limit' && (
          <div className="space-y-1.5">
            <Label htmlFor="bulkLimit">Лимит, ГБ (пусто — снять)</Label>
            <Input
              id="bulkLimit"
              inputMode="decimal"
              value={limitGb}
              onChange={(e) => setLimitGb(e.target.value)}
              placeholder="100"
              className="h-9 w-32"
            />
            {limitInvalid && (
              <p className="text-xs text-destructive">
                Укажите положительное число ГБ, например 100. Пустое поле снимает лимит.
              </p>
            )}
          </div>
        )}

        {action === 'delete' && !canDelete && (
          <p className="rounded-lg border border-destructive/30 bg-destructive/5 p-2 text-xs text-destructive">
            Удалить весь фильтр нельзя. Закройте окно и отметьте нужных абонентов галочками.
          </p>
        )}
        {action === 'delete' && canDelete && (
          <div className="space-y-2">
            <p className="rounded-lg border border-destructive/30 bg-destructive/5 p-2 text-xs text-destructive">
              Удаление необратимо: {targetIds.length} абонент(ов) и их VPN-конфиги будут удалены.
            </p>
            <Label htmlFor="bulkDeletePhrase">Введите «{DELETE_PHRASE}» для подтверждения</Label>
            <Input
              id="bulkDeletePhrase"
              value={deletePhrase}
              onChange={(e) => setDeletePhrase(e.target.value)}
              autoComplete="off"
              className="h-9"
            />
          </div>
        )}

        {result && (
          <div className="rounded-lg border bg-muted/20 p-2 text-sm">
            <p>
              Успешно: {result.succeeded} · Ошибок: {result.failed.length}
            </p>
            {result.notified && result.notify_task_id && (
              <p className="mt-1 text-xs text-muted-foreground">
                Telegram-уведомления отправляются в фоне
              </p>
            )}
            {result.failed.length > 0 && (
              <ul className="mt-1 max-h-32 space-y-0.5 overflow-y-auto text-xs text-destructive">
                {result.failed.map((f) => (
                  <li key={f.user_id}>
                    {f.username || `#${f.user_id}`}: {f.error}
                  </li>
                ))}
              </ul>
            )}
            {result.warnings && result.warnings.length > 0 && (
              <ul className="mt-1 max-h-32 space-y-0.5 overflow-y-auto text-xs text-amber-600 dark:text-amber-400">
                {result.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            )}
          </div>
        )}

        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={submitting}>
            Отмена
          </Button>
          <Button
            type="button"
            variant={action === 'delete' ? 'destructive' : 'default'}
            onClick={() => void handleSubmit()}
            disabled={submitting || targetIds.length === 0 || limitInvalid || deleteBlocked}
          >
            {submitting ? 'Выполнение…' : action === 'delete' ? `Удалить: ${targetIds.length}` : 'Применить'}
          </Button>
        </div>
        {targetIds.length === 0 && (
          <p className="text-xs text-muted-foreground">
            Выберите абонентов или примените фильтр.
          </p>
        )}
      </div>
    </AppDialog>
  )
}