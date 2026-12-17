import { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Download,
  FileKey,
  Loader2,
  Plus,
  RefreshCw,
  Shield,
  Upload,
  Users,
  Wifi,
} from 'lucide-react'
import {
  ApiError,
  downloadConfigsExport,
  getClientPolicies,
  getConfigProfileFiles,
  getConfigQuota,
  getConfigs,
  getAwg2Health,
  getEffectiveVisibleVpnProfiles,
  getMonitoring,
  getUsers,
  importConfigsCsv,
  syncConfigs,
} from '@/api/client'
import { downloadUserConfigFile } from '@/api/users'
import { buildDashboardSummary } from '@/lib/dashboardSummary'
import { formatDate } from '@/lib/datetime'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import { DOCS } from '@/lib/docsUrls'
import ConfigCardsSection from '@/components/dashboard/ConfigCardsSection'
import CreateClientDialog from '@/components/dashboard/CreateClientDialog'
import { parseContentDispositionFilename } from '@/lib/profileDownloadName'
import { triggerFileDownload } from '@/lib/triggerFileDownload'
import MetricCard from '@/components/noc/MetricCard'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import SettingsAlert from '@/components/settings/SettingsAlert'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import { Button } from '@/components/ui/button'
import ToolbarButton from '@/components/shared/ToolbarButton'
import { NodeBadge } from '@/components/NodeSelector'
import { useAuth } from '@/context/AuthContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { useBackgroundTaskPoll } from '@/hooks/useBackgroundTaskPoll'
import { buildClientConnectionMap, type ClientConnectionMap } from '@/lib/configCardUtils'
import {
  loadClientsTrafficPeriod,
  saveClientsTrafficPeriod,
  type ClientsTrafficPeriod,
} from '@/lib/clientsTrafficPeriod'
import { cn } from '@/lib/utils'
import { protocolLabel } from '@/lib/vpnTypes'
import type {
  ClientPoliciesResponseEntry,
  DashboardSummary,
  SelfServiceQuota,
  User,
  VisibleVpnProfilesPolicy,
  VpnConfig,
} from '@/types'

/** Стабильные ключи плейсхолдеров скелетона: без индексов массива в key. */
const SKELETON_TABS = ['tab-1', 'tab-2', 'tab-3', 'tab-4']
const SKELETON_CARDS = ['card-1', 'card-2', 'card-3', 'card-4', 'card-5', 'card-6']

