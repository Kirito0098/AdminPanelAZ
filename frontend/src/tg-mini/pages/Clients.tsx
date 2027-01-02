import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import {
  Ban,
  CalendarPlus,
  Clock,
  Gauge,
  Loader2,
  Play,
  Plus,
  ChevronRight,
  Shield,
  Trash2,
  UserRound,
} from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import { ApiError } from '@/api/client'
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
import MiniConfirmDialog from '@/tg-mini/components/MiniConfirmDialog'
import MiniLoadError from '@/tg-mini/components/MiniLoadError'
import MiniPlanFields from '@/tg-mini/components/MiniPlanFields'
import {
  createProvisionedUser,
  deleteProvisionedUser,
  extendUserAccess,
  getUserHistory,
  getUserStats,
  listPresets,
  resetUserTrafficCounter,
  resumeUser,
  setUserTrafficLimit,
  suspendUser,
  getUsers,
  updateUser,
} from '@/api/users'
import { getTgNodes } from '@/tg-mini/api'
import { formatDate, formatDateTime, parseTimestamp } from '@/lib/datetime'
import { clientStatus } from '@/tg-mini/lib/clientStatus'
import { clientsSubtitle } from '@/tg-mini/lib/subtitles'
import { parseTrafficLimitGb } from '@/tg-mini/lib/trafficLimit'
import { TRAFFIC_DOWN, TRAFFIC_UP } from '@/lib/uiLabels'
import { formatBytes } from '@/lib/trafficFormat'
import { selectablePlanNodes } from '@/tg-mini/lib/planNodes'
import { featureEnabledProtocols } from '@/tg-mini/lib/vpnVisibility'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import { protocolLabel } from '@/lib/vpnTypes'
import { PANEL_USER_DELETE_CONFIG_WARNING } from '@/lib/panelUserDelete'
import { cn } from '@/lib/utils'
import type {
  PresetResponse,
  TgMiniNode,
  User,
  UserHistoryEntry,
  UserStatsResponse,
  UserUpdatePayload,
} from '@/types'

type StatusFilter = 'all' | 'active' | 'suspended' | 'expired'

const STATUS_FILTERS: Array<{ value: StatusFilter; label: string }> = [
  { value: 'all', label: 'Все' },
  { value: 'active', label: 'Активные' },
  { value: 'suspended', label: 'Блок' },
  { value: 'expired', label: 'Истекли' },
]

function statusBadge(user: User) {
  const status = clientStatus(user)
  if (status === 'suspended') {
    return <span className="tm-state is-blocked">Заблокирован</span>
  }
  if (status === 'expired') {
    return <span className="tm-state is-expired">Истёк</span>
  }
  return <span className="tm-state is-active">Активен</span>
}

function accessLabel(user: User): string {
  if (!user.access_until) return 'бессрочно'
  return `до ${formatDate(user.access_until)}`
}

