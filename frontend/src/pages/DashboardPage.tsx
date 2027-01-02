import '@/styles/client-overlays.css'
import '@/styles/client-device.css'
import { useSearchParams } from 'react-router-dom'
import { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  BookOpen,
  Download,
  Loader2,
  MoreHorizontal,
  Plus,
  RefreshCw,
  Shield,
  Upload,
} from 'lucide-react'
import {
  ApiError,
  downloadConfigsExport,
  getClientPolicies,
  getConfigProfileFiles,
  getConfigQuota,
  getConfigs,
  getEffectiveVisibleVpnProfiles,
  getMonitoring,
  getUsers,
  getUnmanagedClients,
  downloadProfileFile,
  importConfigsCsv,
  syncConfigs,
} from '@/api/client'
import { buildDashboardSummary } from '@/lib/dashboardSummary'
import { resolveDashboardCreateAvailability } from '@/lib/dashboardCreation'
import {
  describeConfigCsvImportResponse,
  describeConfigCsvImportTask,
} from '@/lib/configCsvImportTask'
import { formatDate } from '@/lib/datetime'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import { DOCS } from '@/lib/docsUrls'
import ConfigCardsSection from '@/components/dashboard/ConfigCardsSection'
import CreateClientDialog from '@/components/dashboard/CreateClientDialog'
import { parseContentDispositionFilename } from '@/lib/profileDownloadName'
import { triggerFileDownload } from '@/lib/triggerFileDownload'
import ClientsStatusStrip from '@/components/dashboard/ClientsStatusStrip'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import SettingsAlert from '@/components/settings/SettingsAlert'
import EmptyState from '@/components/ui/EmptyState'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import ToolbarButton from '@/components/shared/ToolbarButton'
import { useAuth } from '@/context/AuthContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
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
  const [params, setParams] = useSearchParams()
  const selectProtocol = (protocol: string) => {
    const next = new URLSearchParams(params)
    if (protocol === 'all') next.delete('protocol')
    else next.set('protocol', protocol)
    setParams(next, { replace: true, preventScrollReset: true })
  }
  const { user } = useAuth()
  const { isEnabled } = useFeatureModules()
  const isAdmin = user?.role === 'admin'
  const [visibilityPolicy, setVisibilityPolicy] = useState<VisibleVpnProfilesPolicy | null>(null)
  const [visibilityLoaded, setVisibilityLoaded] = useState(false)
  const [visibilityError, setVisibilityError] = useState<string | null>(null)
  const visibilityReady =
    isAdmin || (visibilityLoaded && !visibilityError && visibilityPolicy != null)
  const openvpnEnabled =
    visibilityReady &&
    isEnabled('openvpn') &&
    (isAdmin ||
      (visibilityPolicy != null &&
        visibilityPolicy.protocols.includes('openvpn') &&
        (visibilityPolicy.openvpn_groups?.length ?? 0) > 0))
  const wireguardEnabled =
    visibilityReady &&
    (isEnabled('wireguard') || isEnabled('amneziawg')) &&
    (isAdmin ||
      (visibilityPolicy != null &&
        (visibilityPolicy.protocols.includes('wireguard') ||
          visibilityPolicy.protocols.includes('amneziawg'))))
  const awg2ToggleOn = isEnabled('awg2')
  const awg2Visible =
    visibilityReady &&
    awg2ToggleOn &&
    (isAdmin ||
      (visibilityPolicy != null && visibilityPolicy.protocols.includes('amneziawg2')))
  const { activeNode, loading: nodeLoading } = useNode()
  const activeNodeId = activeNode?.id ?? null
  const listRequests = useLatestRequest(activeNodeId)
  const policyRequests = useLatestRequest(activeNodeId)
  const profileFilesRequests = useLatestRequest(activeNodeId)
  const haReplicaReadonly = useHaReplicaReadonly()
  const { success, error: notifyError, warning: notifyWarning, info: notifyInfo } = useNotifications()
  const { startGlobal, doneGlobal, withInline } = useProgress()
  const { task: importTask, polling: importPolling, startPoll: startImportPoll } = useBackgroundTaskPoll()
  const { confirm, dialogProps } = useConfirmDialog()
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
  const [unmanaged, setUnmanaged] = useState<Awaited<ReturnType<typeof getUnmanagedClients>>>([])
  const [summary, setSummary] = useState<DashboardSummary | null>(null)
  const [policies, setPolicies] = useState<Record<string, ClientPoliciesResponseEntry>>({})
  const [policiesError, setPoliciesError] = useState<string | null>(null)
  const [trafficPeriod, setTrafficPeriod] = useState<ClientsTrafficPeriod>(() =>
    loadClientsTrafficPeriod(),
  )
  const trafficPeriodRef = useRef(trafficPeriod)
  const [connectionMap, setConnectionMap] = useState<ClientConnectionMap | null>(null)
  const [panelUsers, setPanelUsers] = useState<User[]>([])
  const [quota, setQuota] = useState<SelfServiceQuota | null>(null)
  const [quotaLoaded, setQuotaLoaded] = useState(false)
  const [quotaError, setQuotaError] = useState<string | null>(null)
  // Состояние узла видит только администратор; остальным об отсутствии слоя ответит сервер (409).
  const awg2Installed = awg2ToggleOn && (!isAdmin || activeNode?.awg2_installed === true)
  const awg2CreateEnabled = awg2Visible && awg2Installed
  const {
    subscriptionExpired,
    quotaReached,
    createBlocked,
    createDisabledByAdmin,
    quotaFailed,
  } = resolveDashboardCreateAvailability({
    isAdmin,
    quota,
    quotaLoaded,
    quotaFailed: quotaError != null,
  })
  const canCreateClient = (openvpnEnabled || wireguardEnabled || awg2CreateEnabled) && !createBlocked

  useEffect(() => {
    document.body.setAttribute("data-clients", "")
    return () => document.body.removeAttribute("data-clients")
  }, [])

  useEffect(() => {
    trafficPeriodRef.current = trafficPeriod
  }, [trafficPeriod])

  useEffect(() => {
    // Ограничение видимости действует только на обычных пользователей.
    if (isAdmin) return
    setVisibilityLoaded(false)
    setVisibilityError(null)
    let cancelled = false
    void getEffectiveVisibleVpnProfiles()
      .then((data) => {
        if (!cancelled) {
          setVisibilityPolicy(data.policy)
          setVisibilityLoaded(true)
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setVisibilityPolicy(null)
          setVisibilityLoaded(true)
          const message =
            err instanceof ApiError ? err.message : 'Ошибка загрузки видимости профилей'
          setVisibilityError(message)
          notifyError(message)
        }
      })
    return () => {
      cancelled = true
    }
  }, [user?.id, isAdmin, notifyError])

  // Подсказка: если узел не ответил, о сбое скажут остальные запросы страницы.
  useEffect(() => {
    setUnmanaged([])
    if (!isAdmin || activeNodeId == null || haReplicaReadonly || syncing) return
    let cancelled = false
    void getUnmanagedClients()
      .then((items) => {
        if (!cancelled) setUnmanaged(items)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [isAdmin, activeNodeId, haReplicaReadonly, syncing])

  const listBusy = syncing || csvExporting || csvImporting || importPolling
  const nodeOffline = activeNode?.status === 'offline'
  const nodeUnknown = activeNode?.status === 'unknown'

  const loadProfileFiles = async (configsData: VpnConfig[]) => {
    if (configsData.length === 0) {
      setLoadingFiles(false)
      return
    }
    const isFilesCurrent = profileFilesRequests.begin()
    setLoadingFiles(true)
    try {
      const filesMap = await getConfigProfileFiles()
      if (!isFilesCurrent()) return
      setConfigs((prev) =>
        prev.map((config) => ({
          ...config,
          profile_files: filesMap[String(config.id)] ?? config.profile_files,
        })),
      )
    } catch (err) {
      if (isFilesCurrent()) {
        notifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки файлов профилей')
      }
    } finally {
      if (isFilesCurrent()) setLoadingFiles(false)
    }
  }

  const load = async (opts: { silent?: boolean } = {}) => {
    const isCurrent = listRequests.begin()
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
            if (isCurrent()) {
              setQuota(q)
              setQuotaLoaded(true)
              setQuotaError(null)
            }
          })
          .catch((err) => {
            if (isCurrent()) {
              const message = err instanceof ApiError ? err.message : 'Ошибка загрузки квоты'
              setQuota(null)
              setQuotaLoaded(false)
              setQuotaError(message)
              notifyError(message)
            }
          })
      } else {
        setQuota(null)
      }
      if (configsData.length > 0) {
        const names = [...new Set(configsData.map((c) => c.client_name))].join(',')
        const isPolicyCurrent = policyRequests.begin()
        getClientPolicies(names, trafficPeriodRef.current)
          .then((p) => {
            if (isPolicyCurrent()) {
              setPolicies(p)
              setPoliciesError(null)
            }
          })
          .catch((err) => {
            if (isPolicyCurrent()) {
              const message = err instanceof ApiError ? err.message : 'Ошибка загрузки политик'
              setPoliciesError(message)
              notifyError(message)
            }
          })
      } else {
        setPolicies({})
        setPoliciesError(null)
      }
      if (user?.role !== 'admin') {
        setConnectionMap(null)
      }
      // Мониторинг опрашивает все узлы: список клиентов и файлы его не ждут.
      setLoadError(null)
      if (!opts.silent) setLoading(false)
      void loadProfileFiles(configsData)
      const monitoring = await monitoringPromise
      if (!isCurrent()) return
      setSummary(monitoring ? buildDashboardSummary(configsData, monitoring, activeNode?.name) : null)
    } catch (err) {
      if (!isCurrent()) return
      const message = err instanceof ApiError ? err.message : 'Ошибка загрузки конфигураций'
      if (opts.silent) notifyError(message)
      // Сводку из пустого списка не пересчитываем: «0 клиентов» маскирует
      // потерю связи. Старые карточки и сводку оставляем до успешного повтора.
      setLoadError(err instanceof ApiError && err.status === 429 ? 'Слишком много запросов. Повторите попытку позже.' : message)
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
    const previous = trafficPeriodRef.current
    if (period === previous) return
    trafficPeriodRef.current = period
    setTrafficPeriod(period)
    saveClientsTrafficPeriod(period)
    const names = [...new Set(configs.map((config) => config.client_name))].join(',')
    if (!names) return
    const isPeriodCurrent = policyRequests.begin()
    getClientPolicies(names, period)
      .then((p) => {
        if (isPeriodCurrent()) {
          setPolicies(p)
          setPoliciesError(null)
        }
      })
      .catch((err) => {
        if (isPeriodCurrent()) {
          const message = err instanceof ApiError ? err.message : 'Ошибка загрузки трафика'
          notifyError(message)
          trafficPeriodRef.current = previous
          setTrafficPeriod(previous)
          saveClientsTrafficPeriod(previous)
        }
      })
  }

  const shownNodeIdRef = useRef(activeNodeId)
  useEffect(() => {
    if (nodeLoading) return
    if (shownNodeIdRef.current !== activeNodeId) {
      // Клиенты прежнего узла под именем нового: при сбое загрузки их приняли бы за его клиентов.
      shownNodeIdRef.current = activeNodeId
      setShowForm(false)
      setConfigs([])
      setPolicies({})
      setSummary(null)
      setUnmanaged([])
      setPoliciesError(null)
      setConnectionMap(null)
    }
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
      .catch((err) => {
        if (!cancelled) {
          setPanelUsers([])
          notifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки пользователей')
        }
      })
    return () => {
      cancelled = true
    }
  }, [isAdmin, notifyError])

  const handleDownload = async (config: VpnConfig, path: string, filename: string) => {
    try {
      let downloadName = filename
      await withInline(async () => {
        const res = await downloadProfileFile(config.id, path)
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

  const handleSync = async (confirmRemoved = 0) => {
    setSyncing(true)
    try {
      const result = await withInline(async () => {
        const syncResult = await syncConfigs(confirmRemoved)
        await load({ silent: true })
        return syncResult
      }, 'Синхронизация с AntiZapret...')
      success(result?.message || 'Конфигурации синхронизированы')
    } catch (err) {
      const removal = err instanceof ApiError ? (err.payload as { code?: string; count?: number } | undefined) : undefined
      if (removal?.code === 'sync_removes_clients' && removal.count) {
        const count = removal.count
        confirm({
          title: 'Удалить клиентов из панели?',
          description: (err as ApiError).message,
          confirmLabel: `Удалить (${count}) и синхронизировать`,
          destructive: true,
          onConfirm: () => void handleSync(count),
        })
        return
      }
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
            const notice = describeConfigCsvImportTask(task)
            if (notice.type === 'success') success(notice.message)
            else if (notice.type === 'warning') notifyWarning(notice.message)
            else notifyError(notice.message)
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
      const notice = describeConfigCsvImportResponse(result)
      if (notice.type === 'success') success(notice.message)
      else if (notice.type === 'warning') notifyWarning(notice.message)
      else notifyError(notice.message)
      await load({ silent: true })
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка импорта CSV')
    } finally {
      if (!importPolling) setCsvImporting(false)
    }
  }

  return (
    <div className="space-y-4">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <PageSectionHeader
        card
        icon={Shield}
        title={isAdmin ? 'Клиенты' : 'Мои конфиги'}
        titleAddon={
          !loading && configs.length > 0 ? (
            <span className="rounded-lg border bg-muted/60 px-2 py-0.5 text-sm font-semibold" title="Конфигураций в списке">
              {configs.length}
            </span>
          ) : undefined
        }
        description={
          isAdmin ? (
            <ClientsStatusStrip
              summary={summary}
              loading={summaryLoading}
              nodeName={activeNode?.name ?? summary?.node_name ?? 'узел не выбран'}
              awg2Enabled={awg2ToggleOn}
              onCopied={() => success('Адрес сервера скопирован')}
              onCopyFailed={() => notifyError('Не удалось скопировать адрес сервера')}
            />
          ) : (
            <>
              Файлы для подключения к VPN на всех ваших серверах.
              {user?.access_until ? ` Доступ до ${formatDate(user.access_until)}.` : ''}
            </>
          )
        }
        docsHref={isAdmin ? undefined : DOCS.configurations}
        actions={
          <>
            {user?.role === 'admin' && (
              <>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button
                      type="button"
                      variant="outline"
                      className="h-10 gap-2 bg-card max-md:h-11"
                      aria-label="Действия со списком клиентов"
                    >
                      {listBusy ? <Loader2 size={16} className="animate-spin" /> : <MoreHorizontal size={16} />}
                      {syncing ? 'Синхронизация…' : csvExporting ? 'Экспорт…' : csvImporting || importPolling ? 'Импорт…' : null}
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="w-60 [&>[role=menuitem]]:max-md:min-h-[44px]">
                    <DropdownMenuItem onClick={() => void handleSync()} disabled={syncing || haReplicaReadonly}>
                      <RefreshCw /> Синхронизировать
                    </DropdownMenuItem>
                    <DropdownMenuItem onClick={() => void handleExportCsv()} disabled={csvExporting}>
                      <Download /> Экспорт CSV
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      onClick={() => csvInputRef.current?.click()}
                      disabled={csvImporting || importPolling || haReplicaReadonly}
                    >
                      <Upload /> Импорт CSV
                    </DropdownMenuItem>
                    <DropdownMenuSeparator />
                    <DropdownMenuItem asChild>
                      <a href={DOCS.configurations} target="_blank" rel="noopener noreferrer">
                        <BookOpen className="size-4" /> Инструкция
                      </a>
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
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
                className="h-10 max-md:h-11"
                variant="default"
                icon={<Plus size={18} />}
                label={isAdmin ? 'Новый клиент' : 'Новый конфиг'}
                shortLabel="Новый"
                onClick={() => setShowForm(true)}
                disabled={quotaReached || haReplicaReadonly}
              />
            )}
          </>
        }
      />

      <HaReplicaBanner />

      {(importPolling || csvImporting) && user?.role === 'admin' && (
        <SettingsAlert variant="info" title="Импорт CSV">
          {importTask?.progress_stage || importTask?.message || 'Импорт выполняется…'}
          {importTask?.progress_percent != null ? ` (${importTask.progress_percent}%)` : ''}
        </SettingsAlert>
      )}

      {visibilityError && !isAdmin && (
        <SettingsAlert variant="danger" title="Не удалось загрузить видимость профилей">
          {visibilityError}. Список доступных протоколов неизвестен, создание временно недоступно.
        </SettingsAlert>
      )}

      {subscriptionExpired && (
        <SettingsAlert variant="warning" title="Срок доступа истёк">
          Доступ был до {user?.access_until ? formatDate(user.access_until) : '—'}. Создание новых
          конфигов недоступно, существующие работают и скачиваются. Продлите доступ у администратора.
        </SettingsAlert>
      )}

      {quotaError && !subscriptionExpired && (
        <SettingsAlert variant="danger" title="Не удалось проверить квоту">
          {quotaError}. Создание новых конфигураций временно недоступно, чтобы не превысить лимит.
        </SettingsAlert>
      )}

      {createDisabledByAdmin && (
        <SettingsAlert variant="info" title="Создание отключено">
          Можно просматривать и скачивать файлы. Новые конфиги выдаёт администратор.
          {quota && !quota.unlimited && !quotaFailed && (
            <span className="mt-1 block font-medium">Использовано {quota.used} из {quota.limit}</span>
          )}
        </SettingsAlert>
      )}

      {!createDisabledByAdmin && quota && !quota.unlimited && !quotaFailed && (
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

      {unmanaged.length > 0 && (
        <SettingsAlert variant="warning" title={`На узле есть клиенты, которых нет в панели: ${unmanaged.length}`}>
          {unmanaged
            .slice(0, 10)
            .map((item) => `${item.client_name} (${protocolLabel(item.vpn_type)})`)
            .join(', ')}
          {unmanaged.length > 10 ? ` и ещё ${unmanaged.length - 10}` : ''}. Они могут подключаться, но сроки, лимиты и
          блокировки панели на них не действуют.
          {!haReplicaReadonly && (
            <Button className="mt-2 flex" size="sm" variant="outline" disabled={listBusy} onClick={() => void handleSync()}>
              <RefreshCw size={15} className={syncing ? 'animate-spin' : undefined} />
              {syncing ? 'Синхронизация…' : 'Синхронизировать'}
            </Button>
          )}
        </SettingsAlert>
      )}

      <CreateClientDialog
        key={activeNodeId}
        open={showForm && shownNodeIdRef.current === activeNodeId}
        onOpenChange={setShowForm}
        openvpnEnabled={openvpnEnabled}
        wireguardEnabled={wireguardEnabled}
        awg2CreateEnabled={awg2Visible}
        awg2Installed={awg2Installed}
        isAdmin={isAdmin}
        currentUserId={user?.id}
        panelUsers={panelUsers}
        haReplicaReadonly={haReplicaReadonly}
        onCreated={() => shownNodeIdRef.current === activeNodeId ? load({ silent: true }) : undefined}
        onSuccess={success}
        onError={notifyError}
        onWarning={notifyWarning}
        onInfo={notifyInfo}
        withProgress={withInline}
      />

      {policiesError && configs.length > 0 && (
        <SettingsAlert variant="warning" title="Не удалось загрузить статусы клиентов">
          {policiesError}. Блокировки, лимиты и сроки на карточках могут быть неполными.
        </SettingsAlert>
      )}

      {loadError && configs.length > 0 && (
        <SettingsAlert variant="danger" title="Не удалось обновить список клиентов">
          <p>{loadError} Показаны данные предыдущей загрузки.</p>
          <Button size="sm" variant="outline" className="mt-2" onClick={() => void load()}>
            <RefreshCw size={16} />
            Повторить
          </Button>
        </SettingsAlert>
      )}

      {loadError && configs.length === 0 ? (
        <div className="overflow-hidden rounded-2xl border bg-card shadow-sm">
          <div className="p-6">
            <EmptyState
              icon={AlertTriangle}
              title="Не удалось загрузить клиентов"
              description={loadError}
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
          role="status"
          aria-busy="true"
          aria-label="Загрузка клиентов"
        >
          <div className="flex gap-6 border-b pb-3 pt-2">
            {SKELETON_TABS.map((slot) => (
              <div key={slot} className="h-5 w-20 animate-pulse rounded bg-muted" />
            ))}
          </div>
          <div className="mt-4 h-10 max-w-md animate-pulse rounded-md bg-muted" />
          <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3 2k:grid-cols-4">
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
          <div className="p-6">
            <EmptyState
              icon={Shield}
              title={isAdmin ? 'Клиентов пока нет' : 'Конфигов пока нет'}
              description={
                isAdmin
                  ? 'Создайте первого клиента или загрузите тех, кто уже есть на сервере.'
                  : canCreateClient
                    ? 'Создайте конфиг или попросите администратора.'
                    : 'Обратитесь к администратору: он выдаст файл для подключения.'
              }
              action={
                <div className="flex flex-wrap justify-center gap-2">
                  {user?.role === 'admin' && (
                    <Button variant="outline" onClick={() => void handleSync()} disabled={syncing || haReplicaReadonly}>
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
                      {isAdmin ? 'Создать клиента' : 'Создать конфиг'}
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
          protocol={params.get('protocol')}
          onProtocolChange={selectProtocol}
          configs={configs}
          activeNodeId={activeNodeId}
          activeNodeName={activeNode?.name}
          policies={policies}
          policiesError={policiesError}
          visibilityPolicy={visibilityPolicy}
          userRole={user.role}
          currentUserId={user.id}
          canManageConfigs={isAdmin || Boolean(user?.can_manage_configs)}
          ownerCandidates={panelUsers}
          connectionMap={connectionMap}
          filesLoading={loadingFiles}
          trafficPeriod={trafficPeriod}
          onTrafficPeriodChange={handleTrafficPeriodChange}
          onRefresh={async () => {
            if (shownNodeIdRef.current === activeNodeId) await load({ silent: true })
          }}
          onDownload={handleDownload}
          onNotifySuccess={success}
          onNotifyWarning={notifyWarning}
          onNotifyError={notifyError}
        />
      ) : null}
    </div>
  )
}
