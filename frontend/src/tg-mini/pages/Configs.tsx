import '@/tg-mini/styles/configs.css'
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Activity, CalendarDays, ChevronRight, FileKey, KeyRound, Plus, Search, Server, Trash2 } from 'lucide-react'
import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import ConfigActionDialog, { type ConfigFeedback } from '@/tg-mini/components/ConfigActionDialog'
import { splitProfileFilesByRoute } from '@/tg-mini/lib/profileFiles'
import MiniListToolbar, {
  matchesProtocolFilter,
  matchesSearchQuery,
  type ProtocolFilter,
} from '@/tg-mini/components/MiniListToolbar'
import MiniLoadError from '@/tg-mini/components/MiniLoadError'
import MiniPageHeader from '@/tg-mini/components/MiniPageHeader'
import PortalLinkCard from '@/tg-mini/components/PortalLinkCard'
import { guessInstallPlatform } from '@/tg-mini/lib/platformMeta'
import { ProtocolBadge } from '@/components/ui/protocol-badge'
import {
  featureEnabledProtocols,
  isVpnTypeVisibleInPolicy,
  protocolFilterForVpnType,
  protocolFiltersForPolicy,
} from '@/tg-mini/lib/vpnVisibility'
import { useBackgroundTaskPoll } from '@/hooks/useBackgroundTaskPoll'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import { getConfigQuota } from '@/api/configs'
import {
  type SubscriberActions,
  createTgMePlanConfig,
  deleteTgMePlanConfig,
  getTgConfigFiles,
  getTgMeConfigs,
  getTgMeTask,
  redeemTgMeCode,
  sendTgConfig,
} from '@/tg-mini/api'
import { closedAccessCopy } from '@/lib/closedAccess'
import { protocolLabel } from '@/lib/vpnTypes'
import { formatDate } from '@/lib/datetime'
import { pluralRu } from '@/lib/plural'
import { ConnectCard, RequestStatus } from '@/tg-mini/components/SubscriberActions'
import { formatBytes } from '@/lib/trafficFormat'
import { cn } from '@/lib/utils'
import { openExternalLink } from '@/tg-mini/lib/shareDownloadLink'
import { lazyWithRetry } from '@/lib/lazyWithRetry'
import type {
  ClosedAccessView,
  InstallPlatform,
  SelfServiceQuota,
  TgMeConfig,
  TgMeConfigNode,
  TgMePlanName,
  TgMeStatus,
  TgMiniConfigFile,
} from '@/types'

// Admin screen names the protocols: its own chunk, requested only after sign-in (FE-46).
const AdminConfigs = lazyWithRetry(() => import('@/tg-mini/pages/AdminConfigs'))

function ConfigsSkeleton() {
  return (
    <div className="space-y-3" aria-busy="true" aria-label="Загрузка конфигов">
      <div className="tg-mini-skeleton" style={{ height: '2.5rem' }} />
      <div className="tg-mini-skeleton" style={{ height: '2.75rem' }} />
      {Array.from({ length: 4 }).map((_, index) => (
        <div key={index} className="tg-mini-skeleton tg-mini-skeleton-card" />
      ))}
    </div>
  )
}

export default function Configs({ devices = false }: { devices?: boolean }) {
  const { isAdmin } = useTgAuth()
  if (!isAdmin) return <UserConfigs key={String(devices)} devices={devices} />
  return (
    <Suspense fallback={<ConfigsSkeleton />}>
      <AdminConfigs />
    </Suspense>
  )
}

interface Feedback {
  tone: 'success' | 'error' | 'info'
  text: string
}

const PLAN_POLL_INTERVAL_MS = 2000
const PLAN_POLL_TIMEOUT_MS = 180_000

function FeedbackLine({ feedback }: { feedback: Feedback }) {
  return (
    <p
      role="status"
      className={cn(
        'text-xs',
        feedback.tone === 'error' && 'text-destructive',
        feedback.tone === 'success' && 'text-emerald-600 dark:text-emerald-400',
        feedback.tone === 'info' && 'text-muted-foreground',
      )}
    >
      {feedback.text}
    </p>
  )
}

