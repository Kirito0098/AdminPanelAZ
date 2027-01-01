import MaintenanceHistory from './MaintenanceHistory'
import StorageDesk from './StorageDesk'
import './RelayOperations.css'
import { getNodeHaRole } from '@/lib/nodeHa'
import { Link, useSearchParams } from 'react-router-dom'
import { useCallback, useEffect, useState } from 'react'
import type { LucideIcon } from 'lucide-react'
import {
  AlertTriangle,
  Copy,
  FolderOpen,
  MapPin,
  RefreshCw,
  RotateCcw,
  Save,
  ServerCrash,
  Sparkles,
  Timer,
  Power,
} from 'lucide-react'
import {
  ApiError,
  cancelServerReboot,
  getGeoIpStatus,
  getNodes,
  getPendingServerReboots,
  getRetentionSettings,
  purgeChatAttachments,
  recreateProfiles,
  restartService,
  runDoall,
  scheduleServerReboot,
  updateRetentionSettings,
} from '@/api/client'

import SettingsAlert from '@/components/settings/SettingsAlert'
import LoadError from '@/components/shared/LoadError'
import { getVpnServiceLabel } from '@/components/settings/settingsLabels'
import { SettingsDangerZone } from '@/components/settings/SettingsChrome'
import {
  SettingsCard as Card,
  SettingsCardContent as CardContent,
  SettingsCardDescription as CardDescription,
  SettingsCardHeader as CardHeader,
  SettingsCardTitle as CardTitle,
} from '@/components/settings/SettingsCard'
import ToggleRow from '@/components/settings/ToggleRow'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { NodeStatusBadge } from '@/components/NodeSelector'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { useNotifications } from '@/context/NotificationContext'
import { useNode } from '@/context/NodeContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { useProgress } from '@/context/ProgressContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { copyText } from '@/lib/clipboard'
import { DOCS } from '@/lib/docsUrls'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'
import { cn } from '@/lib/utils'
import type { AppSettings, GeoIpStatus, Node, RetentionSettings, ServerRebootPendingItem } from '@/types'

const SERVICES = [
  'openvpn-server@antizapret-udp',
  'openvpn-server@antizapret-tcp',
  'openvpn-server@vpn-udp',
  'openvpn-server@vpn-tcp',
  'wg-quick@antizapret',
  'wg-quick@vpn',
] as const

const RETENTION_PRESETS = [
  { id: 'compact', label: 'Экономия (трафик 14д)', traffic: 14, sessions: 14, logs: 14, metrics: 7 },
  { id: 'balanced', label: 'Стандарт (трафик 30д)', traffic: 30, sessions: 30, logs: 30, metrics: 14 },
  { id: 'long', label: 'Долго (трафик 90д)', traffic: 90, sessions: 90, logs: 90, metrics: 30 },
] as const

const INTERVAL_PRESETS = [6, 12, 24] as const

export function validateRetention(snapshot: RetentionSettings): string | null {
  if (!Number.isInteger(snapshot.interval_hours) || snapshot.interval_hours < 1 || snapshot.interval_hours > 168) {
    return 'Интервал проверки: от 1 до 168 часов'
  }
  const dayFields: Array<[number, string]> = [
    [snapshot.traffic_sample_retention_days, 'Трафик'],
    [snapshot.traffic_session_retention_days, 'Сессии VPN'],
    [snapshot.action_log_retention_days, 'Журнал действий'],
    [snapshot.resource_metrics_retention_days, 'Метрики узлов'],
    [snapshot.panel_resource_metrics_retention_days, 'Метрики панели'],
  ]
  for (const [days, label] of dayFields) {
    if (!Number.isInteger(days) || days < 1 || days > 3650) {
      return `«${label}»: от 1 до 3650 дней`
    }
  }
  return null
}

interface MaintenanceTabProps {
  settings: AppSettings | null
}

