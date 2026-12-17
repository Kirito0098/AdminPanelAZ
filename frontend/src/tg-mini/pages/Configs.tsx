import { Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import { ChevronRight, FileKey, KeyRound, Plus, Search, Trash2 } from 'lucide-react'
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
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import { getConfigQuota } from '@/api/configs'
import {
  createTgMePlanConfig,
  deleteTgMePlanConfig,
  getTgConfigFiles,
  getTgMeConfigs,
  redeemTgMeCode,
  sendTgConfig,
} from '@/tg-mini/api'
import { closedAccessCopy } from '@/lib/closedAccess'
import { formatDate } from '@/lib/datetime'
import { pluralRu } from '@/lib/plural'
import { configsSubtitle } from '@/tg-mini/lib/subtitles'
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

export default function Configs() {
  const { isAdmin } = useTgAuth()
  if (!isAdmin) return <UserConfigs />
  return (
    <Suspense fallback={<ConfigsSkeleton />}>
      <AdminConfigs />
    </Suspense>
  )
}

function UserConfigs() {
  const { isAdmin, settings, features } = useTgAuth()
  const [configs, setConfigs] = useState<TgMeConfig[]>([])
  const [closedAccess, setClosedAccess] = useState<ClosedAccessView | null>(null)
  const [planNames, setPlanNames] = useState<TgMePlanName[]>([])
  const [planDelete, setPlanDelete] = useState<TgMePlanName | null>(null)
  const [planDeleting, setPlanDeleting] = useState(false)
  const [planFeedback, setPlanFeedback] = useState<{ tone: 'success' | 'error'; text: string } | null>(null)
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

  const load = useCallback(async (options?: { silent?: boolean }) => {
    const silent = options?.silent ?? false
    if (silent) {
      setRefreshing(true)
    } else {
      setLoading(true)
    }
    setError(null)
    try {
      const [data, quotaData] = await Promise.all([getTgMeConfigs(), getConfigQuota()])
      setConfigs(data.configs)
      setClosedAccess(data.closed_access ?? null)
      setStatus(data.status ?? null)
      setPlanNames(data.plan_names ?? [])
      setQuota(quotaData)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Ошибка загрузки')
    } finally {
      setLoading(false)
      setRefreshing(false)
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
        nodes: group.nodes.filter((node) => isVpnTypeVisibleInPolicy(node.vpn_type, policy, isAdmin)),
      }))
      .filter((group) => group.nodes.length > 0)
  }, [configs, isAdmin, policy])

  const allNodes = useMemo(
    () =>
      visibleGroups.flatMap((g) =>
        g.nodes.map((n) => ({ ...n, clientName: g.name })),
      ),
    [visibleGroups],
  )

  const protocolCounts = useMemo(() => {
    const counts: Record<ProtocolFilter, number> = {
      all: allNodes.length,
      openvpn: 0,
      wireguard: 0,
      amneziawg2: 0,
    }
    for (const node of allNodes) {
      const bucket = protocolFilterForVpnType(node.vpn_type)
      if (bucket) counts[bucket] += 1
    }
    return counts
  }, [allNodes])

  const filteredNodes = useMemo(() => {
    const q = search.trim()
    return allNodes.filter((n) => {
      if (protocol !== 'all' && !matchesProtocolFilter(n.vpn_type, protocol)) return false
      if (!q) return true
      return matchesSearchQuery(n.clientName, q)
    })
  }, [allNodes, protocol, search])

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
    setSheetLoading(true)
    try {
      const data = await getTgConfigFiles(entry.config_id)
      setFiles(data.files)
      const { vpn, antizapret } = splitProfileFilesByRoute(data.files)
      const defaultFile = vpn[0] ?? antizapret[0] ?? data.files[0]
      setSelectedPath(defaultFile?.path || '')
    } catch (err) {
      setFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Ошибка загрузки файлов',
      })
      setFiles([])
    } finally {
      setSheetLoading(false)
    }
  }

  const closeSheet = () => {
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
    if (!activeConfig || !selectedPath) return
    setActionLoading(true)
    setFeedback(null)
    try {
      const result = await sendTgConfig(activeConfig.config_id, {
        path: selectedPath,
        destination,
        platform,
      })
      setFeedback({ tone: 'success', text: result.message, sent: result.sent })
    } catch (err) {
      setFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Ошибка отправки',
      })
    } finally {
      setActionLoading(false)
    }
  }

  const handlePlanAdd = async () => {
    setPlanAdding(true)
    try {
      await createTgMePlanConfig()
      void load({ silent: true })
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Ошибка добавления конфига')
    } finally {
      setPlanAdding(false)
    }
  }

  const handlePlanDelete = async () => {
    if (!planDelete || planDeleting) return
    setPlanDeleting(true)
    setPlanFeedback(null)
    try {
      await deleteTgMePlanConfig(planDelete.index, true)
      setPlanFeedback({ tone: 'success', text: `Имя «${planDelete.name}» удалено` })
      setPlanDelete(null)
      void load({ silent: true })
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
    setFeedback(null)
    try {
      const result = await redeemTgMeCode(code)
      setRedeemCode('')
      setFeedback({
        tone: 'success',
        text: `Ключ принят: доступ продлён на ${result.grant_days} дн.`,
      })
      void load({ silent: true })
    } catch (err) {
      setFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Не удалось активировать ключ',
      })
    } finally {
      setRedeeming(false)
    }
  }

  if (loading && configs.length === 0) {
    return <ConfigsSkeleton />
  }

  const nodeCount = allNodes.length
  const groupCount = visibleGroups.length
  const accessCopy = closedAccessCopy(closedAccess)
  // t.me-ссылка на бота: открываем через Telegram WebApp API (в WebView обычный <a> не работает).
  const contactUrl = closedAccess?.contact_url ?? null
  // Deep-link в бота: ?start=chat включает режим переписки, ?start=pay создаёт заявку с чеком.
  const chatUrl = contactUrl ? `${contactUrl}?start=chat` : null
  const payUrl = contactUrl ? `${contactUrl}?start=pay` : null

  const statusAccessLabel = !status
    ? null
    : status.suspended
      ? 'Приостановлен'
      : status.access_expired
        ? `Истёк${status.access_until ? ` ${formatDate(status.access_until)}` : ''}`
        : status.access_until
          ? `до ${formatDate(status.access_until)} · осталось ${status.access_days_left ?? 0} дн.`
          : 'Бессрочно'
  const statusAccessTone =
    status && (status.suspended || status.access_expired)
      ? 'text-destructive'
      : status && status.access_days_left != null && status.access_days_left <= 7
        ? 'text-amber-600 dark:text-amber-400'
        : ''
  const trafficLimit = status?.traffic_limit_bytes ?? null
  const trafficConsumed = status?.traffic_consumed_bytes ?? 0
  const trafficLeft = status?.traffic_bytes_left ?? null
  const trafficPercent =
    trafficLimit && trafficLimit > 0 ? Math.min((trafficConsumed / trafficLimit) * 100, 100) : 0
  const statusTrafficLabel = !status
    ? null
    : trafficLimit
      ? `${formatBytes(trafficConsumed)} из ${formatBytes(trafficLimit)}${
          trafficLeft != null ? ` · осталось ${formatBytes(trafficLeft)}` : ''
        }`
      : 'Без лимита'
  const statusTrafficBarClass = status?.traffic_limit_exceeded
    ? 'bg-destructive'
    : trafficPercent >= 80
      ? 'bg-amber-500'
      : 'bg-primary'

  return (
    <div className="tg-mini-dashboard space-y-3">
      <MiniPageHeader
        title="Конфиги"
        subtitle={
          nodeCount > 0 ? configsSubtitle(nodeCount, groupCount) : 'Создайте или получите конфиг'
        }
        onRefresh={() => void load({ silent: true })}
        refreshing={refreshing}
      />

      {status && (
        <Card>
          <CardContent className="space-y-2 p-3">
            <div className="flex items-center justify-between gap-2 text-sm">
              <span className="text-muted-foreground">Доступ</span>
              <span className={cn('font-medium', statusAccessTone)}>{statusAccessLabel}</span>
            </div>
            {status.suspend_reason ? (
              <p className="text-xs text-muted-foreground">Причина: {status.suspend_reason}</p>
            ) : null}
            <div className="flex items-center justify-between gap-2 text-sm">
              <span className="text-muted-foreground">Трафик</span>
              <span className="font-medium">{statusTrafficLabel}</span>
            </div>
            {trafficLimit ? (
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className={cn('h-full rounded-full', statusTrafficBarClass)}
                  style={{ width: `${trafficPercent}%` }}
                />
              </div>
            ) : null}
          </CardContent>
        </Card>
      )}

      <PortalLinkCard />

      {accessCopy && closedAccess && (
        <div
          className={cn(
            'tg-mini-feedback',
            accessCopy.tone === 'danger' ? 'is-error' : 'is-info',
          )}
          role="status"
        >
          <KeyRound size={18} className="shrink-0" aria-hidden />
          <div className="min-w-0 flex-1 space-y-2">
            <p className="text-sm font-medium leading-snug">{accessCopy.title}</p>
            {accessCopy.description && (
              <p className="text-xs leading-snug text-muted-foreground">{accessCopy.description}</p>
            )}
            {accessCopy.canRedeem && (
              <div className="flex flex-col gap-2 sm:flex-row">
                <Input
                  value={redeemCode}
                  onChange={(e) => setRedeemCode(e.target.value)}
                  placeholder="Введите unlock-ключ"
                  autoComplete="off"
                  spellCheck={false}
                  aria-label="Unlock-ключ продления"
                />
                <Button type="button" onClick={handleRedeem} disabled={redeeming || !redeemCode.trim()}>
                  {redeeming ? 'Проверка…' : 'Продлить'}
                </Button>
              </div>
            )}
            {accessCopy.canContact && chatUrl && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => openExternalLink(chatUrl)}
              >
                Написать администратору
              </Button>
            )}
            {accessCopy.canPay && payUrl && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => openExternalLink(payUrl)}
              >
                Оплатить и прислать чек
              </Button>
            )}
            {accessCopy.canRequest && chatUrl && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => openExternalLink(chatUrl)}
              >
                Запросить продление
              </Button>
            )}
          </div>
        </div>
      )}

      {planNames.length > 0 && (
        <Card>
          <CardContent className="space-y-2 p-3">
            <p className="text-xs font-medium text-muted-foreground">Имена в плане</p>
            <div className="flex flex-wrap gap-2">
              {planNames.map((item) => (
                <span
                  key={item.index}
                  className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-xs"
                >
                  {item.name}
                  {quota?.can_manage !== false && (
                    <button
                      type="button"
                      aria-label={`Удалить имя ${item.name}`}
                      className="text-muted-foreground hover:text-destructive"
                      disabled={planDeleting}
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
              <div className="space-y-2 rounded-md border border-destructive/40 p-2">
                <p className="text-xs">Удалить имя «{planDelete.name}» и его конфиги на узлах?</p>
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
                    onClick={() => setPlanDelete(null)}
                  >
                    Отмена
                  </Button>
                </div>
              </div>
            )}
            {planFeedback && (
              <p
                role="status"
                className={
                  planFeedback.tone === 'error'
                    ? 'text-xs text-destructive'
                    : 'text-xs text-emerald-600 dark:text-emerald-400'
                }
              >
                {planFeedback.text}
              </p>
            )}
          </CardContent>
        </Card>
      )}

      {!isAdmin && canCreate && (
        <Button type="button" className="w-full gap-2" onClick={handlePlanAdd} disabled={planAdding}>
          <Plus size={18} aria-hidden />
          {planAdding ? 'Добавление…' : 'Добавить конфиг'}
        </Button>
      )}

      {!isAdmin && !canCreate && (
        <p className="text-xs text-muted-foreground">
          {createDisabledByAdmin
            ? 'Создание новых конфигов отключено администратором.'
            : subscriptionExpired
              ? 'Срок доступа истёк — обратитесь к администратору для продления.'
              : 'Запросите ещё конфиг у администратора.'}
        </p>
      )}

      {quota && !unlimited && (
        <p className="text-xs text-muted-foreground">
          Лимит: {used} из {limit} имён{quotaReached ? ' — лимит достигнут' : ''}
        </p>
      )}

      {error && <MiniLoadError error={error} onRetry={() => void load()} retrying={loading} />}

      {allNodes.length > 0 && (
        <>
          <MiniListToolbar
            search={search}
            onSearchChange={setSearch}
            searchPlaceholder="Поиск по имени…"
            protocol={protocol}
            onProtocolChange={setProtocol}
            protocolCounts={protocolCounts}
            protocolOptions={protocolOptions}
          />

          {hasActiveFilters && (
            <p className="tg-mini-results-meta">
              Показано {filteredNodes.length}
              {filteredNodes.length !== allNodes.length ? ` из ${allNodes.length}` : ''}
            </p>
          )}
        </>
      )}

      {!error && visibleGroups.length === 0 ? (
        <div className="tg-mini-filter-empty">
          <FileKey size={22} className="text-muted-foreground" aria-hidden />
          <p className="text-sm font-medium">Нет конфигов</p>
          <p className="text-xs text-muted-foreground">
            {canCreate ? 'Добавьте первый конфиг кнопкой выше' : 'Конфиги появятся после создания в панели'}
          </p>
        </div>
      ) : !error && filteredNodes.length === 0 ? (
        <div className="tg-mini-filter-empty">
          <Search size={20} className="text-muted-foreground" aria-hidden />
          <p className="text-sm font-medium">Ничего не найдено</p>
          <p className="text-xs text-muted-foreground">Измените поиск или сбросьте фильтр</p>
          <Button type="button" variant="outline" size="sm" className="mt-1" onClick={resetFilters}>
            Сбросить
          </Button>
        </div>
      ) : (
        <>
          {visibleGroups.map((group) => {
            const visibleNodes = group.nodes.filter((n) =>
              protocol === 'all' || matchesProtocolFilter(n.vpn_type, protocol),
            )
            if (visibleNodes.length === 0) return null
            return (
              <Card key={group.name} className="tg-mini-config-card">
                <CardContent className="p-0">
                  <div className="flex w-full items-center justify-between gap-3 p-3 border-b border-border/80">
                    <div className="min-w-0">
                      <span className="font-medium truncate">{group.name}</span>
                      <p className="text-xs text-muted-foreground">
                        {visibleNodes.length} {pluralRu(visibleNodes.length, ['узел', 'узла', 'узлов'])}
                      </p>
                    </div>
                  </div>
                  <div className="divide-y divide-border/80">
                    {visibleNodes.map((entry) => (
                      <button
                        key={`${group.name}-${entry.config_id}`}
                        type="button"
                        className="flex w-full items-center justify-between gap-3 p-3 text-left hover:bg-muted/50"
                        onClick={() => void openActions({ ...entry, clientName: group.name })}
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-medium">{entry.node_label}</span>
                            <ProtocolBadge protocol={entry.vpn_type} />
                          </div>
                          <p className="mt-1 text-xs text-muted-foreground">
                            узел ID {entry.node_id} · конфиг #{entry.config_id}
                          </p>
                        </div>
                        <ChevronRight size={18} className="shrink-0 text-muted-foreground" aria-hidden />
                      </button>
                    ))}
                  </div>
                </CardContent>
              </Card>
            )
          })}
        </>
      )}

      <ConfigActionDialog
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
        files={files}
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
