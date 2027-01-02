import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Check, Loader2, MessageSquare, ReceiptText, X } from 'lucide-react'
import { ApiError } from '@/api/client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import '../styles/subscribers.css'
import MiniListToolbar from '@/tg-mini/components/MiniListToolbar'
import MiniPageHeader from '@/tg-mini/components/MiniPageHeader'
import MiniLoadError from '@/tg-mini/components/MiniLoadError'
import MiniPlanFields from '@/tg-mini/components/MiniPlanFields'
import { approveRequest, getRequestReceipt, getRequestsCount, listPresets, listRequests, rejectRequest } from '@/api/users'
import { getTgNodes } from '@/tg-mini/api'
import { accessDateToIso } from '@/lib/accessUntil'
import { formatDateTime } from '@/lib/datetime'
import { selectablePlanNodes } from '@/tg-mini/lib/planNodes'
import { featureEnabledProtocols } from '@/tg-mini/lib/vpnVisibility'
import { localIsoDate, localIsoDateOffset } from '@/tg-mini/lib/localDate'
import { requestsSubtitle } from '@/tg-mini/lib/subtitles'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import type { AccessRequestResponse, PresetResponse, TgMiniNode } from '@/types'

const TYPE_LABELS: Record<string, string> = {
  new_user: 'Новый клиент',
  add_config: 'Ещё конфиг',
  extend_access: 'Продление',
}

function applicant(request: AccessRequestResponse): string {
  return request.telegram_username
    ? `@${request.telegram_username}`
    : request.telegram_name || `TG ${request.telegram_id}`
}

function requestTitle(request: AccessRequestResponse): string {
  return `${TYPE_LABELS[request.request_type] ?? request.request_type} · ${applicant(request)}`
}