function ActionRow({
  icon: Icon,
  title,
  description,
  impact,
  impactLabel,
  actionLabel,
  busyLabel,
  busy,
  disabled = false,
  variant = 'outline',
  onRun,
}: {
  icon: LucideIcon
  title: string
  description: string
  impact: 'low' | 'medium' | 'high'
  impactLabel: string
  actionLabel: string
  busyLabel: string
  busy: boolean
  disabled?: boolean
  variant?: 'default' | 'outline'
  onRun: () => void
}) {
  const impactVariant = impact === 'high' ? 'destructive' : impact === 'medium' ? 'secondary' : 'outline'

  return (
    <div className="flex flex-col gap-3 rounded-lg border bg-card/50 p-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex min-w-0 items-start gap-3">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
          <Icon size={16} />
        </div>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-sm font-medium leading-tight">{title}</p>
            <Badge variant={impactVariant} className="shrink-0 text-[10px]">
              {impactLabel}
            </Badge>
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">{description}</p>
        </div>
      </div>
      <Button
        type="button"
        size="sm"
        variant={variant}
        className="shrink-0 gap-1.5 sm:w-auto"
        disabled={busy || disabled}
        onClick={onRun}
      >
        <Icon size={14} className={busy ? 'animate-spin' : ''} />
        {busy ? busyLabel : actionLabel}
      </Button>
    </div>
  )
}

const RETENTION_FIELDS = [
  { key: 'traffic_sample_retention_days', label: 'Трафик' },
  { key: 'traffic_session_retention_days', label: 'Сессии' },
  { key: 'action_log_retention_days', label: 'Журнал' },
  { key: 'resource_metrics_retention_days', label: 'Метрики узлов' },
  { key: 'panel_resource_metrics_retention_days', label: 'Метрики панели' },
] as const

