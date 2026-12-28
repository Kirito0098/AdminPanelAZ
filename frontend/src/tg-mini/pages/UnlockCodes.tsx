import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { ApiError } from '@/api/client'
import MiniPageHeader from '@/tg-mini/components/MiniPageHeader'
import MiniConfirmDialog from '@/tg-mini/components/MiniConfirmDialog'
import MiniLoadError from '@/tg-mini/components/MiniLoadError'
import { createUnlockCode, getUnlockCodes, revokeUnlockCode, type UnlockCodeProtocol } from '@/api/unlockCodes'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import { copyText } from '@/lib/clipboard'
import { endOfDayIso, formatDateTime } from '@/lib/datetime'
import {
  isUnlockCodeExhausted,
  unlockCodeRedeemedCount,
  unlockCodeStatusLabel,
} from '@/lib/unlockCodeStatus'
import { cn } from '@/lib/utils'
import { unlockCodesSubtitle } from '@/tg-mini/lib/subtitles'
import { protocolLabel } from '@/lib/vpnTypes'
import { featureEnabledProtocols } from '@/tg-mini/lib/vpnVisibility'
import { ProtocolBadge } from '@/components/ui/protocol-badge'
import type { UnlockCodeRecord } from '@/types'
import { Ban, CalendarClock, Copy, KeyRound, Loader2, RefreshCw, ShieldCheck, Trash2, Users } from 'lucide-react'

const UNLOCK_CODES_PAGE_SIZE = 50
const UNLOCK_CODES_MAX_LIMIT = 500

/** Человеческие подписи режима выдачи вместо сырых single/multi. */
const UNLOCK_MODE_LABELS: Record<string, string> = {
  single: 'одноразовый',
  multi: 'многоразовый',
}

function unlockModeLabel(mode: string): string {
  return UNLOCK_MODE_LABELS[mode] ?? mode
}

type Feedback = { tone: 'success' | 'error' | 'info'; text: string }

function UnlockCodesSkeleton() {
  return (
    <div className="tg-mini-dashboard space-y-4" role="status" aria-busy="true" aria-label="Загрузка ключей продления">
      <div className="tg-mini-skeleton" style={{ height: '2.5rem' }} />
      <div className="tg-mini-skeleton tg-mini-skeleton-section" />
      <div className="tg-mini-skeleton tg-mini-skeleton-section" />
    </div>
  )
}

function FeedbackBanner({ feedback }: { feedback: Feedback }) {
  return (
    <div
      className={cn(
        'tg-mini-feedback',
        feedback.tone === 'success' && 'is-success',
        feedback.tone === 'error' && 'is-error',
        feedback.tone === 'info' && 'is-info',
      )}
      role="status"
    >
      {feedback.tone === 'error' ? <Ban size={18} className="shrink-0" aria-hidden /> : <ShieldCheck size={18} className="shrink-0 opacity-80" aria-hidden />}
      <p className="text-sm leading-snug">{feedback.text}</p>
    </div>
  )
}

