import { useEffect, useRef, useState } from 'react'
import { Users } from 'lucide-react'
import DeleteImpact from './DeleteImpact'
import { previewUserDelete, type UserDeletePreview, ApiError } from '@/api/client'
import { bulkUsers } from '@/api/users'
import AppDialog from '@/components/shared/AppDialog'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useNotifications } from '@/context/NotificationContext'
import { parseTrafficLimitGb } from '@/lib/trafficLimit'
import { pluralRu } from '@/lib/plural'
import type { BulkUsersAction, BulkUsersRequest, BulkUsersResult, User } from '@/types'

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
  /** Абоненты, отмеченные галочками. */
  targets: Pick<User, 'id' | 'username'>[]
  onDone: () => void
}

export default function BulkUsersActionDialog({ open, onOpenChange, targets, onDone }: BulkUsersActionDialogProps) {
  const { error: notifyError, success } = useNotifications()
  const [action, setAction] = useState<BulkUsersAction>('extend')
  const [days, setDays] = useState('30')
  const [reason, setReason] = useState('')
  const [showReason, setShowReason] = useState(true)
  const [notifyTelegram, setNotifyTelegram] = useState(true)
  const [limitGb, setLimitGb] = useState('')
  const [chosen, setChosen] = useState(targets)
  const targetIds = chosen.map((u) => u.id)
  const [deletePhrase, setDeletePhrase] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [result, setResult] = useState<BulkUsersResult | null>(null)

  const wasOpen = useRef(false)
  useEffect(() => {
    if (open && !wasOpen.current) {
      setChosen(targets)
      setAction('extend')
      setDays('30')
      setDeletePhrase('')
      setResult(null)
      setSubmitting(false)
    }
    wasOpen.current = open
  }, [open, targets])

  const [preview, setPreview] = useState<{ key: string; plan?: UserDeletePreview } | null>(null)
  const key = open && !result && action === 'delete' ? targetIds.join(',') : ''
  const plan = preview?.key === key ? preview.plan : undefined
  useEffect(() => {
    let cancelled = false
    setPreview(null)
    setDeletePhrase('')
    if (key)
      void previewUserDelete(key.split(',').map(Number), 'bulk').then(
        (data) => {
          if (!cancelled) setPreview(data.mode === 'bulk-transfer-v2' && data.revision ? { key, plan: data } : { key })
        },
        () => {
          if (!cancelled) setPreview({ key })
        },
      )
    return () => {
      cancelled = true
    }
  }, [key])
  const badDays = action === 'extend' && (!/^[0-9]+$/.test(days) || Number(days) < 1 || Number(days) > 3650)
  const limitParse = parseTrafficLimitGb(limitGb)
  const limitInvalid = action === 'set_traffic_limit' && limitParse.kind === 'invalid'
  const deleteBlocked = action === 'delete' && (!plan || result !== null || deletePhrase.trim() !== DELETE_PHRASE)

  const buildRequest = (): BulkUsersRequest => {
    const base: BulkUsersRequest = { action, user_ids: targetIds }
    if (action === 'extend') base.days = Number(days)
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
      base.delete_revision = plan?.revision
      base.confirm_count = targetIds.length
      base.confirm_phrase = deletePhrase.trim()
    }
    return base
  }

  const handleSubmit = async () => {
    if (badDays || submitting || result || targetIds.length === 0 || limitInvalid || deleteBlocked) return
    setSubmitting(true)
    try {
      const res = await bulkUsers(buildRequest())
      setResult(res)
      if (res.succeeded > 0 || res.pending > 0) {
        if (res.succeeded > 0) success(`Выполнено: ${res.succeeded} из ${res.total}`)
        onDone()
      }
    } catch (err) {
      if (action === 'delete') {
        setPreview({ key })
        setDeletePhrase('')
      }
      notifyError(err instanceof ApiError ? err.message : 'Ошибка массовой операции')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <AppDialog
      className="ru-dialog"
      open={open}
      onOpenChange={(next) => { if (!submitting) onOpenChange(next) }}
      title="Массовые действия"
      description={`Абонентов в выборке: ${targetIds.length}`}
      icon={Users}
      size="lg"
    >
      <div className="space-y-4">
        <p className="max-h-24 overflow-y-auto rounded-lg border bg-muted/20 p-2 text-xs [overflow-wrap:anywhere]">
          {chosen.map((u) => u.username).join(', ')}
        </p>
        {!result && (
          <fieldset className="space-y-4 min-w-0" disabled={submitting}>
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
                  max={3650}
                  aria-invalid={badDays}
                  aria-describedby="bulk-days-note"
                  value={days}
                  onChange={(e) => setDays(e.target.value)}
                  className="h-9 w-32"
                />
                <p
                  id="bulk-days-note"
                  className={badDays ? 'text-xs text-destructive' : 'text-xs text-muted-foreground'}
                >
                  {badDays ? 'Введите целое число от 1 до 3650.' : 'Бессрочные абоненты останутся бессрочными.'}
                </p>
              </div>
            )}

            {action === 'suspend' && (
              <div className="space-y-2">
                <div className="space-y-1.5">
                  <Label htmlFor="bulkReason">Причина (необязательно)</Label>
                  <Input id="bulkReason" value={reason} onChange={(e) => setReason(e.target.value)} className="h-9" />
                </div>
                <label className="flex items-center gap-2 text-sm">
                  <Checkbox checked={showReason} onCheckedChange={(v) => setShowReason(v === true)} />
                  Показывать причину абоненту
                </label>
              </div>
            )}

            {(action === 'suspend' || action === 'resume') && (
              <label className="flex items-center gap-2 text-sm">
                <Checkbox checked={notifyTelegram} onCheckedChange={(v) => setNotifyTelegram(v === true)} />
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

            {action === 'delete' && (
              <div className="space-y-2">
                <p className="rounded-lg border border-destructive/30 bg-destructive/5 p-2 text-xs text-destructive">
                  Будут удалены учётные записи. Выбрано {targetIds.length}{' '}
                  {pluralRu(targetIds.length, ['абонент', 'абонента', 'абонентов'])}. Если у абонента нет плана
                  конфигов, все его профили перейдут вам заблокированными. Если план конфигов есть, панель в фоне
                  удалит профили из этого плана, а остальные передаст вам заблокированными. Если узел не подтвердит
                  блокировку, аккаунт останется у абонента.
                </p>
                {plan ? (
                  <DeleteImpact plan={plan} />
                ) : (
                  <p role="status">
                    {preview
                      ? 'Не удалось проверить профили перед удалением. Удаление недоступно. Выберите действие заново.'
                      : 'Проверяем профили перед удалением…'}
                  </p>
                )}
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
          </fieldset>
        )}{' '}
        {result && (
          <div className="rounded-lg border bg-muted/20 p-2 text-sm">
            <p>
              {action === 'delete'
                ? `Удалено аккаунтов: ${result.succeeded} · В фоновой очистке: ${result.pending}`
                : `Успешно: ${result.succeeded}`} · Ошибок: {result.failed.length}
            </p>
            {action === 'delete' && (
              <p>Передано вам заблокированных профилей от абонентов без плана конфигов: {result.transferred}</p>
            )}
            {result.notified > 0 && result.notify_task_id && (
              <p className="mt-1 text-xs text-muted-foreground">Telegram-уведомления отправляются в фоне</p>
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
        {result ? (
          <div className="flex flex-wrap justify-end gap-2">
            {!!result.failed.length && (
              <Button
                variant="outline"
                type="button"
                onClick={() => {
                  const failedIds = new Set(result.failed.map((f) => f.user_id))
                  setChosen(chosen.filter((u) => failedIds.has(u.id)))
                  setResult(null)
                  setDeletePhrase('')
                }}
              >
                Только с ошибками · {result.failed.length}
              </Button>
            )}
            <Button type="button" onClick={() => onOpenChange(false)}>
              Готово
            </Button>
          </div>
        ) : (
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={submitting}>
              Отмена
            </Button>
            <Button
              type="button"
              variant={action === 'delete' ? 'destructive' : 'default'}
              onClick={() => void handleSubmit()}
              disabled={submitting || badDays || targetIds.length === 0 || limitInvalid || deleteBlocked}
            >
              {submitting ? 'Выполнение…' : `${ACTIONS.find((a) => a.id === action)?.label}: ${targetIds.length}`}
            </Button>
          </div>
        )}
        {targetIds.length === 0 && <p className="text-xs text-muted-foreground">Отметьте абонентов галочками.</p>}
      </div>
    </AppDialog>
  )
}