export default function MaintenanceTab({ settings }: MaintenanceTabProps) {
  const [query] = useSearchParams()
  const route = query.get('part')
  const part = route === 'storage' || route === 'services' || route === 'reboot' ? route : 'vpn'
  return <MaintenancePart key={part} part={part} settings={settings} />
}
function MaintenancePart({
  settings,
  part,
}: MaintenanceTabProps & { part: 'storage' | 'services' | 'reboot' | 'vpn' }) {
  const isReboot = part === 'reboot'
  const { success, error: notifyError } = useNotifications()
  const { activeNode, syncGroups = [] } = useNode()
  const haReplicaReadonly = useHaReplicaReadonly()
  const { confirm, dialogProps } = useConfirmDialog()
  const { withInline, trackBackgroundTask } = useProgress()
  const [service, setService] = useState<string>(SERVICES[0])
  const [busy, setBusy] = useState<string | null>(null)
  const [nodes, setNodes] = useState<Node[]>([])
  const [nodesError, setNodesError] = useState(false)
  const [rebootNodeId, setRebootNodeId] = useState<number | null>(null)
  const [pendingReboots, setPendingReboots] = useState<ServerRebootPendingItem[]>([])
  const [pendingRebootsError, setPendingRebootsError] = useState<string | null>(null)
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [rebootCancelling, setRebootCancelling] = useState<string | null>(null)
  const [rebootScheduling, setRebootScheduling] = useState(false)
  const [retention, setRetention] = useState<RetentionSettings | null>(null)
  const [savedRetention, setSavedRetention] = useState<RetentionSettings | null>(null)
  const [purgingPhotos, setPurgingPhotos] = useState(false)
  const [retentionError, setRetentionError] = useState(false)
  const [retentionSaving, setRetentionSaving] = useState(false)
  const [geoIpStatus, setGeoIpStatus] = useState<GeoIpStatus | null>(null)
  const [geoIpLoading, setGeoIpLoading] = useState(false)

  const loadGeoIpStatus = useCallback(async () => {
    setGeoIpLoading(true)
    try {
      setGeoIpStatus(await getGeoIpStatus())
    } catch {
      setGeoIpStatus(null)
    } finally {
      setGeoIpLoading(false)
    }
  }, [])

  const loadRetention = useCallback(() => {
    setRetentionError(false)
    void getRetentionSettings()
      .then((snapshot) => {
        setRetention(snapshot)
        setSavedRetention(snapshot)
      })
      .catch(() => setRetentionError(true))
  }, [])

  useEffect(() => {
    if (part !== 'storage') return
    loadRetention()
    void loadGeoIpStatus()
  }, [part, loadRetention, loadGeoIpStatus])

  const loadNodes = useCallback(() => {
    setNodesError(false)
    void getNodes()
      .then((list) => {
        setNodes(list.filter((n) => (n.node_kind || 'vpn') !== 'proxy'))
      })
      .catch(() => {
        setNodes([])
        setNodesError(true)
      })
  }, [])

  useEffect(() => {
    if (isReboot) loadNodes()
  }, [isReboot, loadNodes])

  useEffect(() => {
    if (rebootNodeId != null || !activeNode) return
    setRebootNodeId(activeNode.id)
  }, [activeNode, rebootNodeId])

  const pollPendingReboot = useCallback(() => {
    void getPendingServerReboots()
      .then((resp) => {
        setPendingReboots(resp.items)
        setPendingRebootsError(null)
      })
      .catch((err) => {
        setPendingRebootsError(
          err instanceof ApiError ? err.message : 'Не удалось проверить запланированные перезагрузки',
        )
      })
  }, [])

  useEffect(() => {
    if (isReboot) pollPendingReboot()
  }, [isReboot, pollPendingReboot])

  useIntervalWhenVisible(pollPendingReboot, pendingReboots.length > 0 ? 3000 : 15000, {
    enabled: isReboot,
    onBecomeVisible: pollPendingReboot,
  })

  useEffect(() => {
    if (pendingReboots.length === 0) return
    setNowMs(Date.now())
    const id = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [pendingReboots.length])

  const rebootCountdown = (reboot: ServerRebootPendingItem) =>
    Math.max(0, Math.ceil((new Date(reboot.execute_at).getTime() - nowMs) / 1000))

  const pendingNodeIds = new Set(pendingReboots.map((reboot) => reboot.node_id))
  const selectedRebootNode = nodes.find((n) => n.id === rebootNodeId) ?? null

  const handlePurgeChatPhotos = () => {
    confirm({
      title: 'Удалить фото из переписок?',
      description:
        'Ссылки на картинки исчезнут из «Обращений», кэш превью в памяти очистится. Сами фото остаются в Telegram — на сервере панели они не хранятся.',
      confirmLabel: 'Удалить фото',
      destructive: true,
      onConfirm: async () => {
        setPurgingPhotos(true)
        try {
          const result = await purgeChatAttachments()
          success(result.message)
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Не удалось очистить фото')
        } finally {
          setPurgingPhotos(false)
        }
      },
    })
  }

  const handleScheduleReboot = () => {
    if (!selectedRebootNode || rebootNodeId == null || pendingNodeIds.has(rebootNodeId)) return
    const nodeName = selectedRebootNode?.name ?? String(rebootNodeId)
    confirm({
      title: 'Перезагрузить ОС сервера?',
      description: (
        <>
          Будет выполнена перезагрузка <strong>операционной системы</strong> узла «{nodeName}». Это не перезапуск панели
          и не перезапуск VPN-службы.
        </>
      ),
      alert: {
        variant: 'danger',
        title: 'Полная перезагрузка сервера',
        children: 'Узел станет недоступен на несколько минут. Все VPN-клиенты на этом сервере будут отключены.',
      },
      confirmPhrase: 'REBOOT',
      confirmLabel: 'Перезагрузить ОС',
      destructive: true,
      onConfirm: async () => {
        setRebootScheduling(true)
        try {
          const resp = await scheduleServerReboot(rebootNodeId, 'REBOOT')
          setPendingReboots((prev) => [...prev.filter((item) => item.reboot_id !== resp.reboot_id), resp])
          success(resp.message || 'Перезагрузка ОС запланирована')
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Не удалось запланировать перезагрузку')
        } finally {
          setRebootScheduling(false)
        }
      },
    })
  }

  const handleCancelReboot = async (reboot: ServerRebootPendingItem) => {
    if (rebootCancelling) return
    setRebootCancelling(reboot.reboot_id)
    try {
      await cancelServerReboot(reboot.reboot_id)
      setPendingReboots((prev) => prev.filter((item) => item.reboot_id !== reboot.reboot_id))
      success('Перезагрузка ОС отменена')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось отменить перезагрузку')
    } finally {
      setRebootCancelling(null)
    }
  }

  const saveRetention = async (snapshot: RetentionSettings) => {
    const invalid = validateRetention(snapshot)
    if (invalid) {
      notifyError(invalid)
      return
    }
    setRetentionSaving(true)
    try {
      const updated = await updateRetentionSettings(snapshot)
      setRetention(updated)
      setSavedRetention(updated)
      success('Настройки очистки сохранены')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить настройки очистки')
    } finally {
      setRetentionSaving(false)
    }
  }

  /** Короче срок — ближайшая очистка сотрёт лишнее без возврата, поэтому сначала вопрос. */
  const requestSaveRetention = (snapshot: RetentionSettings) => {
    const invalid = validateRetention(snapshot)
    if (invalid) {
      notifyError(invalid)
      return
    }
    const shortened = RETENTION_FIELDS.filter(({ key }) => savedRetention && snapshot[key] < savedRetention[key])
    if (shortened.length === 0) {
      void saveRetention(snapshot)
      return
    }
    confirm({
      title: 'Хранить данные меньше?',
      description:
        'При ближайшей очистке панель удалит более старые записи. Вернуть их можно только из резервной копии.',
      alert: {
        variant: 'warning',
        title: 'Будут удалены',
        children: (
          <ul className="list-disc space-y-1 pl-4">
            {shortened.map(({ key, label }) => (
              <li key={key}>
                {label}: старше {snapshot[key]} дн. (сейчас хранится {savedRetention?.[key]} дн.)
              </li>
            ))}
          </ul>
        ),
      },
      confirmLabel: 'Сохранить сроки',
      destructive: true,
      onConfirm: () => saveRetention(snapshot),
    })
  }

  /** Переключатель сохраняет только себя: набранные, но не сохранённые сроки остаются в форме. */
  const toggleRetention = async (enabled: boolean) => {
    setRetentionSaving(true)
    try {
      const updated = await updateRetentionSettings({ enabled })
      setRetention((prev) => (prev ? { ...prev, enabled: updated.enabled } : updated))
      setSavedRetention((prev) => (prev ? { ...prev, enabled: updated.enabled } : updated))
      success('Настройки очистки сохранены')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить настройки очистки')
    } finally {
      setRetentionSaving(false)
    }
  }

  const applyRetentionPreset = (preset: (typeof RETENTION_PRESETS)[number]) => {
    if (!retention) return
    setRetention({
      ...retention,
      traffic_sample_retention_days: preset.traffic,
      traffic_session_retention_days: preset.sessions,
      action_log_retention_days: preset.logs,
      resource_metrics_retention_days: preset.metrics,
    })
  }

  const run = async (key: string, label: string, fn: () => Promise<unknown>) => {
    setBusy(key)
    try {
      await withInline(fn, label)
      success('Операция выполнена')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка операции')
    } finally {
      setBusy(null)
    }
  }

  const retentionDirty =
    retention != null && savedRetention != null && JSON.stringify(retention) !== JSON.stringify(savedRetention)
  useUnsavedGuard(retentionDirty)

  const activeNodeLine = (
    <>
      Узел: <strong>{activeNode?.name ?? 'активный'}</strong>
    </>
  )

  const handleRestartService = () => {
    confirm({
      title: 'Перезапустить службу?',
      description: (
        <>
          Служба <strong>{getVpnServiceLabel(service)}</strong> будет перезапущена. {activeNodeLine}
        </>
      ),
      alert: {
        variant: 'danger',
        title: 'Клиенты будут отключены',
        children: 'Все клиенты выбранной службы потеряют соединение на несколько секунд и подключатся заново.',
      },
      confirmLabel: 'Перезапустить',
      destructive: true,
      onConfirm: () => run('restart', `Перезапуск ${getVpnServiceLabel(service)}...`, () => restartService(service)),
    })
  }

  const copyPath = async (path: string) => {
    try {
      if (!(await copyText(path))) throw new Error('copy')
      success('Путь скопирован')
    } catch {
      notifyError('Не удалось скопировать')
    }
  }

  const geoLoaded = geoIpStatus?.loaded ?? false
  const activePresetId = retention
    ? RETENTION_PRESETS.find(
        (p) =>
          p.traffic === retention.traffic_sample_retention_days &&
          p.sessions === retention.traffic_session_retention_days &&
          p.logs === retention.action_log_retention_days &&
          p.metrics === retention.resource_metrics_retention_days,
      )?.id
    : undefined

  return (
    <div className="ro-ops space-y-4">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <InlineProgressBar active={retentionSaving} label="Сохранение настроек очистки..." />

      {part === 'vpn' && (
        <>
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="flex items-center gap-2.5">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                  <Sparkles size={16} aria-hidden />
                </span>
                Операции с VPN
              </CardTitle>
              <CardDescription>
                {activeNodeLine} · Клиенты могут кратковременно отключиться.{' '}
                <Link className="text-primary" to="/settings/backup?part=nodeBackup">
                  Сделать резервную копию →
                </Link>
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2">
              {haReplicaReadonly && (
                <p className="text-sm text-muted-foreground">
                  Активный узел — реплика. Эти действия запускают на основном узле HA-группы, реплика получит изменения
                  сама.
                </p>
              )}
              <ActionRow
                icon={Sparkles}
                title="Полное обновление"
                description="doall.sh — маршрутизация, списки и профили за один раз"
                impact="medium"
                impactLabel="Прерывание VPN"
                actionLabel="Запустить обновление"
                busyLabel="Запуск..."
                busy={busy === 'doall'}
                disabled={haReplicaReadonly}
                variant="default"
                onRun={() =>
                  confirm({
                    title: 'Запустить полное обновление?',
                    description: activeNodeLine,
                    alert: {
                      variant: 'warning',
                      children:
                        'Списки и маршруты пересоберутся, службы AntiZapret перезапустятся: клиенты могут кратковременно отключиться.',
                    },
                    confirmLabel: 'Запустить обновление',
                    onConfirm: async () => {
                      setBusy('doall')
                      try {
                        const resp = await runDoall()
                        trackBackgroundTask(resp.task_id, {
                          onComplete: () => success(resp.message || 'Обновление VPN завершено'),
                          onError: (task, message) => notifyError(task?.error || task?.message || message),
                        })
                      } catch (err) {
                        notifyError(err instanceof ApiError ? err.message : 'Не удалось запустить обновление')
                      } finally {
                        setBusy(null)
                      }
                    },
                  })
                }
              />
              <ActionRow
                icon={RotateCcw}
                title="Профили клиентов"
                description="Пересоздать .ovpn / WireGuard без полного doall — быстрее и не трогает маршрутизацию"
                impact="medium"
                impactLabel="Переподключение"
                actionLabel="Пересоздать профили"
                busyLabel="Выполняется..."
                busy={busy === 'recreate'}
                disabled={haReplicaReadonly}
                onRun={() =>
                  confirm({
                    title: 'Пересоздать профили клиентов?',
                    description: activeNodeLine,
                    alert: {
                      variant: 'warning',
                      children:
                        'Все файлы .ovpn и WireGuard на узле будут созданы заново по текущим настройкам. Клиенты могут переподключиться.',
                    },
                    confirmLabel: 'Пересоздать профили',
                    onConfirm: async () => {
                      setBusy('recreate')
                      try {
                        const resp = await recreateProfiles()
                        trackBackgroundTask(resp.task_id, {
                          onComplete: () => success(resp.message || 'Профили пересозданы'),
                          onError: (task, message) => notifyError(task?.error || task?.message || message),
                        })
                      } catch (err) {
                        notifyError(err instanceof ApiError ? err.message : 'Не удалось запустить пересоздание')
                      } finally {
                        setBusy(null)
                      }
                    },
                  })
                }
              />
            </CardContent>
          </Card>
          {settings && (
            <div className="rounded-lg border bg-card/50 p-3">
              <p className="mb-2 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                Папка AntiZapret на узле
              </p>
              <div className="flex items-center gap-2">
                <FolderOpen size={14} className="shrink-0 text-muted-foreground" />
                <code className="min-w-0 flex-1 truncate font-mono text-xs">{settings.antizapret_path}</code>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="h-8 w-8 shrink-0"
                  onClick={() => void copyPath(settings.antizapret_path)}
                  title="Копировать путь"
                >
                  <Copy size={14} />
                </Button>
              </div>
            </div>
          )}
        </>
      )}
      {part === 'storage' && (
        <StorageDesk
          dirty={retentionDirty}
          locked={haReplicaReadonly || retentionSaving}
          revision={savedRetention}
          policy={
            <section className="space-y-3">
              {!retention && !retentionError && <p role="status">Загрузка сроков хранения…</p>}
              {retentionError && (
                <LoadError
                  title="Не удалось загрузить настройки очистки"
                  message="Панель не ответила. Сроки хранения на сервере не изменились."
                  onRetry={loadRetention}
                />
              )}
              {retention && (
                <div className="space-y-3 rounded-lg border bg-card/50 p-3">
                  <ToggleRow
                    id="retention-enabled"
                    label="Автоочистка по расписанию"
                    description="Удаление устаревших данных без ручного вмешательства"
                    checked={retention.enabled}
                    onCheckedChange={(checked) => void toggleRetention(checked)}
                  />

                  {retention.enabled && (
                    <>
                      <div className="space-y-3 rounded-lg border bg-muted/20 p-4">
                        <div className="space-y-2">
                          <Label className="text-xs text-muted-foreground">Профиль хранения</Label>
                          <div className="flex flex-wrap gap-2">
                            {RETENTION_PRESETS.map((preset) => (
                              <button
                                key={preset.id}
                                type="button"
                                aria-pressed={activePresetId === preset.id}
                                onClick={() => applyRetentionPreset(preset)}
                                className={cn(
                                  'rounded-lg border px-3 py-1.5 text-sm font-medium transition-all',
                                  activePresetId === preset.id
                                    ? 'border-primary/40 bg-primary/5 text-primary ring-1 ring-primary/20'
                                    : 'hover:border-muted-foreground/30 hover:bg-muted/50',
                                )}
                              >
                                {preset.label}
                              </button>
                            ))}
                          </div>
                        </div>

                        <div className="space-y-2">
                          <Label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                            <Timer size={12} />
                            Интервал проверки
                          </Label>
                          <div className="flex flex-wrap items-center gap-2">
                            {INTERVAL_PRESETS.map((h) => (
                              <button
                                key={h}
                                type="button"
                                aria-pressed={retention.interval_hours === h}
                                onClick={() => setRetention({ ...retention, interval_hours: h })}
                                className={cn(
                                  'rounded-lg border px-3 py-1.5 text-sm transition-colors',
                                  retention.interval_hours === h
                                    ? 'border-primary/40 bg-primary/5 text-primary ring-1 ring-primary/20'
                                    : 'hover:bg-muted/50',
                                )}
                              >
                                {h} ч
                              </button>
                            ))}
                            <Input
                              type="number"
                              min={1}
                              max={168}
                              className="h-9 w-20"
                              id="retention-hours"
                              aria-label="Интервал проверки в часах"
                              value={retention.interval_hours}
                              onChange={(e) => setRetention({ ...retention, interval_hours: Number(e.target.value) })}
                            />
                          </div>
                        </div>

                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                          <div className="space-y-1.5">
                            <Label htmlFor="retention-traffic" className="text-xs">
                              Трафик, дн.
                            </Label>
                            <Input
                              id="retention-traffic"
                              type="number"
                              min={1}
                              value={retention.traffic_sample_retention_days}
                              onChange={(e) =>
                                setRetention({
                                  ...retention,
                                  traffic_sample_retention_days: Number(e.target.value),
                                })
                              }
                            />
                            <p className="text-xs text-muted-foreground">История трафика в разделе «Наблюдение».</p>
                          </div>
                          <div className="space-y-1.5">
                            <Label htmlFor="retention-sessions" className="text-xs">
                              Сессии VPN, дн.
                            </Label>
                            <Input
                              id="retention-sessions"
                              type="number"
                              min={1}
                              value={retention.traffic_session_retention_days}
                              onChange={(e) =>
                                setRetention({
                                  ...retention,
                                  traffic_session_retention_days: Number(e.target.value),
                                })
                              }
                            />
                            <p className="text-xs leading-relaxed text-muted-foreground">
                              Сколько хранить завершённые подключения в истории сессий клиента. Активные сессии не
                              удаляются.
                            </p>
                          </div>
                          <div className="space-y-1.5">
                            <Label htmlFor="retention-logs" className="text-xs">
                              Журнал, дн.
                            </Label>
                            <Input
                              id="retention-logs"
                              type="number"
                              min={1}
                              value={retention.action_log_retention_days}
                              onChange={(e) =>
                                setRetention({ ...retention, action_log_retention_days: Number(e.target.value) })
                              }
                            />
                          </div>
                          <div className="space-y-1.5">
                            <Label htmlFor="retention-node-metrics" className="text-xs">
                              Метрики узлов, дн.
                            </Label>
                            <Input
                              id="retention-node-metrics"
                              type="number"
                              min={1}
                              value={retention.resource_metrics_retention_days}
                              onChange={(e) =>
                                setRetention({
                                  ...retention,
                                  resource_metrics_retention_days: Number(e.target.value),
                                })
                              }
                            />
                          </div>{' '}
                          <div className="space-y-1.5">
                            <Label htmlFor="retention-panel-metrics" className="text-xs">
                              Метрики панели, дн.
                            </Label>
                            <Input
                              id="retention-panel-metrics"
                              type="number"
                              min={1}
                              value={retention.panel_resource_metrics_retention_days}
                              onChange={(e) =>
                                setRetention({
                                  ...retention,
                                  panel_resource_metrics_retention_days: Number(e.target.value),
                                })
                              }
                            />
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center justify-end gap-3">
                        {retentionDirty && (
                          <span className="text-xs text-amber-700 dark:text-amber-400">
                            Есть несохранённые изменения
                          </span>
                        )}
                        <Button
                          type="button"
                          disabled={retentionSaving || !retentionDirty}
                          onClick={() => requestSaveRetention(retention)}
                        >
                          <Save size={16} />
                          {retentionSaving ? 'Сохранение...' : 'Сохранить сроки'}
                        </Button>
                      </div>
                    </>
                  )}
                </div>
              )}
            </section>
          }
          geo={
            <>
              <section>
                <div className="st-line">
                  <h2>
                    <MapPin />
                    Локальные базы GeoIP
                  </h2>
                  <span>
                    {geoIpLoading
                      ? 'Проверяем…'
                      : geoIpStatus
                        ? geoLoaded
                          ? 'Локальная база'
                          : 'Онлайн-сервис'
                        : 'Нет данных'}
                  </span>
                </div>
                {(['city', 'asn'] as const).map((key) => {
                  const size = geoIpStatus?.[`${key}_bytes`]
                  const modified = geoIpStatus?.[`${key}_mtime`]
                  return (
                    <div className="st-line st-divider" key={key}>
                      <div>
                        <b>GeoLite2 {key === 'city' ? 'City' : 'ASN'}</b>
                        <small>{key === 'city' ? 'География подключений' : 'Сети и провайдеры'}</small>
                      </div>
                      <div>
                        <b>
                          {size != null
                            ? (size / 1048576).toLocaleString('ru-RU', { maximumFractionDigits: 2 }) + ' МБ'
                            : !geoIpStatus
                              ? '—'
                              : geoIpStatus[`${key}_mmdb_exists`]
                                ? 'На диске'
                                : 'Нет файла'}
                        </b>
                        {modified != null && (
                          <small>Изменён {new Date(modified * 1000).toLocaleDateString('ru-RU')}</small>
                        )}
                      </div>
                    </div>
                  )
                })}
                <div className="st-line st-divider">
                  <small>
                    {!geoIpStatus && !geoIpLoading ? 'Не удалось получить состояние баз' : 'Файлы на сервере панели'}
                  </small>
                  <Button variant="outline" disabled={geoIpLoading} onClick={() => void loadGeoIpStatus()}>
                    <RefreshCw size={16} className={geoIpLoading ? 'animate-spin' : ''} />
                    Проверить файлы
                  </Button>
                </div>
              </section>
              <aside>
                <section>
                  <h2>
                    <FolderOpen />
                    Установка и обновление
                  </h2>
                  <small>
                    Поместите файлы GeoLite2 по указанным путям и перезапустите панель для загрузки новых версий.
                  </small>
                  {[geoIpStatus?.city_mmdb_path, geoIpStatus?.asn_mmdb_path].map((path, i) =>
                    path ? (
                      <code className="break-all text-xs" key={i}>
                        {path}
                      </code>
                    ) : null,
                  )}
                  <a href={DOCS.geoIp} target="_blank" rel="noreferrer" className="text-primary hover:underline">
                    Инструкция по GeoIP
                  </a>
                </section>
              </aside>
            </>
          }
          photos={
            <div className="flex flex-wrap items-start justify-between gap-3 rounded-lg border bg-card/50 p-3">
              <div className="min-w-0">
                <p className="text-sm font-medium">Фото в переписках и чеках</p>
                <p className="text-xs text-muted-foreground">
                  Удалятся ссылки на фото из Telegram. Вложения администратора, сохранённые в базе панели, останутся.
                </p>
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={handlePurgeChatPhotos}
                disabled={purgingPhotos || haReplicaReadonly}
              >
                {purgingPhotos ? 'Очистка…' : 'Очистить фото'}
              </Button>
            </div>
          }
        />
      )}
      {part === 'services' && (
        <Card className="ro-service">
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2.5">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-destructive/10 text-destructive">
                <ServerCrash size={16} aria-hidden />
              </span>
              Перезапуск службы
            </CardTitle>
            <CardDescription>{activeNodeLine} · Запускайте, если обычное обновление не помогло</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex items-start gap-2 rounded-lg border border-destructive/20 bg-destructive/5 p-3 text-xs text-muted-foreground">
              <AlertTriangle size={14} className="mt-0.5 shrink-0 text-destructive" />
              <span>Все клиенты выбранной службы будут отключены на несколько секунд.</span>
            </div>

            <fieldset
              className="grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3"
              aria-label="Служба для перезапуска"
            >
              <legend className="sr-only">Служба для перезапуска</legend>
              {SERVICES.map((s) => (
                <button
                  key={s}
                  type="button"
                  aria-pressed={service === s}
                  onClick={() => {
                    setService(s)
                  }}
                  className={cn(
                    'rounded-lg border px-3 py-2.5 text-left text-sm transition-all',
                    service === s
                      ? 'border-destructive/40 bg-destructive/[0.06] ring-1 ring-destructive/30'
                      : 'hover:border-muted-foreground/30 hover:bg-muted/40',
                  )}
                >
                  <span className="font-medium">{getVpnServiceLabel(s)}</span>
                </button>
              ))}
            </fieldset>

            <Button
              className="max-w-full px-4"
              variant="destructive"
              size="lg"
              disabled={!!busy}
              onClick={handleRestartService}
            >
              <ServerCrash size={18} />
              <span className="flex min-w-0 flex-col items-start text-left leading-tight">
                <span>{busy === 'restart' ? 'Перезапуск...' : 'Перезапустить службу'}</span>
                <span className="text-xs font-normal opacity-90">{getVpnServiceLabel(service)}</span>
              </span>
            </Button>
          </CardContent>
        </Card>
      )}
      {isReboot && (
        <Card className="border-destructive/40">
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2.5">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-destructive/10 text-destructive">
                <Power size={16} aria-hidden />
              </span>
              Перезагрузка сервера
            </CardTitle>
            <CardDescription>
              Перезагрузка <strong>ОС</strong> выбранного VPN-узла — не путать с перезапуском панели или VPN-службы
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {pendingRebootsError && (
              <SettingsAlert variant="warning" title="Не удалось проверить запланированные перезагрузки">
                {pendingRebootsError}
              </SettingsAlert>
            )}

            {pendingReboots.map((reboot) => (
              <SettingsAlert key={reboot.reboot_id} variant="danger" title="Перезагрузка ОС запланирована">
                <div className="space-y-2">
                  <p>
                    Узел «{reboot.node_name}» будет перезагружен через <strong>{rebootCountdown(reboot)} с</strong>.
                  </p>
                  {reboot.warning && <p className="text-destructive">{reboot.warning}</p>}
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={rebootCancelling !== null}
                    onClick={() => void handleCancelReboot(reboot)}
                  >
                    {rebootCancelling === reboot.reboot_id ? 'Отмена...' : 'Отменить перезагрузку'}
                  </Button>
                </div>
              </SettingsAlert>
            ))}

            {nodesError ? (
              <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-destructive/40 px-3 py-4 text-center text-sm">
                <p className="text-destructive">Не удалось загрузить узлы</p>
                <Button type="button" variant="outline" size="sm" onClick={loadNodes}>
                  Повторить
                </Button>
              </div>
            ) : nodes.length === 0 ? (
              <p className="rounded-lg border border-dashed border-border/80 px-3 py-4 text-center text-sm text-muted-foreground">
                VPN-узлы не найдены
              </p>
            ) : (
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {nodes.map((node) => (
                  <button
                    key={node.id}
                    type="button"
                    aria-pressed={rebootNodeId === node.id}
                    disabled={pendingNodeIds.has(node.id)}
                    onClick={() => setRebootNodeId(node.id)}
                    className={cn(
                      'rounded-lg border px-3 py-2.5 text-left text-sm transition-all',
                      rebootNodeId === node.id
                        ? 'border-destructive/40 bg-destructive/[0.06] ring-1 ring-destructive/30'
                        : 'hover:border-muted-foreground/30 hover:bg-muted/40',
                      pendingNodeIds.has(node.id) && 'opacity-60',
                    )}
                  >
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{node.name}</span>
                      <NodeStatusBadge status={node.status} />
                      {getNodeHaRole(node.id, syncGroups) && (
                        <Badge variant="outline">
                          HA · {getNodeHaRole(node.id, syncGroups) === 'primary' ? 'Основной' : 'Реплика'}
                        </Badge>
                      )}
                      {activeNode?.id === node.id && (
                        <Badge variant="outline" className="text-[10px]">
                          открыт у вас
                        </Badge>
                      )}
                    </span>
                  </button>
                ))}
              </div>
            )}

            <SettingsDangerZone
              title="Перезагрузить ОС сервера"
              description="Сервер будет полностью перезагружен. Все службы на узле остановятся на время загрузки ОС."
            >
              <Button
                className="w-full sm:w-auto"
                variant="destructive"
                size="sm"
                disabled={
                  !!busy ||
                  !selectedRebootNode ||
                  rebootNodeId == null ||
                  pendingNodeIds.has(rebootNodeId) ||
                  rebootScheduling
                }
                onClick={handleScheduleReboot}
              >
                <Power size={16} />
                {rebootScheduling ? 'Планирование...' : 'Перезагрузить ОС'}
              </Button>
            </SettingsDangerZone>
          </CardContent>
        </Card>
      )}
      {part !== 'storage' && (
        <MaintenanceHistory revision={[busy, activeNode?.id, rebootScheduling, rebootCancelling].join(':')} />
      )}
    </div>
  )
}