function UserConfigs({ devices }: { devices: boolean }) {
  const [actions, setActions] = useState<SubscriberActions | null>(null)
  const { isAdmin, settings, features, featuresReady } = useTgAuth()
  const [configs, setConfigs] = useState<TgMeConfig[]>([])
  const [closedAccess, setClosedAccess] = useState<ClosedAccessView | null>(null)
  const [planNames, setPlanNames] = useState<TgMePlanName[]>([])
  const [planDelete, setPlanDelete] = useState<TgMePlanName | null>(null)
  const [planDeleting, setPlanDeleting] = useState(false)
  const [planFeedback, setPlanFeedback] = useState<Feedback | null>(null)
  const [quota, setQuota] = useState<SelfServiceQuota | null>(null)
  const [status, setStatus] = useState<TgMeStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [protocol, setProtocol] = useState<ProtocolFilter>('all')
  const [activeConfig, setActiveConfig] = useState<TgMeConfigNode & { clientName: string } | null>(null)
  const [files, setFiles] = useState<TgMiniConfigFile[]>([])
  const [selectedPath, setSelectedPath] = useState('')
  const [sheetLoading, setSheetLoading] = useState(false)
  const [actionLoading, setActionLoading] = useState(false)
  const [feedback, setFeedback] = useState<ConfigFeedback | null>(null)
  const [platform, setPlatform] = useState<InstallPlatform>(() => guessInstallPlatform())
  const [planAdding, setPlanAdding] = useState(false)
  const [redeemCode, setRedeemCode] = useState('')
  const [redeeming, setRedeeming] = useState(false)
  const [redeemFeedback, setRedeemFeedback] = useState<Feedback | null>(null)
  const { polling: planApplying, startPoll } = useBackgroundTaskPoll()

  const listRequest = useRef(0)
  const sheetRequest = useRef(0)

  const load = useCallback(async (options?: { silent?: boolean }) => {
    const request = ++listRequest.current
    const silent = options?.silent ?? false
    if (silent) {
      setRefreshing(true)
    } else {
      setLoading(true)
    }
    setError(null)
    try {
      const [data, quotaData] = await Promise.all([getTgMeConfigs(), getConfigQuota()])
      if (request !== listRequest.current) return
      setActions(data.subscriber_actions ?? null)
      setConfigs(data.configs)
      setClosedAccess(data.closed_access ?? null)
      setStatus(data.status ?? null)
      setPlanNames(data.plan_names ?? [])
      setQuota(quotaData)
    } catch (err) {
      if (request !== listRequest.current) return
      setError(err instanceof ApiError ? err.message : 'Ошибка загрузки')
    } finally {
      if (request === listRequest.current) {
        setLoading(false)
        setRefreshing(false)
      }
    }
  }, [])

  const policy = settings?.visible_vpn_profiles

  const availableProtocols = useMemo(() => featureEnabledProtocols(features), [features])

  const { openvpnEnabled, wireguardEnabled, awg2Enabled } = useMemo(
    () => ({
      openvpnEnabled:
        availableProtocols.includes('openvpn') &&
        isVpnTypeVisibleInPolicy('openvpn', policy, isAdmin),
      wireguardEnabled:
        availableProtocols.includes('wireguard') &&
        isVpnTypeVisibleInPolicy('wireguard', policy, isAdmin),
      awg2Enabled:
        availableProtocols.includes('amneziawg2') &&
        isVpnTypeVisibleInPolicy('amneziawg2', policy, isAdmin),
    }),
    [availableProtocols, isAdmin, policy],
  )

  const protocolOptions = useMemo(
    () =>
      protocolFiltersForPolicy(policy, isAdmin).filter(
        (option) => option === 'all' || availableProtocols.some((protocol) => protocol === option),
      ),
    [availableProtocols, isAdmin, policy],
  )

  useEffect(() => {
    void load()
    const onReturn = () => {
      if (document.visibilityState === 'visible') void load({ silent: true })
    }
    document.addEventListener('visibilitychange', onReturn)
    return () => document.removeEventListener('visibilitychange', onReturn)
  }, [load])

  useEffect(() => {
    if (protocol !== 'all' && !protocolOptions.includes(protocol)) {
      setProtocol('all')
    }
  }, [protocol, protocolOptions])

  const visibleGroups = useMemo(() => {
    return configs
      .map((group) => ({
        ...group,
        // Скрытый policy-протокол не должен попадать ни в счётчики, ни в бейджи.
        nodes: group.nodes.filter((node) => {
          const bucket = protocolFilterForVpnType(node.vpn_type)
          return bucket && protocolOptions.includes(bucket) && isVpnTypeVisibleInPolicy(node.vpn_type, policy, isAdmin)
        }),
      }))
      .filter((group) => group.nodes.length > 0)
  }, [configs, isAdmin, policy, protocolOptions])

  const matchedGroups = useMemo(() => visibleGroups.map((group) => {
    if (matchesSearchQuery(group.name, search)) return group
    return { ...group, nodes: group.nodes.filter((node) => matchesSearchQuery(node.node_label, search)) }
  }), [visibleGroups, search])

  const protocolCounts = useMemo(() => {
    const counts: Record<ProtocolFilter, number> = { all: 0, openvpn: 0, wireguard: 0, amneziawg2: 0 }
    for (const group of matchedGroups) {
      counts.all += group.nodes.length
      for (const node of group.nodes) {
        const bucket = protocolFilterForVpnType(node.vpn_type)
        if (bucket) counts[bucket] += 1
      }
    }
    return counts
  }, [matchedGroups])

  const filteredGroups = useMemo(() => matchedGroups.flatMap((group) => {
    const nodes = group.nodes.filter((node) => matchesProtocolFilter(node.vpn_type, protocol))
    return nodes.length ? [{ ...group, nodes }] : []
  }), [matchedGroups, protocol])
  const resultCount = protocolCounts[protocol]

  const resetFilters = () => {
    setSearch('')
    setProtocol('all')
  }

  const hasActiveFilters = search.trim().length > 0 || protocol !== 'all'
  const used = quota?.used ?? 0
  const limit = quota?.limit
  const unlimited = quota?.unlimited ?? false
  const quotaReached = limit != null && used >= limit
  const subscriptionExpired = quota?.subscription_expired === true
  const createDisabledByAdmin =
    quota ? !quota.can_create && !quotaReached && !subscriptionExpired : false
  const anyProtocolEnabled = openvpnEnabled || wireguardEnabled || awg2Enabled
  const canCreate =
    anyProtocolEnabled &&
    (quota?.can_create ?? true) &&
    (unlimited || (limit != null && used < limit))

  const openActions = async (entry: TgMeConfigNode & { clientName: string }) => {
    setActiveConfig(entry)
    setFeedback(null)
    setPlatform(guessInstallPlatform())
    const request = ++sheetRequest.current
    setFiles([])
    setSelectedPath('')
    if (features.qr_downloads === false) {
      setFeedback({ tone: 'error', text: 'Выдача профилей отключена администратором.' })
      setSheetLoading(false)
      return
    }
    setSheetLoading(true)
    try {
      const data = await getTgConfigFiles(entry.config_id)
      if (request !== sheetRequest.current) return
      setFiles(data.files)
      const { vpn, antizapret } = splitProfileFilesByRoute(data.files)
      const defaultFile = antizapret[0] ?? vpn[0] ?? data.files[0]
      setSelectedPath(defaultFile?.path || '')
    } catch (err) {
      if (request !== sheetRequest.current) return
      setFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Ошибка загрузки файлов',
      })
      setFiles([])
    } finally {
      if (request === sheetRequest.current) setSheetLoading(false)
    }
  }

  const closeSheet = () => {
    sheetRequest.current++
    setActionLoading(false)
    setSheetLoading(false)
    setActiveConfig(null)
    setFiles([])
    setSelectedPath('')
    setFeedback(null)
  }

  const handleSelectedPathChange = (path: string) => {
    setSelectedPath(path)
    setFeedback(null)
  }

  const handleSend = async (destination: 'self' | 'owner') => {
    if (!activeConfig || !selectedPath || features.qr_downloads === false) return
    const request = sheetRequest.current
    setActionLoading(true)
    setFeedback(null)
    try {
      const result = await sendTgConfig(activeConfig.config_id, {
        path: selectedPath,
        destination,
        platform,
      })
      if (request !== sheetRequest.current) return
      setFeedback({ tone: result.sent ? 'success' : 'error', text: result.message, sent: result.sent })
    } catch (err) {
      if (request !== sheetRequest.current) return
      setFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Ошибка отправки',
      })
    } finally {
      if (request === sheetRequest.current) setActionLoading(false)
    }
  }

  /** План применяется на серверах в фоне: итог показываем, когда задача закончилась. */
  const watchPlanTask = (taskId: string, progress: string, done: string) => {
    setPlanFeedback({ tone: 'info', text: progress })
    startPoll(taskId, {
      fetchTask: getTgMeTask,
      showProgress: false,
      intervalMs: PLAN_POLL_INTERVAL_MS,
      timeoutMs: PLAN_POLL_TIMEOUT_MS,
      onComplete: () => {
        setPlanFeedback({ tone: 'success', text: done })
        void load({ silent: true })
      },
      onError: (task, message) => {
        setPlanFeedback(
          task?.status === 'failed'
            ? { tone: 'error', text: message }
            : { tone: 'info', text: 'Изменения ещё применяются. Обновите список через минуту.' },
        )
        void load({ silent: true })
      },
    })
  }

  const handlePlanAdd = async () => {
    setPlanAdding(true)
    setPlanFeedback(null)
    try {
      const { task_id } = await createTgMePlanConfig()
      watchPlanTask(task_id, 'Создаём конфиг на серверах…', 'Конфиг добавлен')
    } catch (err) {
      setPlanFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Ошибка добавления конфига',
      })
    } finally {
      setPlanAdding(false)
    }
  }

  const handlePlanDelete = async () => {
    if (!planDelete || planDeleting) return
    setPlanDeleting(true)
    setPlanFeedback(null)
    try {
      const { task_id } = await deleteTgMePlanConfig(planDelete.index, true)
      watchPlanTask(
        task_id,
        `Удаляем «${planDelete.name}» с серверов…`,
        `Имя «${planDelete.name}» удалено`,
      )
      setPlanDelete(null)
    } catch (err) {
      setPlanFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Не удалось удалить имя',
      })
    } finally {
      setPlanDeleting(false)
    }
  }

  const handleConfigDeleted = () => {
    closeSheet()
    void load({ silent: true })
  }

  const handleConfigUpdated = () => {
    void load({ silent: true })
  }

  const handleRedeem = async () => {
    const code = redeemCode.trim()
    if (!code || redeeming) return
    setRedeeming(true)
    setRedeemFeedback(null)
    try {
      const result = await redeemTgMeCode(code)
      setRedeemCode('')
      const deadlines = Object.entries(result.access_until_by_protocol ?? {})
        .filter(([protocol]) => protocolOptions.some(option => option === protocol))
        .map(([protocol, until]) => protocolLabel(protocol) + ' · ' + (until ? 'до ' + formatDate(until) : 'бессрочно'))
      setRedeemFeedback({
        tone: 'success',
        text: ['Ключ принят', ...deadlines].join(' · '),
      })
      void load({ silent: true })
    } catch (err) {
      setRedeemFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Не удалось активировать ключ',
      })
    } finally {
      setRedeeming(false)
    }
  }

  if (featuresReady === false || (loading && configs.length === 0)) {
    return <ConfigsSkeleton />
  }

  const nodeCount = visibleGroups.reduce((count, group) => count + group.nodes.length, 0)
  const quotaLabel = !quota ? '' : unlimited || limit == null ? String(used) : used + ' из ' + limit
  const downloads = features.qr_downloads !== false
  const deviceUrl = actions?.device_url
  const accessCopy = closedAccessCopy(closedAccess)
  // t.me-ссылка на бота: открываем через Telegram WebApp API (в WebView обычный <a> не работает).
  const contactUrl = closedAccess?.contact_url ?? null
  // Deep-link в бота: ?start=chat включает режим переписки, ?start=pay создаёт заявку с чеком.
  const chatUrl = contactUrl && features.user_messaging !== false ? `${contactUrl}?start=chat` : null
  const payUrl = actions ? actions.pay_url : accessCopy?.canPay && contactUrl ? contactUrl + '?start=pay' : null
  const canRedeem = features.unlock_codes !== false && (actions?.can_redeem ?? accessCopy?.canRedeem)

  const statusAccessLabel = !status
    ? null
    : status.suspended
      ? 'Приостановлен'
      : status.access_expired
        ? `Истёк${status.access_until ? ` ${formatDate(status.access_until)}` : ''}`
        : status.access_until
          ? `до ${formatDate(status.access_until)}`
          : 'Бессрочно'
  const statusAccessTone =
    status && (status.suspended || status.access_expired)
      ? 'text-destructive'
      : status && status.access_days_left != null && status.access_days_left <= 7
        ? 'text-amber-700 dark:text-amber-400'
        : ''
  const trafficLimit = status?.traffic_limit_bytes ?? null
  const trafficConsumed = status?.traffic_consumed_bytes ?? 0
  const trafficLeft = status?.traffic_bytes_left ?? null
  const trafficPercent =
    trafficLimit && trafficLimit > 0 ? Math.min((trafficConsumed / trafficLimit) * 100, 100) : 0
  const statusTrafficBarClass = status?.traffic_limit_exceeded
    ? 'bg-destructive'
    : trafficPercent >= 80
      ? 'bg-amber-500'
      : 'bg-primary'

  return (
    <div className="tg-mini-dashboard mc-page space-y-3">
      <MiniPageHeader
        title={devices ? 'Устройства' : 'Мой VPN'}
        subtitle={devices && quotaLabel ? 'Использовано устройств · ' + quotaLabel : undefined}
        onRefresh={() => void load({ silent: true })}
        refreshing={refreshing}
      />

      {!devices && status && (
        <Card className="mc-summary">
          <CardContent className="p-0">
            <div className="mc-stat">
              <span><CalendarDays size={16} aria-hidden />Доступ</span>
              <div>
                <strong className={statusAccessTone}>{statusAccessLabel}</strong>
                {!status.suspended && !status.access_expired && status.access_until && status.access_days_left != null && (
                  <small>Осталось {status.access_days_left} дн.</small>
                )}
                {status.suspend_reason && <small>{status.suspend_reason}</small>}
              </div>
            </div>
            <div className="mc-stat">
              <span><Activity size={16} aria-hidden />Трафик</span>
              <div>
                <strong>
                  {trafficLimit ? formatBytes(trafficConsumed) + ' из ' + formatBytes(trafficLimit) : 'Без лимита'}
                </strong>
                {status.traffic_limit_exceeded ? (
                  <small className="text-destructive">Лимит исчерпан</small>
                ) : trafficLimit && trafficLeft != null ? (
                  <small>Осталось {formatBytes(trafficLeft)}</small>
                ) : null}
              </div>
              {!!trafficLimit && (
                <div
                  role="meter"
                  aria-label="Использовано трафика"
                  aria-valuenow={Math.round(trafficPercent)}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  className="mc-track"
                >
                  <div
                    className={cn('h-full rounded-full', statusTrafficBarClass)}
                    style={{ width: `${trafficPercent}%` }}
                  />
                </div>
              )}
            </div>
          </CardContent>
        </Card>
      )}

      {error && <MiniLoadError error={error} onRetry={() => void load()} retrying={loading} />}
      {!devices && !error && (
        <>
          {accessCopy && (
            <div className={cn('tg-mini-feedback', accessCopy.tone === 'danger' ? 'is-error' : 'is-info')} role="status">
              <div className="space-y-2">
                <p className="text-sm font-medium">{accessCopy.title}</p>
                {accessCopy.canContact && chatUrl && (
                  <Button variant="outline" onClick={() => openExternalLink(chatUrl)}>Написать администратору</Button>
                )}
              </div>
            </div>
          )}
          <ConnectCard groups={visibleGroups} downloads={downloads} quotaLabel={quotaLabel}
            onConnect={entry => void openActions(entry)} />
          {(canRedeem || payUrl || actions?.renew) && (
            <Card>
              <CardContent className="px-4 py-2">
                <details className="subscriber-renew" open={Boolean(accessCopy || actions?.renew?.state === 'pending')}>
                  <summary><KeyRound size={17} aria-hidden />Продление доступа<ChevronRight size={16} aria-hidden /></summary>
                  <div className="space-y-3 pb-2">
                    <RequestStatus request={actions?.renew} />
                    {canRedeem && (
                      <form className="flex items-center gap-2" onSubmit={event => {
                        event.preventDefault()
                        void handleRedeem()
                      }}>
                        <Input value={redeemCode} onChange={event => setRedeemCode(event.target.value)}
                          placeholder="Введите ключ" autoComplete="off" spellCheck={false} aria-label="Ключ продления" />
                        <Button type="submit" disabled={redeeming || !redeemCode.trim()}>
                          {redeeming ? 'Проверка…' : 'Продлить'}
                        </Button>
                      </form>
                    )}
                    {payUrl && (
                      <Button className="w-full" variant="outline" onClick={() => openExternalLink(payUrl)}>
                        Отправить чек в боте
                      </Button>
                    )}
                  </div>
                </details>
              </CardContent>
            </Card>
          )}
          {redeemFeedback && <FeedbackLine feedback={redeemFeedback} />}
          <PortalLinkCard />
        </>
      )}

      {devices && !error && (
        <>
          {planFeedback && !planDelete && <FeedbackLine feedback={planFeedback} />}

          {!isAdmin && canCreate && (
            <Button type="button" className="w-full gap-2" onClick={handlePlanAdd} disabled={planAdding || planApplying || planDeleting || !!planDelete}>
              <Plus size={18} aria-hidden />
              {planAdding || planApplying ? 'Применяем изменения…' : 'Добавить устройство'}
            </Button>
          )}

          {!isAdmin && !canCreate && !error && (
            <p className="text-xs text-muted-foreground">
              {!anyProtocolEnabled
                ? 'Нет доступных протоколов.'
                : subscriptionExpired
                  ? <a href="#/" className="text-primary">Доступ истёк · Перейти к продлению</a>
                  : createDisabledByAdmin
                    ? 'Самостоятельное добавление отключено.'
                    : 'Лимит устройств исчерпан.'}
            </p>
          )}

          <RequestStatus request={actions?.device} />
          {!canCreate && deviceUrl && !subscriptionExpired && anyProtocolEnabled && (
            <Button className="w-full" variant="outline" onClick={() => openExternalLink(deviceUrl)}>
              Запросить устройство в боте
            </Button>
          )}

          {(nodeCount > 1 || hasActiveFilters) && (
            <>
              <MiniListToolbar
                search={search}
                onSearchChange={setSearch}
                searchPlaceholder="Имя или сервер"
                protocol={protocol}
                onProtocolChange={setProtocol}
                protocolCounts={protocolCounts}
                protocolOptions={protocolOptions}
              />

              {hasActiveFilters && (
                <div className="mc-results">
                  <span role="status">Найдено {resultCount} из {nodeCount}</span>
                  <button type="button" onClick={resetFilters}>Сбросить</button>
                </div>
              )}
            </>
          )}

          {!error && visibleGroups.length === 0 ? (
            <div className="tg-mini-filter-empty">
              <FileKey size={22} className="text-muted-foreground" aria-hidden />
              <p className="text-sm font-medium">Пока нет профилей</p>
              <p className="text-xs text-muted-foreground">
                {canCreate ? 'Добавьте первое устройство' : 'Профили появятся после выдачи доступа'}
              </p>
            </div>
          ) : !error && !resultCount ? (
            <div className="tg-mini-filter-empty">
              <Search size={20} className="text-muted-foreground" aria-hidden />
              <p className="text-sm font-medium">Ничего не найдено</p>
              <p className="text-xs text-muted-foreground">Измените поиск или сбросьте фильтр</p>
            </div>
          ) : (
            <>
              {filteredGroups.map((group) => (
                <Card key={group.name} className="tg-mini-config-card mc-list">
                  <CardContent className="p-0">
                    <div className="mc-group">
                      <FileKey size={18} aria-hidden />
                      <h3>{group.name}</h3>
                      <span>
                        {group.nodes.length} {pluralRu(group.nodes.length, ['профиль', 'профиля', 'профилей'])}
                      </span>
                    </div>
                    {group.nodes.map((entry) => (
                      <button
                        key={entry.config_id}
                        type="button"
                        disabled={!downloads && !settings?.can_manage_configs}
                        className="mc-row"
                        onClick={() => void openActions({ ...entry, clientName: group.name })}
                      >
                        <Server className="text-muted-foreground" size={16} aria-hidden />
                        <span className="mc-name">
                          <span className="sr-only">{group.name} · </span>
                          {entry.node_label}
                        </span>
                        <ProtocolBadge protocol={entry.vpn_type} />
                        <ChevronRight className="text-muted-foreground" size={17} aria-hidden />
                      </button>
                    ))}
                  </CardContent>
                </Card>
              ))}
            </>
          )}

          {planNames.length > 0 && (
            <Card>
              <CardContent className="space-y-2 p-3">
                <h3 className="text-sm font-semibold">Управление устройствами</h3>
                <div className="mc-plan">
                  {planNames.map((item) => (
                    <span
                      key={item.index}
                      className="mc-plan-name"
                    >
                      <span>{item.name}</span>
                      {quota?.can_manage !== false && (
                        <button
                          type="button"
                          aria-label={`Удалить имя ${item.name}`}
                          className="inline-flex h-11 w-11 shrink-0 items-center justify-center text-muted-foreground hover:text-destructive"
                          disabled={planAdding || planDeleting || planApplying}
                          onClick={() => {
                            setPlanDelete(item)
                            setPlanFeedback(null)
                          }}
                        >
                          <Trash2 size={14} aria-hidden />
                        </button>
                      )}
                    </span>
                  ))}
                </div>
                {planDelete && (
                  <div className="space-y-2 rounded-md border border-destructive/40 p-3 [overflow-wrap:anywhere]">
                    {planFeedback && <FeedbackLine feedback={planFeedback} />}
                    <p className="text-xs">Удалить имя «{planDelete.name}» и его файлы на всех серверах? Подключиться с ними больше не получится.</p>
                    <div className="flex gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="destructive"
                        disabled={planDeleting}
                        onClick={() => void handlePlanDelete()}
                      >
                        {planDeleting ? 'Удаление…' : 'Удалить'}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={planDeleting}
                        onClick={() => {
                          setPlanDelete(null)
                          setPlanFeedback(null)
                        }}
                      >
                        Отмена
                      </Button>
                    </div>
                  </div>
                )}
              </CardContent>
            </Card>
          )}

        </>
      )}

      <ConfigActionDialog
        downloads={downloads}
        config={
          activeConfig
            ? {
                id: activeConfig.config_id,
                client_name: activeConfig.clientName,
                vpn_type: activeConfig.vpn_type,
                is_mine: true,
              }
            : null
        }
        files={downloads ? files : []}
        selectedPath={selectedPath}
        onSelectedPathChange={handleSelectedPathChange}
        platform={platform}
        onPlatformChange={setPlatform}
        loading={sheetLoading}
        actionLoading={actionLoading}
        feedback={feedback}
        isForeignConfig={false}
        ownerLabel={null}
        canManage={Boolean(settings?.can_manage_configs)}
        isAdmin={isAdmin}
        users={[]}
        onClose={closeSheet}
        onSend={(destination) => void handleSend(destination)}
        onConfigDeleted={handleConfigDeleted}
        onConfigUpdated={handleConfigUpdated}
      />
    </div>
  )
}