export default function DashboardPage() {
  const { user } = useAuth()
  const { isEnabled } = useFeatureModules()
  const [visibilityPolicy, setVisibilityPolicy] = useState<VisibleVpnProfilesPolicy | null>(null)
  const openvpnEnabled =
    isEnabled('openvpn') &&
    (user?.role === 'admin' || visibilityPolicy == null || visibilityPolicy.protocols.includes('openvpn')) &&
    (user?.role === 'admin' ||
      visibilityPolicy == null ||
      (visibilityPolicy.openvpn_groups?.length ?? 0) > 0)
  const wireguardEnabled =
    (isEnabled('wireguard') || isEnabled('amneziawg')) &&
    (user?.role === 'admin' ||
      visibilityPolicy == null ||
      visibilityPolicy.protocols.includes('wireguard') ||
      visibilityPolicy.protocols.includes('amneziawg'))
  const awg2ToggleOn = isEnabled('awg2')
  const awg2Visible =
    awg2ToggleOn &&
    (user?.role === 'admin' ||
      visibilityPolicy == null ||
      visibilityPolicy.protocols.includes('amneziawg2'))
  const { activeNode, loading: nodeLoading } = useNode()
  const activeNodeId = activeNode?.id ?? null
  // Ответы, начатые для прежнего активного узла, к новому не применяются.
  const requests = useLatestRequest(activeNodeId)
  const haReplicaReadonly = useHaReplicaReadonly()
  const { success, error: notifyError, warning: notifyWarning, info: notifyInfo } = useNotifications()
  const { startGlobal, doneGlobal, withInline } = useProgress()
  const { task: importTask, polling: importPolling, startPoll: startImportPoll } = useBackgroundTaskPoll()
  const csvInputRef = useRef<HTMLInputElement>(null)
  const [csvExporting, setCsvExporting] = useState(false)
  const [csvImporting, setCsvImporting] = useState(false)
  const [configs, setConfigs] = useState<VpnConfig[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [loadingFiles, setLoadingFiles] = useState(false)
  const [summaryLoading, setSummaryLoading] = useState(true)
  const [showForm, setShowForm] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [awg2Installed, setAwg2Installed] = useState(false)
  const [summary, setSummary] = useState<DashboardSummary | null>(null)
  const [policies, setPolicies] = useState<Record<string, ClientPoliciesResponseEntry>>({})
  const [trafficPeriod, setTrafficPeriod] = useState<ClientsTrafficPeriod>(() =>
    loadClientsTrafficPeriod(),
  )
  const [connectionMap, setConnectionMap] = useState<ClientConnectionMap | null>(null)
  const [panelUsers, setPanelUsers] = useState<User[]>([])
  const [quota, setQuota] = useState<SelfServiceQuota | null>(null)
  const isAdmin = user?.role === 'admin'
  const awg2CreateEnabled = awg2Visible && awg2Installed
  const dialogAwg2Installed = isAdmin
    ? activeNode?.awg2_installed === true
    : awg2Installed
  // Hide create when can_create is false (flag off, quota exhausted or subscription expired).
  const subscriptionExpired = !isAdmin && quota?.subscription_expired === true
  const createBlocked = !isAdmin && quota != null && !quota.can_create
  const canCreateClient = (openvpnEnabled || wireguardEnabled || awg2CreateEnabled) && !createBlocked
  const quotaReached =
    createBlocked && !subscriptionExpired && quota != null && !quota.unlimited
  const createDisabledByAdmin =
    createBlocked && !subscriptionExpired && quota != null && quota.unlimited

  useEffect(() => {
    void getEffectiveVisibleVpnProfiles()
      .then((data) => setVisibilityPolicy(data.policy))
      .catch(() => setVisibilityPolicy(null))
  }, [user?.id])

  useEffect(() => {
    if (!awg2ToggleOn) {
      setAwg2Installed(false)
      return
    }
    // Health is admin-only; users with visibility rely on backend 409 if layer missing.
    if (!isAdmin) {
      setAwg2Installed(true)
      return
    }
    if (nodeLoading) return
    let cancelled = false
    void getAwg2Health()
      .then((health) => {
        if (!cancelled) setAwg2Installed(Boolean(health.installed))
      })
      .catch(() => {
        if (!cancelled) setAwg2Installed(false)
      })
    return () => {
      cancelled = true
    }
  }, [awg2ToggleOn, isAdmin, nodeLoading, activeNode?.id])

  const nodeOffline = activeNode?.status === 'offline'
  const nodeUnknown = activeNode?.status === 'unknown'

  const loadProfileFiles = async (configsData: VpnConfig[], isCurrent: () => boolean) => {
    if (configsData.length === 0) return
    setLoadingFiles(true)
    try {
      const filesMap = await getConfigProfileFiles(configsData.map((c) => c.id))
      if (!isCurrent()) return
      setConfigs((prev) =>
        prev.map((config) => ({
          ...config,
          profile_files: filesMap[String(config.id)] ?? config.profile_files,
        })),
      )
    } catch (err) {
      if (isCurrent()) {
        notifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки файлов профилей')
      }
    } finally {
      if (isCurrent()) setLoadingFiles(false)
    }
  }

  const load = async (opts: { silent?: boolean } = {}) => {
    const isCurrent = requests.begin()
    if (!opts.silent) {
      setLoadError(null)
      setLoading(true)
      setSummaryLoading(true)
      startGlobal()
    }

    // Admin: federated overview so HA / multi-node clients online on any member
    // still light the card (scope=node only saw the active node).
    // Config counts come from getConfigs — avoids a second /monitoring/summary probe.
    const monitoringPromise =
      user?.role === 'admin'
        ? getMonitoring('all', 'dedupe')
            .then((data) => {
              if (isCurrent()) {
                setConnectionMap(
                  buildClientConnectionMap(
                    data.openvpn_clients,
                    data.wireguard_peers,
                    data.amneziawg2_peers ?? [],
                  ),
                )
              }
              return data
            })
            .catch((err) => {
              if (isCurrent()) {
                setConnectionMap(null)
                notifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки мониторинга')
              }
              return null
            })
        : Promise.resolve(null)

    try {
      const configsData = await getConfigs(false)
      if (!isCurrent()) return
      setConfigs(configsData)
      if (user?.role !== 'admin') {
        getConfigQuota()
          .then((q) => {
            if (isCurrent()) setQuota(q)
          })
          .catch(() => {
            if (isCurrent()) setQuota(null)
          })
      } else {
        setQuota(null)
      }
      if (configsData.length > 0) {
        const names = [...new Set(configsData.map((c) => c.client_name))].join(',')
        getClientPolicies(names, trafficPeriod)
          .then((p) => {
            if (isCurrent()) setPolicies(p)
          })
          .catch(() => {
            if (isCurrent()) setPolicies({})
          })
      } else {
        setPolicies({})
      }
      const monitoring = await monitoringPromise
      if (!isCurrent()) return
      if (user?.role !== 'admin') {
        setConnectionMap(null)
      }
      setSummary(buildDashboardSummary(configsData, monitoring, activeNode?.name))
      setLoadError(null)
      void loadProfileFiles(configsData, isCurrent)
    } catch (err) {
      if (!isCurrent()) return
      const message = err instanceof ApiError ? err.message : 'Ошибка загрузки конфигураций'
      notifyError(message)
      // Сводку из пустого списка не пересчитываем: «0 клиентов» маскирует
      // потерю связи. Старые карточки и сводку оставляем до успешного повтора.
      setLoadError(message)
    } finally {
      // Ответ устаревшего запроса не должен гасить состояние живой загрузки.
      if (isCurrent()) setSummaryLoading(false)
      if (!opts.silent) {
        if (isCurrent()) setLoading(false)
        // Счётчик прогресса парный к startGlobal выше: снимать его нужно всегда.
        doneGlobal()
      }
    }
  }

  const handleTrafficPeriodChange = (period: ClientsTrafficPeriod) => {
    if (period === trafficPeriod) return
    setTrafficPeriod(period)
    saveClientsTrafficPeriod(period)
    const names = [...new Set(configs.map((config) => config.client_name))].join(',')
    if (!names) return
    const isCurrent = requests.begin()
    getClientPolicies(names, period)
      .then((p) => {
        if (isCurrent()) setPolicies(p)
      })
      .catch((err) => {
        if (isCurrent()) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки трафика')
        }
      })
  }

  useEffect(() => {
    if (nodeLoading) return
    load()
  }, [nodeLoading, activeNodeId])

  useEffect(() => {
    if (!isAdmin) {
      setPanelUsers([])
      return
    }
    let cancelled = false
    void getUsers()
      .then((users) => {
        if (!cancelled) setPanelUsers(users)
      })
      .catch(() => {
        if (!cancelled) setPanelUsers([])
      })
    return () => {
      cancelled = true
    }
  }, [isAdmin])

  const handleDownload = async (config: VpnConfig, path: string, filename: string) => {
    const ownerId = config.owner_id
    if (ownerId == null) {
      notifyError('У конфига не указан владелец — скачивание недоступно')
      return
    }
    try {
      let downloadName = filename
      await withInline(async () => {
        const res = await downloadUserConfigFile(ownerId, config.id, path)
        const blob = await res.blob()
        downloadName =
          parseContentDispositionFilename(res.headers.get('Content-Disposition')) ?? filename
        triggerFileDownload(blob, downloadName)
      }, 'Скачивание файла...')
      success(`Файл «${downloadName}» скачан`)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка скачивания файла')
    }
  }

  const handleSync = async () => {
    setSyncing(true)
    try {
      const result = await withInline(async () => {
        const syncResult = await syncConfigs()
        await load({ silent: true })
        return syncResult
      }, 'Синхронизация с AntiZapret...')
      success(result?.message || 'Конфигурации синхронизированы')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка синхронизации')
    } finally {
      setSyncing(false)
    }
  }

  const handleExportCsv = async () => {
    setCsvExporting(true)
    try {
      const response = await downloadConfigsExport()
      const blob = await response.blob()
      const disposition = response.headers.get('content-disposition') || ''
      const filename = parseContentDispositionFilename(disposition) || 'vpn-configs.csv'
      triggerFileDownload(blob, filename)
      success('CSV экспортирован')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка экспорта CSV')
    } finally {
      setCsvExporting(false)
    }
  }

  const handleImportCsv = async (file: File) => {
    setCsvImporting(true)
    try {
      const result = await importConfigsCsv(file)
      if (result.queued && result.task_id) {
        startImportPoll(result.task_id, {
          onComplete: async (task) => {
            success(task.message || 'Импорт CSV завершён')
            await load({ silent: true })
            setCsvImporting(false)
          },
          onError: (_task, message) => {
            notifyError(message)
            setCsvImporting(false)
          },
        })
        success(result.message)
        return
      }
      success(result.message)
      await load({ silent: true })
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка импорта CSV')
    } finally {
      if (!importPolling) setCsvImporting(false)
    }
  }

  return (
    <div className="space-y-4">
      <PageSectionHeader
        card
        icon={Shield}
        title="Клиенты"
        titleAddon={<NodeBadge name={activeNode?.name} status={activeNode?.status} />}
        description={
          <>
            VPN-клиенты на узле{' '}
            <strong className="font-medium text-foreground">{activeNode?.name ?? summary?.node_name ?? 'не выбран'}</strong>
            {activeNode?.is_local ? ' (локальный controller)' : activeNode ? ' (удалённый node agent)' : ''}.
            OpenVPN и WG/AWG 1.5.
            {!isAdmin && user?.access_until ? ` Доступ до ${formatDate(user.access_until)}.` : ''}
          </>
        }
        docsHref={DOCS.configurations}
        actions={
          <>
            {user?.role === 'admin' && (
              <>
                <ToolbarButton
                  variant="outline"
                  className="bg-card/80"
                  icon={syncing ? <Loader2 size={16} className="animate-spin" /> : <RefreshCw size={16} />}
                  label={syncing ? 'Синхронизация...' : 'Синхронизировать'}
                  shortLabel={syncing ? '...' : 'Синхр.'}
                  onClick={handleSync}
                  disabled={syncing || haReplicaReadonly}
                />
                <ToolbarButton
                  variant="outline"
                  className="bg-card/80"
                  icon={csvExporting ? <Loader2 size={16} className="animate-spin" /> : <Download size={16} />}
                  label="Экспорт CSV"
                  shortLabel="Экспорт"
                  onClick={() => void handleExportCsv()}
                  disabled={csvExporting}
                />
                <ToolbarButton
                  variant="outline"
                  className="bg-card/80"
                  icon={
                    csvImporting || importPolling ? (
                      <Loader2 size={16} className="animate-spin" />
                    ) : (
                      <Upload size={16} />
                    )
                  }
                  label="Импорт CSV"
                  shortLabel="Импорт"
                  onClick={() => csvInputRef.current?.click()}
                  disabled={csvImporting || importPolling || haReplicaReadonly}
                />
                <input
                  ref={csvInputRef}
                  type="file"
                  accept=".csv,text/csv"
                  className="hidden"
                  onChange={(e) => {
                    const file = e.target.files?.[0]
                    e.target.value = ''
                    if (file) void handleImportCsv(file)
                  }}
                />
              </>
            )}
            {canCreateClient && (
              <ToolbarButton
                size="lg"
                variant="default"
                icon={<Plus size={18} />}
                label="Новый клиент"
                shortLabel="Новый"
                onClick={() => setShowForm(true)}
                disabled={quotaReached || haReplicaReadonly}
              />
            )}
          </>
        }
      />

      <HaReplicaBanner />

      {(importPolling || importTask || csvImporting) && user?.role === 'admin' && (
        <SettingsAlert variant="info" title="Импорт CSV">
          {importTask?.progress_stage || importTask?.message || 'Импорт выполняется…'}
          {importTask?.progress_percent != null ? ` (${importTask.progress_percent}%)` : ''}
        </SettingsAlert>
      )}

      {subscriptionExpired && (
        <SettingsAlert variant="warning" title="Срок доступа истёк">
          Доступ был до {user?.access_until ? formatDate(user.access_until) : '—'}. Создание новых
          конфигов недоступно, существующие работают и скачиваются. Продлите доступ у администратора.
        </SettingsAlert>
      )}

      {createDisabledByAdmin && (
        <SettingsAlert variant="info" title="Создание отключено">
          Администратор отключил создание конфигураций для вашей учётной записи. Доступны просмотр и скачивание.
        </SettingsAlert>
      )}

      {quota && !quota.unlimited && (
        <SettingsAlert variant={quotaReached ? 'warning' : 'info'} title="Лимит конфигураций">
          Использовано <strong>{quota.used}</strong> из <strong>{quota.limit}</strong> разрешённых клиентов.
          {quotaReached ? ' Удалите конфиг или обратитесь к администратору для увеличения квоты.' : ''}
        </SettingsAlert>
      )}

      {nodeOffline && (
        <SettingsAlert variant="warning" title="Узел офлайн">
          Активный узел недоступен. Создание и изменение конфигураций может не работать. Проверьте связь с node
          agent.
        </SettingsAlert>
      )}

      {nodeUnknown && !nodeOffline && (
        <SettingsAlert variant="warning" title="Статус узла неизвестен">
          Связь с узлом не подтверждена. Запустите проверку здоровья на странице «Узлы».
        </SettingsAlert>
      )}

      {summaryLoading && !summary && (
        <div className="rounded-xl border bg-card p-6">
          <Spinner label="Загрузка сводки узла..." className="py-8" />
        </div>
      )}

      {summary && (
        <div className={cn('grid gap-3 sm:grid-cols-2', isAdmin ? 'xl:grid-cols-4' : 'xl:grid-cols-2')}>
          <MetricCard
            label={isAdmin ? 'Всего клиентов' : 'Мои конфигурации'}
            value={String(summary.total_configs)}
            sub={`${protocolLabel('openvpn')} ${summary.openvpn_configs} · ${protocolLabel('wireguard')} ${summary.wireguard_configs}${summary.amneziawg2_configs ? ` · ${protocolLabel('amneziawg2')} ${summary.amneziawg2_configs}` : ''}`}
            icon={Users}
            accent="cyan"
          />
          {isAdmin && (
            <>
              <MetricCard
                label="Онлайн"
                value={String(
                  summary.connected_openvpn +
                    summary.connected_wireguard +
                    summary.connected_amneziawg2,
                )}
                sub={`${protocolLabel('openvpn')} ${summary.connected_openvpn} · ${protocolLabel('wireguard')} ${summary.connected_wireguard}${awg2ToggleOn ? ` · ${protocolLabel('amneziawg2')} ${summary.connected_amneziawg2}` : ''}`}
                icon={Wifi}
                accent="green"
              />
              <MetricCard
                label="VPN-службы"
                value={`${summary.active_services}/${summary.total_services}`}
                sub="активных на узле"
                icon={Shield}
                accent="amber"
              />
              <MetricCard
                label="IP сервера"
                value={summary.server_ip || '—'}
                sub={summary.node_name || 'активный узел'}
                icon={FileKey}
              />
            </>
          )}
        </div>
      )}

      <CreateClientDialog
        open={showForm}
        onOpenChange={setShowForm}
        openvpnEnabled={openvpnEnabled}
        wireguardEnabled={wireguardEnabled}
        awg2CreateEnabled={awg2Visible}
        awg2Installed={dialogAwg2Installed}
        isAdmin={isAdmin}
        currentUserId={user?.id}
        panelUsers={panelUsers}
        haReplicaReadonly={haReplicaReadonly}
        onCreated={() => load({ silent: true })}
        onSuccess={success}
        onError={notifyError}
        onWarning={notifyWarning}
        onInfo={notifyInfo}
        withProgress={withInline}
      />

      {loadError && configs.length > 0 && (
        <SettingsAlert variant="danger" title="Не удалось обновить список клиентов">
          <p>{loadError}. Показаны данные предыдущей загрузки.</p>
          <Button size="sm" variant="outline" className="mt-2" onClick={() => void load()}>
            <RefreshCw size={16} />
            Повторить
          </Button>
        </SettingsAlert>
      )}

      {loadError && configs.length === 0 ? (
        <div className="overflow-hidden rounded-2xl border bg-card shadow-sm">
          <div className="h-1 bg-gradient-to-r from-destructive/70 to-destructive/10" />
          <div className="p-6">
            <EmptyState
              icon={AlertTriangle}
              title="Не удалось загрузить клиентов"
              description={`${loadError}. Проверьте связь с сервером и повторите попытку.`}
              action={
                <Button onClick={() => void load()}>
                  <RefreshCw size={16} />
                  Повторить
                </Button>
              }
              className="py-8"
            />
          </div>
        </div>
      ) : loading ? (
        <div
          className="overflow-hidden rounded-2xl border border-border/80 bg-card shadow-sm"
          role="status"
          aria-busy="true"
          aria-label="Загрузка клиентов"
        >
          <div className="h-1 bg-gradient-to-r from-primary/80 via-primary/40 to-transparent" />
          <div className="border-b border-border/60 bg-muted/15 p-4 sm:p-5">
            <div className="h-4 w-40 animate-pulse rounded bg-muted" />
            <div className="mt-2 h-3 w-56 animate-pulse rounded bg-muted" />
            <div className="mt-4 flex flex-wrap gap-2">
              {SKELETON_TABS.map((slot) => (
                <div key={slot} className="h-7 w-24 animate-pulse rounded bg-muted" />
              ))}
            </div>
          </div>
          <div className="grid grid-cols-1 gap-3 p-4 sm:p-5 md:grid-cols-2 lg:grid-cols-3">
            {SKELETON_CARDS.map((slot) => (
              <div key={slot} className="space-y-3 rounded-xl border bg-card p-4">
                <div className="flex items-start justify-between gap-2">
                  <div className="h-4 w-32 animate-pulse rounded bg-muted" />
                  <div className="h-5 w-16 animate-pulse rounded-full bg-muted" />
                </div>
                <div className="space-y-2">
                  <div className="h-3 w-3/4 animate-pulse rounded bg-muted" />
                  <div className="h-3 w-2/3 animate-pulse rounded bg-muted" />
                  <div className="h-3 w-1/2 animate-pulse rounded bg-muted" />
                </div>
                <div className="h-9 w-full animate-pulse rounded-lg bg-muted" />
              </div>
            ))}
          </div>
        </div>
      ) : configs.length === 0 ? (
        <div className="overflow-hidden rounded-2xl border bg-card shadow-sm">
          <div className="h-1 bg-gradient-to-r from-primary/70 to-primary/10" />
          <div className="p-6">
            <EmptyState
              icon={Shield}
              title="Нет конфигураций"
              description="Создайте первого VPN-клиента или синхронизируйте существующие с AntiZapret."
              action={
                <div className="flex flex-wrap justify-center gap-2">
                  {user?.role === 'admin' && (
                    <Button variant="outline" onClick={handleSync} disabled={syncing || haReplicaReadonly}>
                      {syncing ? <Loader2 size={16} className="animate-spin" /> : <RefreshCw size={16} />}
                      Синхронизировать
                    </Button>
                  )}
                  {canCreateClient && (
                    <Button
                      onClick={() => setShowForm(true)}
                      disabled={quotaReached || haReplicaReadonly}
                    >
                      <Plus size={16} />
                      Создать клиента
                    </Button>
                  )}
                </div>
              }
              className="py-8"
            />
          </div>
        </div>
      ) : user ? (
        <ConfigCardsSection
          configs={configs}
          policies={policies}
          visibilityPolicy={visibilityPolicy}
          userRole={user.role}
          currentUserId={user.id}
          canManageConfigs={isAdmin || Boolean(user?.can_manage_configs)}
          ownerCandidates={panelUsers}
          connectionMap={connectionMap}
          filesLoading={loadingFiles}
          trafficPeriod={trafficPeriod}
          onTrafficPeriodChange={handleTrafficPeriodChange}
          onRefresh={() => load({ silent: true })}
          onDownload={handleDownload}
          onNotifySuccess={success}
          onNotifyWarning={notifyWarning}
          onNotifyError={notifyError}
        />
      ) : null}
    </div>
  )
}