/** Admin «Подтверждение доступа» — заявки: одобрить/отклонить. */
export default function AccessRequests() {
  const [requests, setRequests] = useState<AccessRequestResponse[]>([])
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('all')
  const [pendingCount, setPendingCount] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [busyId, setBusyId] = useState<number | null>(null)
  const [approveTarget, setApproveTarget] = useState<AccessRequestResponse | null>(null)
  const [extendTarget, setExtendTarget] = useState<AccessRequestResponse | null>(null)
  const [addTarget, setAddTarget] = useState<AccessRequestResponse | null>(null)
  const [rejectTarget, setRejectTarget] = useState<AccessRequestResponse | null>(null)
  const [dialogError, setDialogError] = useState<string | null>(null)
  const [rejectError, setRejectError] = useState<string | null>(null)
  const [receiptUrl, setReceiptUrl] = useState<string | null>(null)
  const [receiptLoading, setReceiptLoading] = useState(false)
  const [receiptError, setReceiptError] = useState<string | null>(null)

  const load = useCallback(async (offset = 0) => {
    setLoading(true)
    setError(null)
    try {
      const [list, count] = await Promise.all([
        listRequests({ status: 'pending', limit: 100, offset }),
        getRequestsCount('pending'),
      ])
      setRequests((current) => {
        if (!offset) return list
        const seen = new Set(current.map((item) => item.id))
        return current.concat(list.filter((item) => !seen.has(item.id)))
      })
      setPendingCount(count)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Ошибка загрузки')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const query = search.trim().toLowerCase()
  const matching = requests.filter((request) =>
    [applicant(request), request.telegram_id, request.telegram_name, request.user_note].some(
      (value) => value?.toLowerCase().includes(query),
    ),
  )
  const visible = category === 'all' ? matching : matching.filter((item) => item.request_type === category)

  const runApprove = async (
    request: AccessRequestResponse,
    data: Parameters<typeof approveRequest>[1],
  ) => {
    setBusyId(request.id)
    setDialogError(null)
    try {
      await approveRequest(request.id, data)
      setApproveTarget(null)
      setExtendTarget(null)
      setAddTarget(null)
      await load()
    } catch (err) {
      setDialogError(err instanceof ApiError ? err.message : 'Ошибка одобрения')
    } finally {
      setBusyId(null)
    }
  }

  const runReject = async (request: AccessRequestResponse, reason: string | null) => {
    setBusyId(request.id)
    setRejectError(null)
    try {
      await rejectRequest(request.id, { reason })
      setRejectTarget(null)
      await load()
    } catch (err) {
      setRejectError(err instanceof ApiError ? err.message : 'Ошибка отклонения')
    } finally {
      setBusyId(null)
    }
  }

  const receiptSequence = useRef(0)
  useEffect(() => () => { receiptSequence.current++ }, [])
  useEffect(() => () => {
    if (receiptUrl) URL.revokeObjectURL(receiptUrl)
  }, [receiptUrl])

  const openReceipt = async (request: AccessRequestResponse) => {
    const sequence = ++receiptSequence.current
    setReceiptLoading(true)
    setReceiptError(null)
    setReceiptUrl(null)
    try {
      const blob = await getRequestReceipt(request.id)
      if (sequence === receiptSequence.current) setReceiptUrl(URL.createObjectURL(blob))
    } catch (err) {
      if (sequence === receiptSequence.current) {
        setReceiptError(err instanceof ApiError ? err.message : 'Не удалось загрузить чек')
      }
    } finally {
      if (sequence === receiptSequence.current) setReceiptLoading(false)
    }
  }

  const closeReceipt = () => {
    receiptSequence.current++
    setReceiptLoading(false)
    setReceiptUrl(null)
    setReceiptError(null)
  }

  const openApprove = (request: AccessRequestResponse) => {
    setDialogError(null)
    if (request.request_type === 'new_user') setApproveTarget(request)
    else if (request.request_type === 'extend_access') setExtendTarget(request)
    else setAddTarget(request)
  }

  return (
    <div className="tg-mini-dashboard space-y-3">
      <MiniPageHeader
        title="Заявки"
        subtitle={requestsSubtitle(pendingCount, requests.length)}
        onRefresh={() => void load()}
        refreshing={loading}
      />

      {error && <MiniLoadError error={error} onRetry={() => void load()} retrying={loading} />}

      {requests.length > 0 && (
        <>
          <MiniListToolbar
            search={search}
            onSearchChange={setSearch}
            searchPlaceholder={requests.length < pendingCount ? 'Поиск в загруженных заявках' : 'Имя, Telegram ID или заметка'}
          />
          <div className="tg-mini-segmented tm-categories" data-cols="4" role="group" aria-label="Тип заявки">
            {Object.entries({ all: 'Все', new_user: 'Новые', add_config: 'Конфиги', extend_access: 'Продление' }).map(([key, label]) => (
              <button
                type="button"
                key={key}
                className={category === key ? 'tg-mini-segment is-active' : 'tg-mini-segment'}
                aria-pressed={category === key}
                onClick={() => setCategory(key)}
              >
                <span>{label}</span>
                <span className="tg-mini-segment-count">
                  {key === 'all' ? matching.length : matching.filter((item) => item.request_type === key).length}
                </span>
              </button>
            ))}
          </div>
        </>
      )}

      {loading && requests.length === 0 ? (
        <div className="tg-mini-skeleton tg-mini-skeleton-section" aria-busy="true" />
      ) : !error && requests.length === 0 ? (
        <div className="tg-mini-filter-empty">
          <MessageSquare size={22} className="text-muted-foreground" aria-hidden />
          <p className="text-sm font-medium">Нет заявок</p>
          <p className="text-xs text-muted-foreground">Новые заявки появятся здесь</p>
        </div>
      ) : !error && !visible.length ? (
        <div className="tg-mini-filter-empty">
          <p>Подходящих заявок нет</p>
          <Button type="button" variant="outline" onClick={() => { setSearch(''); setCategory('all') }}>
            Сбросить фильтры
          </Button>
        </div>
      ) : (
        visible.map((request) => {
          const busy = busyId === request.id
          return (
            <Card key={request.id} className="tg-mini-config-card">
              <CardContent className="tm-record space-y-3 p-4">
                <div className="tm-line">
                  <Badge variant="secondary">{TYPE_LABELS[request.request_type] ?? request.request_type}</Badge>
                  <time>{formatDateTime(request.created_at)}</time>
                </div>
                <div>
                  <strong className="tm-name">{applicant(request)}</strong>
                  <p className="tm-caption">
                    {request.telegram_username || request.telegram_name ? `ID ${request.telegram_id} · ` : ''}
                    Заявка №{request.id}
                    {request.requested_count > 1 && ` · конфигов ${request.requested_count}`}
                  </p>
                </div>
                {request.user_note && <p className="tm-note">{request.user_note}</p>}

                {request.receipt_file_id && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="w-full gap-1.5"
                    disabled={receiptLoading}
                    onClick={() => void openReceipt(request)}
                  >
                    {receiptLoading ? (
                      <Loader2 size={14} className="animate-spin" />
                    ) : (
                      <ReceiptText size={14} />
                    )}
                    Посмотреть чек
                  </Button>
                )}

                <div className="tm-actions">
                  <Button
                    type="button"
                    size="sm"
                    className="flex-1 gap-1.5"
                    disabled={busy}
                    onClick={() => openApprove(request)}
                  >
                    {busy ? <Loader2 size={14} className="animate-spin" /> : <Check size={14} />}
                    Одобрить
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="flex-1 gap-1.5"
                    disabled={busy}
                    onClick={() => {
                      setRejectError(null)
                      setRejectTarget(request)
                    }}
                  >
                    <X size={14} /> Отклонить
                  </Button>
                </div>
              </CardContent>
            </Card>
          )
        })
      )}

      {pendingCount > requests.length && (
        <Button
          variant="outline"
          type="button"
          className="w-full"
          disabled={loading}
          onClick={() => void load(requests.length)}
        >
          Показать ещё · {pendingCount - requests.length}
        </Button>
      )}

      {approveTarget && (
        <ApproveNewUserDialog
          request={approveTarget}
          error={dialogError}
          busy={busyId === approveTarget.id}
          onClose={() => setApproveTarget(null)}
          onSubmit={(data) => void runApprove(approveTarget, data)}
        />
      )}

      {extendTarget && (
        <ExtendAccessDialog
          request={extendTarget}
          error={dialogError}
          busy={busyId === extendTarget.id}
          onClose={() => setExtendTarget(null)}
          onSubmit={(accessUntil) => void runApprove(extendTarget, { access_until: accessUntil })}
        />
      )}

      {addTarget && (
        <ConfigCountDialog
          request={addTarget}
          error={dialogError}
          busy={busyId === addTarget.id}
          onClose={() => setAddTarget(null)}
          onSubmit={(count) => void runApprove(addTarget, { count })}
        />
      )}

      <RejectDialog
        request={rejectTarget}
        error={rejectError}
        busy={busyId === rejectTarget?.id}
        onClose={() => setRejectTarget(null)}
        onSubmit={(reason) => rejectTarget && void runReject(rejectTarget, reason)}
      />

      <Dialog
        open={Boolean(receiptUrl) || receiptLoading || Boolean(receiptError)}
        onOpenChange={(open) => !open && closeReceipt()}
      >
        <DialogContent className="max-w-md">
          <DialogTitle>Чек оплаты</DialogTitle>
          {receiptLoading && <p className="text-sm text-muted-foreground">Загрузка…</p>}
          {receiptError && <p className="text-sm text-destructive">{receiptError}</p>}
          {receiptUrl && (
            <img
              src={receiptUrl}
              alt="Чек оплаты заявки"
              className="max-h-[70vh] w-full rounded-md object-contain"
            />
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}

function ApproveNewUserDialog({
  request,
  error,
  busy,
  onClose,
  onSubmit,
}: {
  request: AccessRequestResponse
  error: string | null
  busy: boolean
  onClose: () => void
  onSubmit: (data: { preset_id?: number; username?: string; node_ids?: number[]; protocols?: string[]; config_count?: number }) => void
}) {
  const [username, setUsername] = useState('')
  const [presets, setPresets] = useState<PresetResponse[]>([])
  const [presetId, setPresetId] = useState('')
  const [nodes, setNodes] = useState<TgMiniNode[]>([])
  const [nodeIds, setNodeIds] = useState<number[]>([])
  const [protocols, setProtocols] = useState<string[]>([])
  const [count, setCount] = useState('1')
  const [validationError, setValidationError] = useState<string | null>(null)

  const { features } = useTgAuth()
  const availableProtocols = useMemo(() => featureEnabledProtocols(features), [features])
  const defaultProtocols = useMemo(() => {
    const preferred = availableProtocols.filter((protocol) => protocol !== 'amneziawg2')
    return preferred.length > 0 ? preferred : availableProtocols
  }, [availableProtocols])
  // Сброс формы при смене заявки берёт актуальные фичи, но не срабатывает на их фоновое обновление.
  const defaultProtocolsRef = useRef(defaultProtocols)
  defaultProtocolsRef.current = defaultProtocols

  useEffect(() => {
    setUsername(request.telegram_username || `tg_${request.telegram_id}`)
    setProtocols(defaultProtocolsRef.current)
    void listPresets().then(setPresets).catch(() => setPresets([]))
  }, [request])

  useEffect(() => {
    let active = true
    setNodes([])
    setNodeIds([])
    if (features.nodes === false) return
    void getTgNodes()
      .then((data) => {
        if (!active) return
        const available = selectablePlanNodes(data.nodes)
        setNodes(available)
        setNodeIds(available.filter((node) => node.is_active).map((node) => node.id))
      })
      .catch(() => { if (active) setNodes([]) })
    return () => { active = false }
  }, [request, features.nodes])

  const preset = presets.find((item) => String(item.id) === presetId)

  const submit = () => {
    const name = username.trim()
    if (!name) {
      setValidationError('Укажите логин')
      return
    }
    if (preset) {
      onSubmit({ preset_id: preset.id, username: name })
      return
    }
    if (nodeIds.length === 0 || protocols.length === 0) {
      setValidationError('Выберите узлы и протоколы')
      return
    }
    setValidationError(null)
    onSubmit({
      username: name,
      node_ids: nodeIds,
      protocols,
      config_count: Math.max(1, Number.parseInt(count, 10) || 1),
    })
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogTitle>Одобрить нового клиента</DialogTitle>
        <DialogDescription>{requestTitle(request)}</DialogDescription>

        <div className="space-y-3 pt-2">
          <div className="space-y-1.5">
            <Label htmlFor="approve-username">Логин</Label>
            <Input
              id="approve-username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              autoComplete="off"
            />
          </div>

          {presets.length > 0 && (
            <div className="space-y-1.5">
              <Label htmlFor="approve-preset">Пресет</Label>
              <select
                id="approve-preset"
                value={presetId}
                onChange={(e) => setPresetId(e.target.value)}
                className="w-full rounded-md border border-input bg-background px-2 py-1.5 text-sm"
              >
                <option value="">Вручную</option>
                {presets.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
            </div>
          )}

          {!preset && features.nodes === false && (
            <p className="text-sm">Выбор узлов отключён. Используйте готовый пресет.</p>
          )}
          {!preset && features.nodes !== false && (
            <MiniPlanFields
              idPrefix="approve"
              nodes={nodes}
              nodeIds={nodeIds}
              onNodeIdsChange={setNodeIds}
              protocols={protocols}
              onProtocolsChange={setProtocols}
              count={count}
              onCountChange={setCount}
              availableProtocols={availableProtocols}
            />
          )}

          {validationError && <p className="text-sm text-destructive">{validationError}</p>}
          {error && <p className="text-sm text-destructive">{error}</p>}

          <Button type="button" className="w-full" disabled={busy || (!preset && features.nodes === false)} onClick={submit}>
            {busy ? <Loader2 size={16} className="animate-spin" /> : 'Одобрить'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function ExtendAccessDialog({
  request,
  error,
  busy,
  onClose,
  onSubmit,
}: {
  request: AccessRequestResponse
  error: string | null
  busy: boolean
  onClose: () => void
  onSubmit: (accessUntil: string) => void
}) {
  const [date, setDate] = useState(() => localIsoDateOffset(30))
  useEffect(() => {
    setDate(localIsoDateOffset(30))
  }, [request])
  const iso = accessDateToIso(date)

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogTitle>Продлить доступ</DialogTitle>
        <DialogDescription>{requestTitle(request)}</DialogDescription>
        <div className="space-y-3 pt-2">
          <div className="space-y-1.5">
            <Label htmlFor="extend-until">Продлить до</Label>
            <Input
              id="extend-until"
              type="date"
              value={date}
              min={localIsoDate()}
              onChange={(e) => setDate(e.target.value)}
            />
          </div>
          {error && <p className="text-sm text-destructive">{error}</p>}
          <Button
            type="button"
            className="w-full"
            disabled={busy || !iso}
            onClick={() => iso && onSubmit(iso)}
          >
            {busy ? <Loader2 size={16} className="animate-spin" /> : 'Одобрить'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function ConfigCountDialog({
  request,
  error,
  busy,
  onClose,
  onSubmit,
}: {
  request: AccessRequestResponse
  error: string | null
  busy: boolean
  onClose: () => void
  onSubmit: (count: number) => void
}) {
  const [count, setCount] = useState(() => String(Math.max(1, request.requested_count || 1)))

  const parsed = Number.parseInt(count, 10)
  const valid = Number.isFinite(parsed) && parsed >= 1

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogTitle>Сколько конфигов выдать</DialogTitle>
        <DialogDescription>{requestTitle(request)}</DialogDescription>
        <div className="space-y-3 pt-2">
          <div className="space-y-1.5">
            <Label htmlFor="approve-config-count">Количество конфигов</Label>
            <Input
              id="approve-config-count"
              type="number"
              inputMode="numeric"
              min={1}
              value={count}
              onChange={(e) => setCount(e.target.value)}
            />
            {request.requested_count > 1 && (
              <p className="text-xs text-muted-foreground">
                Абонент запросил конфигов: {request.requested_count}
              </p>
            )}
          </div>
          {error && <p className="text-sm text-destructive">{error}</p>}
          <Button
            type="button"
            className="w-full"
            disabled={busy || !valid}
            onClick={() => onSubmit(parsed)}
          >
            {busy ? <Loader2 size={16} className="animate-spin" /> : 'Одобрить'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function RejectDialog({
  request,
  error,
  busy,
  onClose,
  onSubmit,
}: {
  request: AccessRequestResponse | null
  error: string | null
  busy: boolean
  onClose: () => void
  onSubmit: (reason: string | null) => void
}) {
  const [reason, setReason] = useState('')

  useEffect(() => {
    setReason('')
  }, [request])

  return (
    <Dialog open={Boolean(request)} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogTitle>Отклонить заявку</DialogTitle>
        <DialogDescription>{request ? requestTitle(request) : ''}</DialogDescription>
        <div className="space-y-3 pt-2">
          <div className="space-y-1.5">
            <Label htmlFor="reject-reason">Причина (необязательно)</Label>
            <Input id="reject-reason" value={reason} onChange={(e) => setReason(e.target.value)} />
          </div>
          {error && <p className="text-sm text-destructive">{error}</p>}
          <Button
            type="button"
            variant="destructive"
            className="w-full"
            disabled={busy}
            onClick={() => onSubmit(reason.trim() || null)}
          >
            {busy ? <Loader2 size={16} className="animate-spin" /> : 'Отклонить'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