/** Admin «Абоненты» — аккаунты абонентов (паритет с веб «Пользователи», без CSV). */
export default function Clients() {
  const { features } = useTgAuth()
  const [params, setParams] = useSearchParams()
  const filter = params.get('filter')
  const overviewLabel = filter === 'online' ? 'Онлайн за 5 мин'
    : filter === 'expiring' ? 'Срок истекает в ближайшие 7 дней'
    : filter === 'limit' ? 'Блокировка по трафику' : null
  const [users, setUsers] = useState<User[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState<StatusFilter>(filter === 'expired' ? 'expired' : 'all')
  const [selected, setSelected] = useState<User | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await getUsers()
      setUsers(data)
      setSelected((prev) => (prev ? data.find((item) => item.id === prev.id) ?? prev : prev))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Ошибка загрузки')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (params.get('create') === '1' && features.user_provisioning) {
      setCreateOpen(true)
      setParams({}, { replace: true })
    }
  }, [params, setParams, features.user_provisioning])

  const subscribers = useMemo(() => {
    const now = Date.now()
    return users.filter((user) => {
      if (user.role === 'admin') return false
      if (filter === 'online') return user.online
      if (filter === 'limit') return user.traffic_limit_blocked
      if (filter === 'expiring') {
        const until = parseTimestamp(user.access_until)
        return until && clientStatus(user, now) === 'active' && until.getTime() <= now + 7 * 86400000
      }
      return true
    })
  }, [users, filter])

  const clearFilters = () => {
    setSearch('')
    setStatus('all')
    setParams({}, { replace: true })
  }

  const counts = useMemo(() => {
    const totals = { all: subscribers.length, active: 0, suspended: 0, expired: 0 }
    for (const user of subscribers) totals[clientStatus(user)]++
    return totals
  }, [subscribers])

  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase()
    return subscribers.filter((user) => {
      if (status !== 'all' && clientStatus(user) !== status) return false
      if (!query) return true
      return (
        user.username.toLowerCase().includes(query) ||
        (user.client_base_name ?? '').toLowerCase().includes(query) ||
        (user.telegram_id ?? '').includes(query)
      )
    })
  }, [search, status, subscribers])

  const run = async (action: () => Promise<unknown>, done: string): Promise<boolean> => {
    setBusy(true)
    setFeedback(null)
    try {
      const result = await action()
      const warning =
        result && typeof result === 'object' && 'access_cascade_warning' in result
          ? (result as { access_cascade_warning?: string | null }).access_cascade_warning
          : null
      setFeedback(warning ?? done)
      await load()
      return true
    } catch (err) {
      setFeedback(err instanceof ApiError ? err.message : 'Ошибка')
      return false
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="tg-mini-dashboard space-y-3">
      <MiniPageHeader
        title="Абоненты"
        subtitle={clientsSubtitle(subscribers.length)}
        onRefresh={() => void load()}
        refreshing={loading}
      />

      {features.user_provisioning && (
        <div className="flex flex-wrap gap-2">
          <Button type="button" className="flex-1 gap-2" onClick={() => setCreateOpen(true)}>
            <Plus size={18} aria-hidden />
            Создать абонента
          </Button>
          <Link className="inline-flex items-center rounded-lg border px-4 text-sm font-medium" to="/requests">
            Заявки
          </Link>
        </div>
      )}
      {overviewLabel && (
        <div className="flex items-center justify-between gap-2 text-sm">
          <span>{overviewLabel}</span>
          <Button type="button" variant="ghost" onClick={clearFilters}>Сбросить</Button>
        </div>
      )}

      {error && <MiniLoadError error={error} onRetry={() => void load()} retrying={loading} />}

      <MiniListToolbar
        search={search}
        onSearchChange={setSearch}
        searchPlaceholder="Логин, имя или Telegram ID"
      />

      <div
        className="tg-mini-segmented tm-categories"
        role="tablist"
        aria-label="Фильтр статуса"
        data-cols={STATUS_FILTERS.length}
        style={{ '--tg-mini-segment-cols': STATUS_FILTERS.length } as CSSProperties}
      >
        {STATUS_FILTERS.map((filter) => (
          <button
            key={filter.value}
            type="button"
            role="tab"
            aria-selected={status === filter.value}
            className={cn('tg-mini-segment', status === filter.value && 'is-active')}
            onClick={() => setStatus(filter.value)}
          >
            <span>{filter.label}</span>
            <span className="tg-mini-segment-count">{counts[filter.value]}</span>
          </button>
        ))}
      </div>

      {loading && users.length === 0 ? (
        <div className="tg-mini-skeleton tg-mini-skeleton-section" aria-busy="true" />
      ) : !error && filtered.length === 0 ? (
        <div className="tg-mini-filter-empty">
          <UserRound size={22} className="text-muted-foreground" aria-hidden />
          <p className="text-sm font-medium">{subscribers.length || overviewLabel ? 'Абоненты не найдены' : 'Пока нет абонентов'}</p>
          {subscribers.length > 0 && (
            <Button type="button" variant="outline" onClick={clearFilters}>
              Сбросить фильтры
            </Button>
          )}
        </div>
      ) : (
        filtered.map((user) => (
          <Card key={user.id} className="tg-mini-config-card">
            <CardContent className="p-0">
              <button
                type="button"
                className="tm-subscriber"
                onClick={() => {
                  setSelected(user)
                  setFeedback(null)
                }}
              >
                <span className="tm-account">
                  <span className="tm-initials" aria-hidden>{user.username.slice(0, 2).toUpperCase()}</span>
                  <span className="min-w-0">
                    <strong className="tm-name">{user.username}</strong>
                    <span className="tm-caption">
                      {user.online && <span className="tm-online">В сети · </span>}
                      {user.client_base_name && user.client_base_name !== user.username
                        ? user.client_base_name
                        : user.telegram_id ? `ID ${user.telegram_id}` : `Абонент №${user.id}`}
                    </span>
                  </span>
                  <ChevronRight className="text-muted-foreground" size={16} aria-hidden />
                </span>
                <span className="tm-line">
                  {statusBadge(user)}
                  <span>{accessLabel(user)}</span>
                </span>
                <span className="tm-line">
                  <span>{user.traffic_limit_blocked ? 'Трафик заблокирован' : 'Трафик'}</span>
                  <span>
                    {formatBytes(user.traffic_consumed_bytes ?? 0)}
                    {user.traffic_limit_bytes
                      ? ` из ${formatBytes(user.traffic_limit_bytes)}`
                      : ' · без лимита'}
                  </span>
                </span>
                {Boolean(user.traffic_limit_bytes) && (
                  <progress
                    className="tm-meter"
                    aria-label="Использовано трафика"
                    value={user.traffic_consumed_bytes ?? 0}
                    max={user.traffic_limit_bytes ?? undefined}
                  />
                )}
              </button>
            </CardContent>
          </Card>
        ))
      )}

      <ClientActionsDialog
        user={selected}
        busy={busy}
        feedback={feedback}
        onClose={() => setSelected(null)}
        onUpdated={() => void load()}
        onSuspend={(reason) =>
          selected
            ? run(() => suspendUser(selected.id, { reason }), 'Клиент заблокирован')
            : undefined
        }
        onResume={() => selected && void run(() => resumeUser(selected.id), 'Клиент разблокирован')}
        onExtend={(days) =>
          selected &&
          void run(() => extendUserAccess(selected.id, days), `Доступ продлён на ${days} дн.`)
        }
        onLimit={(bytes) =>
          selected &&
          void run(
            () => setUserTrafficLimit(selected.id, bytes),
            bytes == null ? 'Лимит снят' : 'Лимит сохранён',
          )
        }
        onResetTraffic={() =>
          selected && void run(() => resetUserTrafficCounter(selected.id), 'Счётчик трафика сброшен')
        }
        onDelete={() =>
          selected
            ? run(async () => {
                await deleteProvisionedUser(selected.id)
                setSelected(null)
              }, 'Клиент удалён')
            : undefined
        }
      />

      <CreateClientDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        onCreated={() => {
          setCreateOpen(false)
          void load()
        }}
      />
    </div>
  )
}