export default function UnlockCodes() {
  const { features } = useTgAuth()
  const [codes, setCodes] = useState<UnlockCodeRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [revokingId, setRevokingId] = useState<number | null>(null)
  const [revokeTarget, setRevokeTarget] = useState<UnlockCodeRecord | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<Feedback | null>(null)
  const [createdCode, setCreatedCode] = useState<UnlockCodeRecord | null>(null)
  const [grantDays, setGrantDays] = useState('30')
  const [mode, setMode] = useState<'single' | 'multi'>('single')
  const [maxRedemptions, setMaxRedemptions] = useState('10')
  const [codeExpiresAt, setCodeExpiresAt] = useState('')
  const [selectedProtocols, setSelectedProtocols] = useState<UnlockCodeProtocol[]>([])
  const [allowedClientsRaw, setAllowedClientsRaw] = useState('')
  const [visibleLimit, setVisibleLimit] = useState(UNLOCK_CODES_PAGE_SIZE)
  const [hasMore, setHasMore] = useState(false)
  const loadedOnceRef = useRef(false)

  const availableProtocols = useMemo(() => featureEnabledProtocols(features), [features])

  useEffect(() => {
    setSelectedProtocols((prev) => {
      const nextProtocols = prev.filter((protocol) => availableProtocols.includes(protocol))
      if (nextProtocols.length > 0) return nextProtocols
      return availableProtocols.length > 0 ? availableProtocols.slice(0, 1) : []
    })
  }, [availableProtocols])

  const load = useCallback(
    async (options?: { silent?: boolean }) => {
      const silent = options?.silent ?? false
      if (silent) {
        setRefreshing(true)
      } else {
        setLoading(true)
      }
      setError(null)
      try {
        const rows = await getUnlockCodes({ limit: visibleLimit })
        setCodes(rows)
        setHasMore(rows.length >= visibleLimit)
      } catch (err) {
        setError(err instanceof ApiError ? err.message : 'Ошибка загрузки ключей продления')
      } finally {
        setLoading(false)
        setRefreshing(false)
      }
    },
    [visibleLimit],
  )

  useEffect(() => {
    void load({ silent: loadedOnceRef.current })
    loadedOnceRef.current = true
  }, [load])

  const toggleProtocol = (protocol: UnlockCodeProtocol) => {
    setSelectedProtocols((prev) => {
      if (prev.includes(protocol)) {
        return prev.filter((item) => item !== protocol)
      }
      return [...prev, protocol]
    })
  }

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    const parsedGrantDays = Number.parseInt(grantDays, 10)
    if (!Number.isFinite(parsedGrantDays) || parsedGrantDays < 1 || parsedGrantDays > 3650) {
      setFeedback({ tone: 'error', text: 'Срок должен быть от 1 до 3650 дней' })
      return
    }
    if (selectedProtocols.length === 0) {
      setFeedback({ tone: 'error', text: 'Выберите хотя бы один протокол' })
      return
    }
    const parsedMaxRedemptions = Number.parseInt(maxRedemptions, 10)
    if (mode === 'multi' && (!Number.isFinite(parsedMaxRedemptions) || parsedMaxRedemptions < 1)) {
      setFeedback({ tone: 'error', text: 'Укажите корректное число активаций' })
      return
    }

    setSaving(true)
    setFeedback(null)
    try {
      const allowed_client_names = allowedClientsRaw
        .split(/[,;\n]+/)
        .map((item) => item.trim())
        .filter(Boolean)
      const created = await createUnlockCode({
        grant_days: parsedGrantDays,
        protocols: selectedProtocols,
        mode,
        max_redemptions: mode === 'single' ? 1 : parsedMaxRedemptions,
        code_expires_at: endOfDayIso(codeExpiresAt),
        allowed_client_names,
      })
      setCreatedCode(created)
      setAllowedClientsRaw('')
      window.Telegram?.WebApp.HapticFeedback?.notificationOccurred('success')
      setFeedback({ tone: 'success', text: 'Ключ продления создан' })
      await load({ silent: true })
    } catch (err) {
      setFeedback({ tone: 'error', text: err instanceof ApiError ? err.message : 'Не удалось создать ключ' })
    } finally {
      setSaving(false)
    }
  }

  const copyCreatedCode = async () => {
    if (!createdCode) return
    try {
      if (!(await copyText(createdCode.code))) throw new Error('copy')
      window.Telegram?.WebApp.HapticFeedback?.notificationOccurred('success')
      setFeedback({ tone: 'success', text: 'Ключ скопирован' })
    } catch {
      setFeedback({ tone: 'error', text: 'Не удалось скопировать ключ' })
    }
  }

  const confirmRevoke = async (code: UnlockCodeRecord): Promise<boolean> => {
    setRevokingId(code.id)
    setFeedback(null)
    try {
      await revokeUnlockCode(code.id)
      window.Telegram?.WebApp.HapticFeedback?.notificationOccurred('success')
      setFeedback({ tone: 'info', text: `Ключ «${code.code}» отозван` })
      await load({ silent: true })
      return true
    } catch (err) {
      setFeedback({ tone: 'error', text: err instanceof ApiError ? err.message : 'Не удалось отозвать ключ' })
      return false
    } finally {
      setRevokingId(null)
    }
  }

  if (loading && codes.length === 0) {
    return <UnlockCodesSkeleton />
  }

  return (
    <div className="tg-mini-dashboard space-y-4">
      <MiniPageHeader
        title="Ключи продления"
        subtitle={unlockCodesSubtitle(codes.length)}
        onRefresh={() => void load({ silent: true })}
        refreshing={refreshing}
      />

      {error && <MiniLoadError error={error} onRetry={() => void load()} retrying={loading} />}

      {feedback && <FeedbackBanner feedback={feedback} />}

      <Card>
        <CardContent className="space-y-4 p-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="text-sm font-semibold">Новый ключ продления</p>
              <p className="text-xs text-muted-foreground">
                Выберите срок, протоколы и режим выдачи для клиента.
              </p>
            </div>
            <Badge variant="secondary" className="shrink-0">
              {unlockCodesSubtitle(codes.length)}
            </Badge>
          </div>

          {createdCode && (
            <div className="space-y-3 rounded-xl border bg-muted/20 p-3">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs text-muted-foreground">Сгенерированный ключ</p>
                  <p className="break-all font-mono text-lg font-semibold">{createdCode.code}</p>
                </div>
                <Button type="button" variant="outline" size="sm" className="gap-1.5" onClick={() => void copyCreatedCode()}>
                  <Copy size={14} aria-hidden />
                  Копировать
                </Button>
              </div>
              <div className="flex flex-wrap gap-2">
                <Badge variant="outline">{createdCode.grant_days} дн.</Badge>
                <Badge variant="outline">{unlockModeLabel(createdCode.mode)}</Badge>
                <Badge variant="outline">Активаций: {createdCode.max_redemptions}</Badge>
                <Badge variant="outline">Истекает: {formatDateTime(createdCode.code_expires_at)}</Badge>
                {createdCode.protocols.map((protocol) => (
                  <ProtocolBadge key={protocol} protocol={protocol as UnlockCodeProtocol} />
                ))}
              </div>
            </div>
          )}

          <form className="space-y-4" onSubmit={(event) => void handleSubmit(event)}>
            <div className="grid grid-cols-1 gap-3 min-[380px]:grid-cols-2">
              <div className="space-y-2">
                <Label htmlFor="grant-days">Срок, дни</Label>
                <Input
                  id="grant-days"
                  type="number"
                  min={1}
                  max={3650}
                  value={grantDays}
                  onChange={(event) => setGrantDays(event.target.value)}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="code-expires">Срок жизни</Label>
                <Input
                  id="code-expires"
                  type="date"
                  value={codeExpiresAt}
                  onChange={(event) => setCodeExpiresAt(event.target.value)}
                />
              </div>
            </div>

            <div className="space-y-2">
              <Label>Режим</Label>
              <div className="grid grid-cols-2 gap-2">
                <Button
                  type="button"
                  variant={mode === 'single' ? 'default' : 'outline'}
                  onClick={() => {
                    setMode('single')
                    setMaxRedemptions('1')
                  }}
                >
                  Один клиент
                </Button>
                <Button
                  type="button"
                  variant={mode === 'multi' ? 'default' : 'outline'}
                  onClick={() => {
                    setMode('multi')
                    if (maxRedemptions === '1') setMaxRedemptions('10')
                  }}
                >
                  Несколько
                </Button>
              </div>
            </div>

            {mode === 'multi' && (
              <div className="space-y-2">
                <Label htmlFor="max-redemptions">Макс. активаций</Label>
                <Input
                  id="max-redemptions"
                  type="number"
                  min={1}
                  max={1000}
                  value={maxRedemptions}
                  onChange={(event) => setMaxRedemptions(event.target.value)}
                />
              </div>
            )}

            <div className="space-y-2">
              <div className="flex items-center justify-between gap-3">
                <Label>Протоколы</Label>
                <span className="text-xs text-muted-foreground">{selectedProtocols.length} выбрано</span>
              </div>
              {availableProtocols.length === 0 ? (
                <div className="tg-mini-empty-inline">
                  <CalendarClock size={16} className="text-muted-foreground" aria-hidden />
                  <p className="text-sm text-muted-foreground">Нет доступных протоколов для создания кода</p>
                </div>
              ) : (
                <div className="grid gap-2 sm:grid-cols-3">
                  {availableProtocols.map((protocol) => {
                    const checked = selectedProtocols.includes(protocol)
                    return (
                      <button
                        key={protocol}
                        type="button"
                        onClick={() => toggleProtocol(protocol)}
                        className={cn(
                          'rounded-lg border px-3 py-2 text-left text-sm transition-colors',
                          checked ? 'border-primary bg-primary/10 text-primary' : 'hover:bg-muted/50',
                        )}
                      >
                        <span className="block font-medium">{protocolLabel(protocol)}</span>
                        <span className="text-xs text-muted-foreground">{checked ? 'Выбран' : 'Не выбран'}</span>
                      </button>
                    )
                  })}
                </div>
              )}
            </div>

            <div className="space-y-2">
              <Label htmlFor="allowed-clients">Клиенты (опционально)</Label>
              <Input
                id="allowed-clients"
                value={allowedClientsRaw}
                onChange={(event) => setAllowedClientsRaw(event.target.value)}
                placeholder="alice, bob — пусто = любой"
                autoComplete="off"
              />
              <p className="text-xs text-muted-foreground">Имена через запятую. Пусто — любой клиент.</p>
            </div>

            <div className="flex flex-wrap gap-2">
              <Button type="submit" className="gap-1.5" disabled={saving || availableProtocols.length === 0}>
                {saving ? <Loader2 size={16} className="animate-spin" aria-hidden /> : <KeyRound size={16} aria-hidden />}
                Создать
              </Button>
              <Button type="button" variant="outline" className="gap-1.5" onClick={() => void load({ silent: true })} disabled={refreshing}>
                <RefreshCw size={16} aria-hidden />
                Обновить список
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardContent className="space-y-3 p-4">
          <div className="flex items-center justify-between gap-3">
            <div className="min-w-0">
              <p className="text-sm font-semibold">Недавние ключи</p>
              <p className="text-xs text-muted-foreground">Показаны последние созданные ключи продления</p>
            </div>
            <Badge variant="outline" className="shrink-0 gap-1.5">
              <Users size={12} aria-hidden />
              {codes.length}
            </Badge>
          </div>

          {!error && codes.length === 0 ? (
            <div className="tg-mini-filter-empty">
              <KeyRound size={22} className="text-muted-foreground" aria-hidden />
              <p className="text-sm font-medium">Пока нет ключей продления</p>
              <p className="text-xs text-muted-foreground">Создайте первый ключ в форме выше</p>
            </div>
          ) : (
            <div className="space-y-2">
              {codes.map((code) => {
                const revoked = Boolean(code.revoked_at)
                const redeemed = unlockCodeRedeemedCount(code)
                const exhausted = isUnlockCodeExhausted(code)
                const statusLabel = unlockCodeStatusLabel(code)
                const redemptions = code.redemptions ?? []
                return (
                  <div
                    key={code.id}
                    className={cn(
                      'flex flex-col gap-3 rounded-xl border bg-card/60 p-3 sm:flex-row sm:items-start sm:justify-between',
                      exhausted && !revoked && 'border-amber-500/30 bg-amber-500/5',
                      revoked && 'opacity-70',
                    )}
                  >
                    <div className="min-w-0 space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <p className="break-all font-mono text-sm font-semibold">{code.code}</p>
                        <Badge variant={code.mode === 'multi' ? 'default' : 'secondary'}>{unlockModeLabel(code.mode)}</Badge>
                        {statusLabel === 'Отозван' && <Badge variant="destructive">Отозван</Badge>}
                        {statusLabel === 'Активирован' && <Badge variant="success">Активирован</Badge>}
                        {statusLabel === 'Исчерпан' && <Badge variant="warning">Исчерпан</Badge>}
                        {statusLabel === 'Частично' && <Badge variant="outline">Частично</Badge>}
                      </div>
                      <p className="text-xs text-muted-foreground">
                        {code.grant_days} дн. · активаций {redeemed} / {code.max_redemptions}
                      </p>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-xs text-muted-foreground">Протоколы:</span>
                        {code.protocols.length > 0 ? (
                          code.protocols.map((protocol) => (
                            <ProtocolBadge key={protocol} protocol={protocol} />
                          ))
                        ) : (
                          <span className="text-xs text-muted-foreground">—</span>
                        )}
                      </div>
                      <p className="text-xs text-muted-foreground">
                        Создан: {formatDateTime(code.created_at)} · Истекает:{' '}
                        {formatDateTime(code.code_expires_at)}
                      </p>
                      <p className="text-xs text-muted-foreground">
                        {code.target_user_id
                          ? `Абонент: ${code.target_user_name ?? code.target_user_id}`
                          : `Клиенты: ${
                              (code.allowed_client_names?.length ?? 0) > 0
                                ? code.allowed_client_names!.join(', ')
                                : 'любой'
                            }`}
                      </p>
                      {redemptions.length > 0 && (
                        <div className="space-y-1 pt-1">
                          <p className="text-xs font-medium text-foreground">Активации</p>
                          {redemptions.map((item) => (
                            <p key={item.id} className="text-xs text-muted-foreground">
                              {item.client_name}
                              {item.node_name ? ` · ${item.node_name}` : ''}
                              {item.redeemed_at ? ` · ${formatDateTime(item.redeemed_at)}` : ''}
                            </p>
                          ))}
                        </div>
                      )}
                      {code.revoked_at && (
                        <p className="text-xs text-muted-foreground">Отозван: {formatDateTime(code.revoked_at)}</p>
                      )}
                    </div>
                    <div className="flex shrink-0 gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="gap-1.5"
                        disabled={revoked || revokingId === code.id}
                        onClick={() => setRevokeTarget(code)}
                      >
                        {revokingId === code.id ? <Loader2 size={14} className="animate-spin" /> : <Trash2 size={14} />}
                        Отозвать
                      </Button>
                    </div>
                  </div>
                )
              })}
              {hasMore && (
                <Button
                  type="button"
                  variant="outline"
                  className="w-full"
                  disabled={visibleLimit >= UNLOCK_CODES_MAX_LIMIT}
                  onClick={() =>
                    setVisibleLimit((current) =>
                      Math.min(current + UNLOCK_CODES_PAGE_SIZE, UNLOCK_CODES_MAX_LIMIT),
                    )
                  }
                >
                  Показать ещё
                </Button>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      <MiniConfirmDialog
        open={revokeTarget != null}
        title="Отозвать ключ?"
        description={
          revokeTarget
            ? `Ключ «${revokeTarget.code}» перестанет работать — продлить по нему доступ будет нельзя.`
            : ''
        }
        confirmLabel="Отозвать ключ"
        busy={revokingId != null}
        onConfirm={async () => {
          const target = revokeTarget
          if (!target) return
          if (await confirmRevoke(target)) setRevokeTarget(null)
        }}
        onCancel={() => setRevokeTarget(null)}
      />
    </div>
  )
}