interface ClientActionsDialogProps {
  user: User | null
  busy: boolean
  feedback: string | null
  onClose: () => void
  onUpdated: () => void
  onSuspend: (reason: string | null) => void | Promise<boolean>
  onResume: () => void
  onExtend: (days: number) => void
  onLimit: (bytes: number | null) => void
  onResetTraffic: () => void
  onDelete: () => void | Promise<boolean>
}

type ClientTab = 'actions' | 'history' | 'stats' | 'rights'

const CLIENT_TABS: Array<{ id: ClientTab; label: string }> = [
  { id: 'actions', label: 'Действия' },
  { id: 'history', label: 'История' },
  { id: 'stats', label: 'Статистика' },
  { id: 'rights', label: 'Права' },
]

function ClientActionsDialog({
  user,
  busy,
  feedback,
  onClose,
  onUpdated,
  onSuspend,
  onResume,
  onExtend,
  onLimit,
  onResetTraffic,
  onDelete,
}: ClientActionsDialogProps) {
  const { features } = useTgAuth()
  const availableProtocols = useMemo(() => featureEnabledProtocols(features), [features])
  const [tab, setTab] = useState<ClientTab>('actions')
  const [reason, setReason] = useState('Заблокирован администратором')
  const [limitGb, setLimitGb] = useState('')
  const [limitError, setLimitError] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<'suspend' | 'delete' | 'reset-traffic' | null>(null)
  const [termDays, setTermDays] = useState<number | null>(null)
  const [history, setHistory] = useState<UserHistoryEntry[]>([])
  const [stats, setStats] = useState<UserStatsResponse | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [rightsBusy, setRightsBusy] = useState(false)
  const [rightsError, setRightsError] = useState<string | null>(null)
  const [canCreate, setCanCreate] = useState(false)
  const [canManage, setCanManage] = useState(false)
  const [panelLogin, setPanelLogin] = useState(false)
  const [quota, setQuota] = useState('')
  const [visibility, setVisibility] = useState<string[]>([])

  useEffect(() => {
    setTab('actions')
    setReason('Заблокирован администратором')
    setConfirm(null)
    setTermDays(null)
    setLimitGb(
      user?.traffic_limit_bytes ? String(Math.round(user.traffic_limit_bytes / 1024 ** 3)) : '',
    )
    setLimitError(null)
    setHistory([])
    setStats(null)
    setDetailError(null)
    setRightsError(null)
    setCanCreate(Boolean(user?.can_create_configs))
    setCanManage(Boolean(user?.can_manage_configs))
    setPanelLogin(Boolean(user?.panel_login_enabled))
    setQuota(user?.config_quota != null ? String(user.config_quota) : '')
    setVisibility(user?.visible_vpn_profiles?.protocols ?? [])
  }, [user])

  const nextExpiry = termDays === null ? null : new Date(
    Math.max(Date.now(), parseTimestamp(user?.access_until)?.getTime() ?? 0) + termDays * 86400000,
  )

  const loadHistory = (userId: number) => {
    setDetailLoading(true)
    setDetailError(null)
    void getUserHistory(userId)
      .then(setHistory)
      .catch((err) => setDetailError(err instanceof ApiError ? err.message : 'Ошибка загрузки'))
      .finally(() => setDetailLoading(false))
  }

  const loadStats = (userId: number) => {
    setDetailLoading(true)
    setDetailError(null)
    void getUserStats(userId, 30)
      .then(setStats)
      .catch((err) => setDetailError(err instanceof ApiError ? err.message : 'Ошибка загрузки'))
      .finally(() => setDetailLoading(false))
  }

  const openTab = (next: ClientTab) => {
    setTab(next)
    if (!user) return
    if (next === 'history' && history.length === 0) loadHistory(user.id)
    if (next === 'stats' && stats == null) loadStats(user.id)
  }

  const saveRights = async () => {
    if (!user) return
    setRightsBusy(true)
    setRightsError(null)
    try {
      const payload: UserUpdatePayload = {
        can_create_configs: canCreate,
        can_manage_configs: canManage,
        panel_login_enabled: panelLogin,
      }
      const parsedQuota = Number.parseInt(quota, 10)
      if (Number.isFinite(parsedQuota)) payload.config_quota = parsedQuota
      if (user.visible_vpn_profiles) {
        payload.visible_vpn_profiles = {
          ...user.visible_vpn_profiles,
          protocols: visibility,
        }
      }
      await updateUser(user.id, payload)
      onUpdated()
      onClose()
    } catch (err) {
      setRightsError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
    } finally {
      setRightsBusy(false)
    }
  }

  const suspended = Boolean(user?.suspended_at)
  const canEditVisibility = Boolean(user?.visible_vpn_profiles)

  return (
    <Dialog open={Boolean(user)} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogTitle>{user?.username}</DialogTitle>
        <DialogDescription>
          {user ? `${user.client_base_name ?? '—'} · ${accessLabel(user)}` : ''}
        </DialogDescription>

        <div
          className="tg-mini-segmented pt-2"
          role="tablist"
          aria-label="Разделы клиента"
          data-cols={CLIENT_TABS.length}
          style={{ '--tg-mini-segment-cols': CLIENT_TABS.length } as CSSProperties}
        >
          {CLIENT_TABS.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={tab === item.id}
              className={cn('tg-mini-segment', tab === item.id && 'is-active')}
              onClick={() => openTab(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>

        <div className="space-y-3 pt-2">
          {feedback && tab === 'actions' && (
            <p className="text-sm text-muted-foreground">{feedback}</p>
          )}

          {tab === 'actions' && (
            <>
              {features.user_provisioning && (
                <div className="flex gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    className="flex-1 gap-1.5"
                    disabled={busy}
                    onClick={() => setTermDays(30)}
                  >
                    <CalendarPlus size={15} /> +30 дн.
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    className="flex-1 gap-1.5"
                    disabled={busy}
                    onClick={() => setTermDays(60)}
                  >
                    <CalendarPlus size={15} /> +60 дн.
                  </Button>
                </div>
              )}

              <div className="space-y-1.5">
                <Label htmlFor="traffic-limit">Лимит трафика, ГБ</Label>
                <div className="flex gap-2">
                  <Input
                    id="traffic-limit"
                    inputMode="decimal"
                    value={limitGb}
                    onChange={(e) => setLimitGb(e.target.value)}
                    placeholder="без лимита"
                  />
                  <Button
                    type="button"
                    variant="outline"
                    disabled={busy}
                    onClick={() => {
                      const parsed = parseTrafficLimitGb(limitGb)
                      if (parsed.kind === 'invalid') {
                        setLimitError('Укажите число больше 0')
                        return
                      }
                      setLimitError(null)
                      onLimit(parsed.kind === 'unset' ? null : parsed.bytes)
                    }}
                  >
                    <Gauge size={15} /> ОК
                  </Button>
                </div>
                {limitError && <p className="text-xs text-destructive">{limitError}</p>}
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={busy}
                  onClick={() => setConfirm('reset-traffic')}
                >
                  Сбросить счётчик трафика
                </Button>
              </div>

              {suspended ? (
                <Button type="button" className="w-full gap-2" disabled={busy} onClick={onResume}>
                  {busy ? <Loader2 size={16} className="animate-spin" /> : <Play size={16} />}
                  Разблокировать
                </Button>
              ) : (
                <div className="space-y-1.5">
                  <Label htmlFor="suspend-reason">Причина блокировки</Label>
                  <Input
                    id="suspend-reason"
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                  />
                  <Button
                    type="button"
                    variant="destructive"
                    className="w-full gap-2"
                    disabled={busy}
                    onClick={() => setConfirm('suspend')}
                  >
                    {busy ? <Loader2 size={16} className="animate-spin" /> : <Ban size={16} />}
                    Заблокировать все конфиги
                  </Button>
                </div>
              )}

              <Button
                type="button"
                variant="outline"
                className="w-full gap-2 text-destructive"
                disabled={busy}
                onClick={() => setConfirm('delete')}
              >
                <Trash2 size={15} /> Удалить клиента
              </Button>
            </>
          )}

          {tab === 'history' && (
            <div className="space-y-2">
              {detailLoading && <p className="text-sm text-muted-foreground">Загрузка…</p>}
              {detailError && <p className="text-sm text-destructive">{detailError}</p>}
              {!detailLoading && history.length === 0 && !detailError && (
                <p className="text-sm text-muted-foreground">Записей нет</p>
              )}
              {history.map((entry) => (
                <div key={entry.id} className="rounded-md border border-border/70 p-2">
                  <div className="flex items-center gap-1.5 text-sm font-medium">
                    <Clock size={14} className="text-muted-foreground" aria-hidden />
                    {entry.action}
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {entry.actor_username ?? 'система'} · {formatDateTime(entry.created_at)}
                  </p>
                  {entry.details && (
                    <p className="mt-1 text-xs text-muted-foreground">{entry.details}</p>
                  )}
                </div>
              ))}
            </div>
          )}

          {tab === 'stats' && (
            <div className="space-y-2">
              {detailLoading && <p className="text-sm text-muted-foreground">Загрузка…</p>}
              {detailError && <p className="text-sm text-destructive">{detailError}</p>}
              {stats && (
                <>
                  <div className="grid grid-cols-2 gap-2 text-sm">
                    <div className="rounded-md border border-border/70 p-2">
                      <p className="text-xs text-muted-foreground">Всего</p>
                      <p className="font-medium">{formatBytes(stats.totals.period_bytes)}</p>
                    </div>
                    <div className="rounded-md border border-border/70 p-2">
                      <p className="text-xs text-muted-foreground">Сессий</p>
                      <p className="font-medium">{stats.totals.sessions}</p>
                    </div>
                    <div className="rounded-md border border-border/70 p-2">
                      <p className="text-xs text-muted-foreground">{TRAFFIC_DOWN}</p>
                      <p className="font-medium">{formatBytes(stats.totals.period_sent)}</p>
                    </div>
                    <div className="rounded-md border border-border/70 p-2">
                      <p className="text-xs text-muted-foreground">{TRAFFIC_UP}</p>
                      <p className="font-medium">{formatBytes(stats.totals.period_received)}</p>
                    </div>
                  </div>
                  <p className="text-xs text-muted-foreground">Период: {stats.period_days} дн.</p>
                  {stats.rows.map((row) => (
                    <div
                      key={`${row.node_id}-${row.client_name}-${row.vpn_type}`}
                      className="rounded-md border border-border/70 p-2 text-xs"
                    >
                      <p className="font-medium">
                        {row.client_name} · {protocolLabel(row.vpn_type)}
                      </p>
                      <p className="text-muted-foreground">
                        {formatBytes(row.total_bytes)} · сессий: {row.total_sessions} · узел {row.node_id}
                      </p>
                    </div>
                  ))}
                </>
              )}
            </div>
          )}

          {tab === 'rights' && (
            <div className="space-y-3">
              <label className="flex items-center justify-between gap-2 text-sm max-md:min-h-[44px]">
                Создавать конфиги
                <input
                  type="checkbox"
                  checked={canCreate}
                  onChange={(e) => setCanCreate(e.target.checked)}
                />
              </label>
              <label className="flex items-center justify-between gap-2 text-sm max-md:min-h-[44px]">
                Управлять конфигами
                <input
                  type="checkbox"
                  checked={canManage}
                  onChange={(e) => setCanManage(e.target.checked)}
                />
              </label>
              <label className="flex items-center justify-between gap-2 text-sm max-md:min-h-[44px]">
                Вход в панель
                <input
                  type="checkbox"
                  checked={panelLogin}
                  onChange={(e) => setPanelLogin(e.target.checked)}
                />
              </label>

              <div className="space-y-1.5">
                <Label htmlFor="rights-quota">Квота конфигов</Label>
                <Input
                  id="rights-quota"
                  inputMode="numeric"
                  value={quota}
                  onChange={(e) => setQuota(e.target.value)}
                  placeholder="без изменений"
                />
              </div>

              <div className="space-y-1.5">
                <Label>Видимые протоколы</Label>
                {canEditVisibility ? (
                  <div className="flex flex-wrap gap-1.5">
                    {availableProtocols.map((protocol) => (
                      <button
                        key={protocol}
                        type="button"
                        aria-pressed={visibility.includes(protocol)}
                        className={cn(
                          'min-h-[44px] rounded-md border px-3 text-xs',
                          visibility.includes(protocol)
                            ? 'border-primary bg-primary/10'
                            : 'border-border',
                        )}
                        onClick={() =>
                          setVisibility((prev) =>
                            prev.includes(protocol)
                              ? prev.filter((item) => item !== protocol)
                              : [...prev, protocol],
                          )
                        }
                      >
                        {protocolLabel(protocol)}
                      </button>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-muted-foreground">
                    Наследует общие настройки панели — меняется в веб-панели.
                  </p>
                )}
              </div>

              {rightsError && <p className="text-sm text-destructive">{rightsError}</p>}

              <Button
                type="button"
                className="w-full gap-2"
                disabled={rightsBusy}
                onClick={() => void saveRights()}
              >
                {rightsBusy ? <Loader2 size={16} className="animate-spin" /> : <Shield size={16} />}
                Сохранить права
              </Button>
            </div>
          )}
        </div>

        <MiniConfirmDialog
          open={confirm === 'suspend'}
          title={`Заблокировать все конфиги абонента «${user?.username ?? ''}»?`}
          description="Абонент потеряет доступ на всех конфигах сразу. Восстановить его можно только вручную."
          confirmLabel="Заблокировать"
          busy={busy}
          onConfirm={async () => {
            if (await onSuspend(reason.trim() || null)) setConfirm(null)
          }}
          onCancel={() => setConfirm(null)}
        />
        <MiniConfirmDialog
          open={termDays !== null}
          title={user?.access_until ? `Продлить доступ на ${termDays} дн.?` : 'Заменить бессрочный доступ?'}
          description={`${user?.username} · ${termDays} дн. Доступ до ${formatDateTime(nextExpiry)}. Счётчик трафика обнулится.`}
          confirmLabel={user?.access_until ? 'Продлить' : 'Установить срок'}
          busy={busy}
          onConfirm={() => {
            if (termDays !== null) onExtend(termDays)
            setTermDays(null)
          }}
          onCancel={() => setTermDays(null)}
        />
        <MiniConfirmDialog
          open={confirm === 'reset-traffic'}
          title="Сбросить счётчик трафика?"
          description="Учёт по лимиту начнётся с нуля. Если доступ закрыт из-за лимита, он откроется."
          confirmLabel="Сбросить"
          busy={busy}
          onConfirm={() => {
            onResetTraffic()
            setConfirm(null)
          }}
          onCancel={() => setConfirm(null)}
        />
        <MiniConfirmDialog
          open={confirm === 'delete'}
          title={`Удалить абонента «${user?.username ?? ''}»?`}
          description={PANEL_USER_DELETE_CONFIG_WARNING}
          confirmLabel="Удалить"
          busy={busy}
          onConfirm={async () => {
            if (await onDelete()) setConfirm(null)
          }}
          onCancel={() => setConfirm(null)}
        />
      </DialogContent>
    </Dialog>
  )
}

interface CreateClientDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onCreated: () => void
}

function CreateClientDialog({ open, onOpenChange, onCreated }: CreateClientDialogProps) {
  const { features } = useTgAuth()
  const availableProtocols = useMemo(() => featureEnabledProtocols(features), [features])
  const defaultProtocols = useMemo(() => {
    const preferred = availableProtocols.filter((protocol) => protocol !== 'amneziawg2')
    return preferred.length > 0 ? preferred : availableProtocols
  }, [availableProtocols])
  // Сброс формы при открытии берёт актуальные фичи, но не срабатывает на их фоновое обновление.
  const defaultProtocolsRef = useRef(defaultProtocols)
  defaultProtocolsRef.current = defaultProtocols
  const [username, setUsername] = useState('')
  const [baseName, setBaseName] = useState('')
  const [presets, setPresets] = useState<PresetResponse[]>([])
  const [presetId, setPresetId] = useState('')
  const [nodes, setNodes] = useState<TgMiniNode[]>([])
  const [nodeIds, setNodeIds] = useState<number[]>([])
  const [protocols, setProtocols] = useState<string[]>([])
  const [count, setCount] = useState('1')
  const [panelLogin, setPanelLogin] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setUsername('')
    setBaseName('')
    setPresetId('')
    setProtocols(defaultProtocolsRef.current)
    setCount('1')
    setPanelLogin(false)
    setError(null)
    void listPresets().then(setPresets).catch(() => setPresets([]))
  }, [open])

  useEffect(() => {
    if (!open) return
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
  }, [open, features.nodes])

  useEffect(() => {
    const preset = presets.find((item) => String(item.id) === presetId)
    if (!preset) return
    setNodeIds(preset.node_ids)
    setProtocols(preset.protocols.filter((protocol) => availableProtocols.some((item) => item === protocol)))
    setCount(String(preset.config_count))
  }, [presetId, presets, availableProtocols, features.nodes])

  const submit = async () => {
    const name = username.trim()
    if (!name) {
      setError('Укажите логин')
      return
    }
    if (nodeIds.length === 0) {
      setError('Выберите хотя бы один узел')
      return
    }
    if (protocols.length === 0) {
      setError('Выберите хотя бы один протокол')
      return
    }
    setBusy(true)
    setError(null)
    try {
      await createProvisionedUser({
        username: name,
        client_base_name: baseName.trim() || name,
        node_ids: nodeIds,
        protocols,
        config_count: Math.max(1, Number.parseInt(count, 10) || 1),
        config_quota: null,
        access_until: null,
        panel_login_enabled: panelLogin,
        password: null,
        telegram_id: null,
      })
      onCreated()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Ошибка создания')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogTitle>Создать абонента</DialogTitle>
        <DialogDescription>Логин и план конфигов</DialogDescription>

        <div className="space-y-3 pt-2">
          {presets.length > 0 && (
            <div className="space-y-1.5">
              <Label htmlFor="client-preset">Пресет</Label>
              <select
                id="client-preset"
                value={presetId}
                onChange={(e) => setPresetId(e.target.value)}
                className="w-full rounded-md border border-input bg-background px-2 py-1.5 text-sm"
              >
                <option value="">Вручную</option>
                {presets.map((preset) => (
                  <option key={preset.id} value={preset.id}>
                    {preset.name}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div className="space-y-1.5">
            <Label htmlFor="client-username">Логин</Label>
            <Input
              id="client-username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              autoComplete="off"
            />
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="client-base-name">Базовое имя конфигов</Label>
            <Input
              id="client-base-name"
              value={baseName}
              onChange={(e) => setBaseName(e.target.value)}
              placeholder="по умолчанию = логин"
              autoComplete="off"
            />
          </div>

          {features.nodes === false && !presetId && <p className="text-sm">Выбор узлов отключён. Используйте готовый пресет.</p>}
          {(features.nodes !== false || presetId) && <MiniPlanFields
            idPrefix="client"
            nodes={nodes}
            nodeIds={nodeIds}
            onNodeIdsChange={setNodeIds}
            protocols={protocols}
            onProtocolsChange={setProtocols}
            count={count}
            onCountChange={setCount}
            availableProtocols={availableProtocols}
          />}

          <label className="flex items-center gap-2 text-sm max-md:min-h-[44px]">
            <input
              type="checkbox"
              checked={panelLogin}
              onChange={(e) => setPanelLogin(e.target.checked)}
            />
            Вход в панель
          </label>

          {error && <p className="text-sm text-destructive">{error}</p>}

          <Button type="button" className="w-full" disabled={busy || (features.nodes === false && !presetId)} onClick={() => void submit()}>
            {busy ? <Loader2 size={16} className="animate-spin" /> : 'Создать'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
