import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import './RelayOperations.css'
import './backups.css'
import { useNode } from '@/context/NodeContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { Link, useSearchParams } from 'react-router-dom'
import type { LucideIcon } from 'lucide-react'
import {
  Archive,
  ArchiveX,
  CalendarClock,
  Check,
  Download,
  HardDrive,
  History,
  LayoutDashboard,
  ListTree,
  RotateCcw,
  Save,
  Send,
  Server,
  Shield,
  Trash2,
  Upload,
  Pin,
  Pencil,
} from 'lucide-react'
import {
  ApiError,
  createBackup,
  labelBackup,
  deleteBackup,
  deletePreRestoreSnapshot,
  downloadBackup,
  getBackupSettings,
  getBackups,
  getPreRestoreSnapshots,
  restoreBackup,
  rollbackToPreRestoreSnapshot,
  updateBackupSettings,
  uploadBackup,
} from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import AppDialog from '@/components/shared/AppDialog'
import RestoreBackupDialog, { type RestoreChoice } from '@/components/settings/RestoreBackupDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import {
  SettingsCard as Card,
  SettingsCardContent as CardContent,
  SettingsCardDescription as CardDescription,
  SettingsCardHeader as CardHeader,
  SettingsCardTitle as CardTitle,
} from '@/components/settings/SettingsCard'
import { SettingsCollapsible, SettingsStatCard, SettingsToolbar } from '@/components/settings/SettingsChrome'
import Spinner from '@/components/ui/Spinner'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import ToggleRow from '@/components/settings/ToggleRow'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useNotifications } from '@/context/NotificationContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useProgress } from '@/context/ProgressContext'
import { formatDateTime, formatRelative } from '@/lib/datetime'
import { triggerFileDownload } from '@/lib/triggerFileDownload'
import { pluralRu } from '@/lib/plural'
import { cn } from '@/lib/utils'
import type { BackupEntry, BackupRestoreDetail, BackupSettings, PreRestoreSnapshot } from '@/types'

const ROLLBACK_KEY = 'az:backup:rollback'

function rememberRollback(id?: string) {
  try {
    if (id) sessionStorage.setItem(ROLLBACK_KEY, id)
    else sessionStorage.removeItem(ROLLBACK_KEY)
  } catch {
    // Storage may be disabled; manual rollback remains available.
  }
}

function savedRollback() {
  try {
    return sessionStorage.getItem(ROLLBACK_KEY)
  } catch {
    return null
  }
}

function detailWarnings(detail: unknown): string[] {
  if (!detail || typeof detail !== 'object') return []
  const warnings = (detail as { warnings?: unknown }).warnings
  if (!Array.isArray(warnings)) return []
  return warnings.filter((warning): warning is string => typeof warning === 'string' && warning.trim() !== '')
}

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} Б`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} МБ`
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} ГБ`
}

const COMPONENT_LABELS: Record<string, string> = {
  db: 'База AdminPanel',
  cidr_db: 'База CIDR',
  env: '.env панели',
  configs: 'Списки AntiZapret',
  database: 'База AdminPanel',
  antizapret_lists: 'Списки AntiZapret',
  antizapret_backup: 'Архив AntiZapret',
  awg2: 'Слой AWG 2.0',
  mtls: 'Сертификаты узлов',
  ddns: 'Настройки DDNS',
}

const ROLLBACK_WARNING =
  'Только файлы из точки отката заменят текущие данные панели. Изменения в них после создания точки будут потеряны. Списки AntiZapret и слой AWG 2.0 на VPN-узле не меняются. Перед откатом панель сохранит текущее состояние заменяемых файлов, затем перезапустится.'

const RESTORE_SUCCESS_MESSAGE = 'Восстановление выполнено. Панель будет перезапущена через несколько секунд.'

const ADMIN_PANEL_ALWAYS_INCLUDED = [
  'База данных — пользователи, роли, настройки, узлы, журналы, токены портала и ключи продления',
  'Файл .env — пароли, ключи и параметры панели. Порт, домен и способ публикации при восстановлении остаются от текущего сервера',
  'Сертификаты связи с узлами и настройки DDNS — возвращаются, если на сервере своих нет',
] as const

const INTERVAL_PRESETS = [1, 3, 7, 14] as const
const RETENTION_PRESETS = [3, 5, 10] as const

function BackupScopeBlock({
  icon: Icon,
  title,
  subtitle,
  children,
}: {
  icon: LucideIcon
  title: string
  subtitle: string
  children: React.ReactNode
}) {
  return (
    <div className="space-y-3 rounded-lg border bg-muted/15 p-4">
      <div className="flex gap-3">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
          <Icon size={18} />
        </div>
        <div className="min-w-0">
          <p className="text-sm font-semibold">{title}</p>
          <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{subtitle}</p>
        </div>
      </div>
      {children}
    </div>
  )
}

function IncludedItemsList({ items }: { items: readonly string[] }) {
  return (
    <ul className="space-y-1.5">
      {items.map((item) => (
        <li key={item} className="flex gap-2 text-xs leading-relaxed text-muted-foreground">
          <Check size={14} className="mt-0.5 shrink-0 text-primary" strokeWidth={2.5} />
          <span>{item}</span>
        </li>
      ))}
    </ul>
  )
}

function OptionCard({
  disabled = false,
  icon: Icon,
  label,
  description,
  checked,
  onChange,
}: {
  icon: LucideIcon
  label: string
  description: string
  disabled?: boolean
  checked: boolean
  onChange: (checked: boolean) => void
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      role="checkbox"
      aria-checked={checked}
      aria-label={`${label}: ${checked ? 'включено' : 'выключено'}`}
      onClick={() => onChange(!checked)}
      className={cn(
        'group flex w-full cursor-pointer items-start gap-3 rounded-lg border-2 p-4 text-left transition-all',
        checked
          ? 'border-primary/30 bg-primary/5 shadow-sm ring-1 ring-primary/20'
          : 'border-border bg-card hover:border-primary/40 hover:bg-muted/40',
      )}
    >
      <div
        className={cn(
          'flex h-5 w-5 shrink-0 items-center justify-center rounded-md border-2 transition-colors',
          checked
            ? 'border-primary bg-primary text-primary-foreground'
            : 'border-muted-foreground/60 bg-background group-hover:border-primary/60',
        )}
        aria-hidden
      >
        {checked ? <Check size={14} strokeWidth={3} /> : null}
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2">
            <Icon size={16} className={cn('shrink-0', checked ? 'text-primary' : 'text-muted-foreground')} />
            <span className="text-sm font-medium">{label}</span>
          </div>
          <Badge variant={checked ? 'default' : 'outline'} className="shrink-0 text-[10px]">
            {checked ? 'Вкл.' : 'Выкл.'}
          </Badge>
        </div>
        <span className="mt-1.5 block text-xs leading-relaxed text-muted-foreground">{description}</span>
      </div>
    </button>
  )
}

export default function BackupTab() {
  const [query] = useSearchParams()
  const nodeMode = query.get('part') === 'nodeBackup'
  const { activeNode } = useNode()
  return <BackupWorkspace key={nodeMode ? 'node-' + activeNode?.id : 'panel'} nodeMode={nodeMode} />
}
function BackupWorkspace({ nodeMode }: { nodeMode: boolean }) {
  const { activeNode, loading: nodeLoading, activeNodeHa } = useNode()
  const replica = useHaReplicaReadonly()
  const blocked = nodeMode && (replica || nodeLoading || !activeNode || activeNode.node_kind === 'proxy')
  const [view, setView] = useState<'archives' | 'rollback'>('archives')

  const { success, error: notifyError, warning } = useNotifications()
  const { withInline } = useProgress()
  const { confirm, dialogProps } = useConfirmDialog()
  const { isEnabled } = useFeatureModules()
  const awg2Enabled = isEnabled('awg2')
  const [backups, setBackups] = useState<BackupEntry[]>([])
  const [editArchive, setEditArchive] = useState<BackupEntry | null>(null)
  const [comment, setComment] = useState('')
  const [pinned, setPinned] = useState(false)
  const [archiveQuery, setArchiveQuery] = useState('')
  const matches = useMemo(() => {
    const term = archiveQuery.trim().toLowerCase()
    return term
      ? backups.filter((b) =>
          [b.file_name, b.comment, b.node_name, b.summary, ...b.components.map((k) => COMPONENT_LABELS[k] ?? k)]
            .join(' ')
            .toLowerCase()
            .includes(term),
        )
      : backups
  }, [backups, archiveQuery])
  const [snapshots, setSnapshots] = useState<PreRestoreSnapshot[]>([])
  const [rollbackId, setRollbackId] = useState(savedRollback)
  const quickRollback = snapshots.find((item) => item.snapshot_id === rollbackId && item.components.length > 0)
  const [restartPending, setRestartPending] = useState(false)
  const [settings, setSettings] = useState<BackupSettings | null>(null)
  const [settingsDraft, setSettingsDraft] = useState<BackupSettings | null>(null)
  const [includeConfigs, setIncludeConfigs] = useState(false)
  const [includeAntizapretBackup, setIncludeAntizapretBackup] = useState(nodeMode)
  const [includeAwg2Backup, setIncludeAwg2Backup] = useState(false)
  useEffect(() => {
    if (!nodeMode) {
      setIncludeConfigs(false)
      setIncludeAntizapretBackup(false)
      setIncludeAwg2Backup(false)
      setCreateOpen(false)
    }
  }, [activeNode?.id, nodeMode, replica])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [savingSettings, setSavingSettings] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [backupBusy, setBackupBusy] = useState(false)
  const backupBusyRef = useRef(false)
  const [scheduleOpen, setScheduleOpen] = useState(false)
  const [backupPasswordDraft, setBackupPasswordDraft] = useState('')
  const [clearBackupPassword, setClearBackupPassword] = useState(false)
  const uploadInputRef = useRef<HTMLInputElement>(null)
  const [passwordDialog, setPasswordDialog] = useState<{
    title: string
    description: string
    confirmLabel: string
  } | null>(null)
  const [passwordInput, setPasswordInput] = useState('')
  const passwordResolverRef = useRef<((value: string | null) => void) | null>(null)
  const pendingRestoreRef = useRef(false)
  const [restoring, setRestoring] = useState<{ entry: BackupEntry; password?: string } | null>(null)

  const loadLists = useCallback(async () => {
    if (nodeMode) return
    const [list, preRestore] = await Promise.all([getBackups(), getPreRestoreSnapshots()])
    setBackups(list)
    setSnapshots(preRestore)
  }, [nodeMode])

  /** После действия с копией: форма настроек не трогается, а сбой чтения списка не выдаётся за сбой действия. */
  const refreshLists = useCallback(async () => {
    try {
      await loadLists()
    } catch {
      warning('Действие выполнено, но список копий не обновился — откройте раздел заново')
    }
  }, [loadLists, warning])

  const load = useCallback(async () => {
    const [cfg] = await Promise.all([getBackupSettings(), loadLists()])
    setSettings(cfg)
    setSettingsDraft(cfg)
    setLoadError(null)
  }, [loadLists])

  const reload = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      await load()
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Не удалось загрузить резервные копии'
      setLoadError(message)
      notifyError(message)
    } finally {
      setLoading(false)
    }
  }, [load, notifyError])

  useEffect(() => {
    void reload()
  }, [reload])

  const patchDraft = (patch: Partial<BackupSettings>) => {
    setSettingsDraft((prev) => (prev ? { ...prev, ...patch } : prev))
  }

  const isSettingsDirty = useMemo(() => {
    if (!settings || !settingsDraft) return false
    return (
      settings.telegram_on_backup !== settingsDraft.telegram_on_backup ||
      settings.auto_backup_enabled !== settingsDraft.auto_backup_enabled ||
      settings.backup_az_enabled !== settingsDraft.backup_az_enabled ||
      settings.backup_awg2_enabled !== settingsDraft.backup_awg2_enabled ||
      settings.auto_backup_days !== settingsDraft.auto_backup_days ||
      settings.retention_count !== settingsDraft.retention_count ||
      backupPasswordDraft.trim().length > 0 ||
      clearBackupPassword
    )
  }, [settings, settingsDraft, backupPasswordDraft, clearBackupPassword])

  const saveSettingsDraft = async () => {
    if (!settingsDraft) return
    setSavingSettings(true)
    try {
      const payload: Parameters<typeof updateBackupSettings>[0] = {
        telegram_on_backup: settingsDraft.telegram_on_backup,
        auto_backup_enabled: settingsDraft.auto_backup_enabled,
        backup_az_enabled: settingsDraft.backup_az_enabled,
        backup_awg2_enabled: settingsDraft.backup_awg2_enabled,
        auto_backup_days: settingsDraft.auto_backup_days,
        retention_count: settingsDraft.retention_count,
      }
      if (clearBackupPassword) {
        payload.backup_password = ''
      } else if (backupPasswordDraft.trim()) {
        payload.backup_password = backupPasswordDraft.trim()
      }
      const updated = await updateBackupSettings(payload)
      setSettings(updated)
      setSettingsDraft(updated)
      setBackupPasswordDraft('')
      setClearBackupPassword(false)
      success('Настройки резервного копирования сохранены')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
    } finally {
      setSavingSettings(false)
    }
  }

  const stats = useMemo(() => {
    const totalBytes = backups.reduce((sum, b) => sum + b.size_bytes, 0)
    const cfg = settings
    const latest = backups.reduce<BackupEntry | null>(
      (acc, b) => (!acc || b.created_at > acc.created_at ? b : acc),
      null,
    )
    return {
      count: backups.length,
      totalSize: backups.length > 0 ? formatSize(totalBytes) : '—',
      auto: cfg?.auto_backup_enabled ? 'Включена' : 'Выключена',
      retention: cfg ? String(cfg.retention_count) : '—',
      latest,
    }
  }, [backups, settings])

  const snapshotsTotalBytes = useMemo(
    () => snapshots.reduce((sum, snapshot) => sum + snapshot.size_bytes, 0),
    [snapshots],
  )

  const telegramDeliveryPlan = useMemo(() => {
    const files = [
      includeAwg2Backup
        ? 'adminpanelaz_*.tar.gz — AdminPanel + слой AWG 2.0'
        : 'adminpanelaz_*.tar.gz — AdminPanel (всегда)',
    ]
    if (includeAntizapretBackup) {
      files.push('backup-*.tar.gz — AntiZapret (отдельный файл в том же чате)')
    }
    return files
  }, [includeAntizapretBackup, includeAwg2Backup])

  const nodeNote = (entry: BackupEntry) => {
    const left = entry.skipped_nodes ?? []
    if (!entry.node_name) return ''
    return `. Узел: «${entry.node_name}»${left.length > 0 ? `. Не вошли: ${left.join(', ')}` : ''}`
  }

  const warnIncomplete = (entry: BackupEntry) => {
    const warnings = entry.warnings ?? []
    if (warnings.length === 0) return false
    warning(`Копия создана, но не всё получилось: ${warnings.join('; ')}`)
    return true
  }

  const archiveLabel = (
    <div className="space-y-3">
      <Label htmlFor="archive-comment">Комментарий</Label>
      <Input
        id="archive-comment"
        maxLength={120}
        value={comment}
        disabled={backupBusy}
        onChange={(event) => setComment(event.target.value)}
        placeholder="Например, перед обновлением"
      />
      <label className="bk-choice">
        Закрепить архив панели
        <input type="checkbox" checked={pinned} disabled={backupBusy} onChange={(e) => setPinned(e.target.checked)} />
      </label>
      {pinned && <small>Хранится сверх лимита. Для удаления сначала открепите архив.</small>}
    </div>
  )
  const saveLabel = async () => {
    if (!editArchive || backupBusyRef.current) return
    backupBusyRef.current = true
    setBackupBusy(true)
    try {
      await labelBackup(editArchive.file_name, comment.trim(), pinned)
      setEditArchive(null)
      await refreshLists()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить описание архива')
    } finally {
      backupBusyRef.current = false
      setBackupBusy(false)
    }
  }

  const handleSendTelegram = async () => {
    if (
      blocked ||
      backupBusyRef.current ||
      (replica && (includeConfigs || includeAntizapretBackup || includeAwg2Backup))
    )
      return
    backupBusyRef.current = true
    setBackupBusy(true)
    try {
      const entry = await withInline(async () => {
        const created = await createBackup(
          includeConfigs,
          includeAntizapretBackup,
          true,
          includeAwg2Backup,
          ...(pinned || comment.trim() ? [{ comment: comment.trim(), pinned }] : []),
        )
        setCreateOpen(false)
        await refreshLists()
        return created
      }, 'Создание и отправка в Telegram...')
      if (warnIncomplete(entry)) return
      success(
        (includeAntizapretBackup
          ? 'В Telegram отправлены 2 файла: AdminPanel и AntiZapret'
          : 'В Telegram отправлен 1 файл: AdminPanel') + nodeNote(entry),
      )
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка отправки в Telegram')
    } finally {
      backupBusyRef.current = false
      setBackupBusy(false)
    }
  }

  const handleCreate = async () => {
    if (
      blocked ||
      backupBusyRef.current ||
      (replica && (includeConfigs || includeAntizapretBackup || includeAwg2Backup))
    )
      return
    backupBusyRef.current = true
    setBackupBusy(true)
    try {
      const entry = await withInline(async () => {
        const created = await createBackup(
          includeConfigs,
          includeAntizapretBackup,
          false,
          includeAwg2Backup,
          ...(pinned || comment.trim() ? [{ comment: comment.trim(), pinned }] : []),
        )
        setCreateOpen(false)
        await refreshLists()
        return created
      }, 'Создание копии...')
      if (warnIncomplete(entry)) return
      success(`Резервная копия создана${nodeNote(entry)}`)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось создать копию')
    } finally {
      backupBusyRef.current = false
      setBackupBusy(false)
    }
  }

  const askPassword = (title: string, description: string, confirmLabel: string) =>
    new Promise<string | null>((resolve) => {
      passwordResolverRef.current = resolve
      setPasswordInput('')
      setPasswordDialog({ title, description, confirmLabel })
    })

  const resolvePassword = (value: string | null) => {
    const resolve = passwordResolverRef.current
    passwordResolverRef.current = null
    setPasswordDialog(null)
    setPasswordInput('')
    resolve?.(value)
  }

  const resetRollback = () => {
    rememberRollback()
    setRollbackId(null)
  }

  const showRestoreOutcome = (message: string | null | undefined, detail?: BackupRestoreDetail | null) => {
    const id = detail?.snapshot_id
    if (typeof id === 'string' && id) {
      rememberRollback(id)
      setRollbackId(id)
      setRestartPending(true)
    }
    const warnings = detailWarnings(detail)
    const rawHint = detail?.hint
    const hint = typeof rawHint === 'string' && rawHint.trim() ? ` ${rawHint.trim()}` : ''
    if (warnings.length > 0) {
      warning(`Данные панели восстановлены, но не всё применено: ${warnings.join('; ')}${hint}`)
      return
    }
    success(`${message || RESTORE_SUCCESS_MESSAGE}${hint}`)
  }

  const restoreFailure = (err: unknown) => {
    if (err instanceof ApiError && err.status > 0 && err.status < 500) notifyError(err.message)
    else warning('Результат операции неизвестен. Проверьте данные панели и точки отката перед повторной попыткой.')
  }

  const runRestore = async (entry: BackupEntry, choice: RestoreChoice) => {
    setRestoring(null)
    resetRollback()
    try {
      const resp = await withInline(() => restoreBackup(entry.file_name, choice), 'Восстановление и перезапуск...')
      showRestoreOutcome(resp.message, resp.detail)
    } catch (err) {
      restoreFailure(err)
    }
  }

  const handleRollback = (snapshot: PreRestoreSnapshot) => {
    confirm({
      title: 'Откатить восстановление?',
      description: (
        <>Точка от {formatDateTime(snapshot.created_at)} · {snapshot.snapshot_id}.
          {' '}Заменить: {snapshot.components.map((key) => COMPONENT_LABELS[key] ?? key).join(', ')}.</>
      ),
      alert: {
        variant: 'danger',
        title: 'Внимание',
        children: ROLLBACK_WARNING,
      },
      confirmLabel: 'Откатить и перезапустить',
      destructive: true,
      onConfirm: async () => {
        resetRollback()
        try {
          const resp = await withInline(
            () => rollbackToPreRestoreSnapshot(snapshot.snapshot_id),
            'Откат и перезапуск...',
          )
          showRestoreOutcome(resp.message, resp.detail)
        } catch (err) {
          restoreFailure(err)
        }
      },
    })
  }

  const handleDeleteSnapshot = (snapshot: PreRestoreSnapshot) => {
    confirm({
      title: 'Удалить копию?',
      description: (
        <>Копия от {formatDateTime(snapshot.created_at)} будет удалена — откатиться к ней станет невозможно.</>
      ),
      confirmLabel: 'Удалить',
      destructive: true,
      onConfirm: async () => {
        try {
          await deletePreRestoreSnapshot(snapshot.snapshot_id)
          if (snapshot.snapshot_id === rollbackId) resetRollback()
          await refreshLists()
          success('Копия удалена')
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка удаления')
        }
      },
    })
  }

  const handleUpload = (restoreAfterUpload: boolean) => {
    pendingRestoreRef.current = restoreAfterUpload
    uploadInputRef.current?.click()
  }

  const handleUploadFileSelected = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return

    const restoreAfterUpload = pendingRestoreRef.current
    pendingRestoreRef.current = false
    const needsPassword = file.name.toLowerCase().endsWith('.enc') || file.name.toLowerCase().includes('.tar.gz.enc')
    const uploadPassword = needsPassword
      ? ((await askPassword('Архив зашифрован', `Введите пароль бэкапа для «${file.name}».`, 'Загрузить')) ?? undefined)
      : undefined
    if (needsPassword && !uploadPassword) {
      return
    }
    try {
      const uploaded = await withInline(async () => {
        const entry = await uploadBackup(file, uploadPassword)
        await refreshLists()
        return entry
      }, 'Загрузка архива...')
      // Состав архива известен только после загрузки, поэтому о восстановлении спрашиваем следом.
      if (restoreAfterUpload) setRestoring({ entry: uploaded, password: uploadPassword })
      else success('Архив загружен и добавлен в список')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки архива')
    }
  }

  const handleDelete = (fileName: string) => {
    confirm({
      title: 'Удалить архив?',
      description: <>Архив «{fileName}» будет удалён без возможности восстановления.</>,
      confirmLabel: 'Удалить',
      destructive: true,
      onConfirm: async () => {
        try {
          await deleteBackup(fileName)
          await refreshLists()
          success('Архив удалён')
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка удаления')
        }
      },
    })
  }

  if (loading) {
    return <Spinner label="Загрузка резервных копий..." className="py-12" />
  }

  if (loadError) {
    return (
      <div className="space-y-3">
        <SettingsAlert variant="danger" title="Не удалось загрузить резервные копии">
          {loadError}
        </SettingsAlert>
        <Button type="button" variant="outline" size="sm" onClick={() => void reload()}>
          Повторить
        </Button>
      </div>
    )
  }

  return (
    <div className="ro-ops space-y-4">
      <ConfirmDialogHost dialogProps={dialogProps} />
      {restoring && (
        <RestoreBackupDialog
          entry={restoring.entry}
          knownPassword={restoring.password}
          onClose={() => setRestoring(null)}
          onRestore={(choice) => void runRestore(restoring.entry, choice)}
        />
      )}
      <AppDialog
        open={passwordDialog !== null}
        onOpenChange={(open) => {
          if (!open) resolvePassword(null)
        }}
        title={passwordDialog?.title ?? ''}
        description={passwordDialog?.description}
        size="sm"
        footer={
          <>
            <Button type="button" variant="outline" onClick={() => resolvePassword(null)}>
              Отмена
            </Button>
            <Button type="submit" form="backup-password-form" disabled={!passwordInput.trim()}>
              {passwordDialog?.confirmLabel ?? 'Продолжить'}
            </Button>
          </>
        }
      >
        <form
          id="backup-password-form"
          onSubmit={(event) => {
            event.preventDefault()
            if (passwordInput.trim()) resolvePassword(passwordInput.trim())
          }}
        >
          <Label htmlFor="backup-password-input">Пароль</Label>
          <Input
            id="backup-password-input"
            type="password"
            autoComplete="current-password"
            value={passwordInput}
            onChange={(event) => setPasswordInput(event.target.value)}
            className="mt-2"
          />
        </form>
      </AppDialog>
      <InlineProgressBar active={savingSettings} label="Сохранение настроек..." />

      <SettingsToolbar
        title={nodeMode ? (activeNode?.name ?? 'Выберите VPN-узел') : 'Копии панели'}
        meta={nodeMode ? activeNodeHa?.group_name : undefined}
        actions={
          <Button
            type="button"
            size="sm"
            className="h-9 gap-1.5"
            onClick={() => {
              setPinned(false)
              setComment('')
              setCreateOpen(true)
            }}
            aria-expanded={createOpen}
            disabled={blocked || backupBusy}
          >
            <Archive size={15} />
            Создать копию
          </Button>
        }
      />

      {replica && !nodeMode && (
        <p className="text-sm text-muted-foreground">Чтобы создать копию с данными узла, выберите основной узел HA.</p>
      )}
      {nodeMode ? (
        <Card>
          <CardHeader>
            <CardTitle>Архив AntiZapret</CardTitle>
            <CardDescription>
              Полный архив хранится и восстанавливается на VPN-узле. Одновременно создаётся отдельная копия панели.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            {replica && (
              <p role="status">На реплике доступен только просмотр. Выберите основной узел для создания копии.</p>
            )}
            <p>
              Общее расписание ·{' '}
              {settings?.auto_backup_enabled && settings.backup_az_enabled
                ? 'каждые ' + settings.auto_backup_days + ' дн.'
                : 'автокопирование VPN выключено'}
            </p>
            <Link className="text-primary" to="/settings/backup">
              К настройкам копий панели →
            </Link>
          </CardContent>
        </Card>
      ) : (
        <>
          <div className="ro-stats">
            <SettingsStatCard
              label="Последняя копия"
              value={stats.latest ? formatRelative(stats.latest.created_at) : '—'}
              hint={stats.latest ? formatDateTime(stats.latest.created_at) : 'Копий пока нет'}
              icon={History}
            />
            <SettingsStatCard label="Архивов" value={stats.count} hint="файлов adminpanelaz_*.tar.gz" icon={Archive} />
            <SettingsStatCard label="Объём" value={stats.totalSize} hint="суммарно по архивам" icon={HardDrive} />
            <SettingsStatCard
              label="Авто-копия"
              value={stats.auto}
              hint={
                settings?.last_auto_backup_at
                  ? `Последняя: ${formatDateTime(settings.last_auto_backup_at)}`
                  : `Хранить: ${stats.retention} шт.`
              }
              icon={CalendarClock}
            />
          </div>

          {settings?.auto_backup_enabled && settings.last_auto_backup_error && (
            <SettingsAlert variant="danger" title="Последняя авто-копия прошла с ошибкой">
              {settings.last_auto_backup_error}
            </SettingsAlert>
          )}
        </>
      )}
      <AppDialog
        open={editArchive !== null}
        onOpenChange={(v) => {
          if (!v && !backupBusy) setEditArchive(null)
        }}
        className="bk-dialog"
        title="Описание архива"
        description={editArchive?.file_name}
        icon={Pencil}
        footer={
          <Button disabled={backupBusy} onClick={() => void saveLabel()}>
            Сохранить
          </Button>
        }
      >
        {editArchive && archiveLabel}
      </AppDialog>
      <AppDialog
        open={createOpen && !blocked}
        onOpenChange={(v) => {
          if (!backupBusy) setCreateOpen(v)
        }}
        className="bk-dialog"
        title="Создать резервную копию"
        size="xl"
        icon={Archive}
        description="Копия панели и архив VPN хранятся отдельно. Проверьте состав перед созданием."
      >
        <div className="space-y-4">
          {!nodeMode && archiveLabel}
          {!pinned && settings && !nodeMode && backups.filter((b) => !b.pinned).length >= settings.retention_count && (
            <SettingsAlert variant="warning" title="После создания сработает лимит хранения">
              {backups
                .filter((b) => !b.pinned)
                .slice(settings.retention_count - 1)
                .map((b) => (
                  <p key={b.file_name} className="break-all">
                    {b.file_name}
                  </p>
                ))}
            </SettingsAlert>
          )}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <BackupScopeBlock
              icon={LayoutDashboard}
              title="AdminPanel"
              subtitle="Один файл adminpanelaz_*.tar.gz на сервере панели — отображается в списке «Архивы» ниже"
            >
              <div className="space-y-3">
                <p className="text-xs font-medium text-foreground">Всегда входит в копию:</p>
                <IncludedItemsList items={ADMIN_PANEL_ALWAYS_INCLUDED} />
                <p className="text-xs text-muted-foreground">
                  Nginx/TLS портала в архив не входят. После восстановления откройте{' '}
                  <Link
                    to="/users?tab=portal"
                    className="font-medium text-foreground underline-offset-2 hover:underline"
                  >
                    Абоненты → Портал и коды
                  </Link>{' '}
                  → «Настроить под текущую публикацию».
                </p>
                <OptionCard
                  icon={ListTree}
                  label="Добавить списки маршрутизации AntiZapret"
                  description="include/exclude-hosts и IP-списки с VPN-сервера — в тот же архив AdminPanel, не отдельный файл"
                  disabled={replica}
                  checked={includeConfigs}
                  onChange={setIncludeConfigs}
                />
                {awg2Enabled && (
                  <OptionCard
                    icon={Shield}
                    label="Добавить слой AWG 2.0"
                    description="Узкий overlay AWG 2.0 в тот же архив AdminPanel, если слой установлен на VPN-узле"
                    disabled={replica || activeNode?.awg2_installed === false}
                    checked={includeAwg2Backup}
                    onChange={setIncludeAwg2Backup}
                  />
                )}
              </div>
            </BackupScopeBlock>

            <BackupScopeBlock
              icon={Server}
              title="AntiZapret (VPN-сервер)"
              subtitle={
                includeAntizapretBackup
                  ? 'Отдельный файл на VPN-узле; при отправке в Telegram — второе вложение'
                  : 'Отдельный файл на VPN-узле; сейчас не создаётся и в Telegram не уходит'
              }
            >
              <OptionCard
                icon={Server}
                disabled={nodeMode || replica}
                label="Создать полный архив VPN"
                description="Отдельный файл backup-*.tar.gz на VPN-узле (не в списке «Архивы» панели). Восстановление — на VPN-сервере, не через «Восстановить» panel-архива."
                checked={includeAntizapretBackup}
                onChange={setIncludeAntizapretBackup}
              />
            </BackupScopeBlock>
          </div>

          {settingsDraft && isEnabled('telegram') && (
            <div className="space-y-3 rounded-lg border border-dashed bg-muted/10 p-4">
              <div>
                <p className="text-xs font-medium text-foreground">Telegram</p>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                  В чат уходят <strong className="text-foreground">отдельные файлы</strong> — не один общий архив.
                  Состав зависит от галочек выше.
                </p>
              </div>
              <ul className="space-y-1 rounded-lg border bg-card/60 px-3 py-2">
                {telegramDeliveryPlan.map((line) => (
                  <li key={line} className="flex gap-2 text-xs text-muted-foreground">
                    <Send size={12} className="mt-0.5 shrink-0 text-primary" />
                    <span>{line}</span>
                  </li>
                ))}
              </ul>
              <OptionCard
                icon={Send}
                label="Дублировать в Telegram при «Создать копию»"
                description="Те же файлы, что и при ручной отправке. Нужно сохранить кнопкой «Сохранить настройки»"
                checked={settingsDraft.telegram_on_backup}
                onChange={(checked) => patchDraft({ telegram_on_backup: checked })}
              />
              <div className="space-y-2 rounded-lg border bg-card/50 p-4">
                <div className="flex items-start gap-2">
                  <Shield size={16} className="mt-0.5 shrink-0 text-primary" />
                  <div className="min-w-0 space-y-1">
                    <p className="text-sm font-medium">Пароль бэкапа для Telegram</p>
                    <p className="text-xs leading-relaxed text-muted-foreground">
                      Нужен, чтобы отправлять архивы в группу или канал. Пароль хранится только в панели и не уходит в
                      Telegram. Без пароля бэкапы уходят только в личные чаты.
                      {settings?.backup_password_set ? ' Сейчас пароль задан.' : ' Сейчас пароль не задан.'}
                    </p>
                  </div>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="backup-password">Новый пароль</Label>
                  <Input
                    id="backup-password"
                    type="password"
                    autoComplete="new-password"
                    placeholder={settings?.backup_password_set ? '••••••••' : 'Задать пароль'}
                    value={backupPasswordDraft}
                    disabled={clearBackupPassword}
                    onChange={(e) => {
                      setBackupPasswordDraft(e.target.value)
                      if (e.target.value) setClearBackupPassword(false)
                    }}
                  />
                  {settings?.backup_password_set && (
                    <label className="flex items-center gap-2 text-xs text-muted-foreground">
                      <input
                        type="checkbox"
                        checked={clearBackupPassword}
                        onChange={(e) => {
                          setClearBackupPassword(e.target.checked)
                          if (e.target.checked) setBackupPasswordDraft('')
                        }}
                      />
                      Сбросить пароль
                    </label>
                  )}
                </div>
              </div>
            </div>
          )}

          <div className="flex flex-col gap-2 border-t pt-4 sm:flex-row sm:flex-wrap sm:items-center sm:justify-end">
            <Button
              variant={isSettingsDirty ? 'default' : 'outline'}
              className="gap-1.5 sm:mr-auto"
              disabled={!isSettingsDirty || savingSettings}
              onClick={() => void saveSettingsDraft()}
            >
              <Save size={16} />
              {savingSettings ? 'Сохранение...' : 'Сохранить настройки'}
            </Button>
            {isEnabled('telegram') && (
              <Button
                variant="outline"
                className="gap-1.5"
                onClick={() => void handleSendTelegram()}
                disabled={backupBusy}
              >
                <Send size={16} />
                {includeAntizapretBackup
                  ? `Отправить в Telegram (${telegramDeliveryPlan.length} ${pluralRu(telegramDeliveryPlan.length, ['файл', 'файла', 'файлов'])})`
                  : 'Отправить в Telegram (1 файл)'}
              </Button>
            )}
            <Button onClick={() => void handleCreate()} className="gap-1.5" disabled={backupBusy}>
              <Archive size={16} />
              Создать копию
            </Button>
          </div>
        </div>
      </AppDialog>

      {!nodeMode && (
        <>
          {rollbackId && restartPending && (
            <SettingsAlert variant="info" title="Точка отката создана">
              <p className="break-all">{rollbackId}</p>
              <p>После перезапуска обновите страницу в этой вкладке для быстрого отката.</p>
              <Button type="button" size="sm" variant="outline" onClick={() => window.location.reload()}>
                Обновить страницу
              </Button>
            </SettingsAlert>
          )}
          {quickRollback && !restartPending && (
            <SettingsAlert variant="info" title="Откат восстановления в этой вкладке">
              <p className="break-all">{formatDateTime(quickRollback.created_at)} · {quickRollback.snapshot_id}</p>
              <Button type="button" size="sm" variant="outline" onClick={() => handleRollback(quickRollback)}>
                <RotateCcw size={14} /> Быстрый откат
              </Button>
            </SettingsAlert>
          )}
          <div className="ro-picks">
            <button type="button" aria-pressed={view === 'archives'} onClick={() => setView('archives')}>
              Архивы · {backups.length}
            </button>
            <button type="button" aria-pressed={view === 'rollback'} onClick={() => setView('rollback')}>
              Точки отката · {snapshots.length}
            </button>
          </div>
          {view === 'archives' ? (
            <Card>
              <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3 space-y-0">
                <div className="flex min-w-0 items-start gap-3">
                  <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                    <Archive size={16} aria-hidden />
                  </span>
                  <div className="min-w-0">
                    <CardTitle>Архивы AdminPanel</CardTitle>
                    <CardDescription className="mt-1">
                      {backups.length > 0
                        ? `${backups.length} файл${backups.length === 1 ? '' : backups.length < 5 ? 'а' : 'ов'} adminpanelaz_*.tar.gz (зашифрованные — .tar.gz.enc) — полные архивы AntiZapret хранятся на VPN-сервере`
                        : 'Только копии панели; архивы AntiZapret создаются на VPN-сервере отдельно'}
                    </CardDescription>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2 lg:shrink-0">
                  <input
                    ref={uploadInputRef}
                    type="file"
                    accept=".tar.gz,.tgz,.tar.gz.enc,.enc,application/gzip,application/x-gzip,application/octet-stream"
                    className="hidden"
                    onChange={(event) => void handleUploadFileSelected(event)}
                  />
                  <Button variant="outline" size="sm" className="gap-1.5" onClick={() => handleUpload(false)}>
                    <Upload size={14} />
                    Загрузить
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    className="gap-1.5 border-destructive/30 text-destructive hover:bg-destructive/10"
                    onClick={() => handleUpload(true)}
                  >
                    <RotateCcw size={14} />
                    Загрузить и восстановить
                  </Button>
                  {backups.length > 0 && (
                    <Badge variant="secondary" className="shrink-0">
                      {backups.length}
                    </Badge>
                  )}
                </div>
              </CardHeader>
              <CardContent>
                <p className="mb-3 text-xs text-muted-foreground">
                  Загрузка — до 200 МБ. Зашифрованный .tar.gz.enc хранится под паролем и спросит его при восстановлении.
                </p>
                {backups.length > 0 && (
                  <Input
                    className="mb-3"
                    type="search"
                    aria-label="Поиск по архивам"
                    placeholder="Имя файла, узел или компонент"
                    value={archiveQuery}
                    onChange={(e) => setArchiveQuery(e.target.value)}
                  />
                )}
                {backups.length > 0 && !matches.length && (
                  <p role="status">
                    Архивы не найдены.{' '}
                    <button className="text-primary" onClick={() => setArchiveQuery('')}>
                      Сбросить поиск
                    </button>
                  </p>
                )}
                {backups.length === 0 ? (
                  <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-muted-foreground/20 bg-muted/10 px-4 py-10 text-center">
                    <ArchiveX className="mb-2 h-8 w-8 text-muted-foreground/70" />
                    <p className="text-sm font-medium">Копий пока нет</p>
                    <p className="mt-1 max-w-sm text-xs text-muted-foreground">
                      Создайте первую резервную копию или загрузите ранее скачанный архив adminpanelaz_*.tar.gz или
                      зашифрованный .tar.gz.enc
                    </p>
                    <div className="mt-4 flex flex-wrap justify-center gap-2">
                      <Button
                        onClick={() => void handleCreate()}
                        variant="outline"
                        className="gap-1.5"
                        disabled={backupBusy}
                      >
                        <Archive size={16} />
                        Создать копию
                      </Button>
                      <Button onClick={() => handleUpload(false)} variant="outline" className="gap-1.5">
                        <Upload size={16} />
                        Загрузить архив
                      </Button>
                    </div>
                  </div>
                ) : (
                  <ul className="space-y-2">
                    {matches.map((b) => (
                      <li
                        key={b.file_name}
                        className="rounded-lg border bg-card/50 p-3 transition-colors hover:bg-muted/30"
                      >
                        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              {b.pinned && <Pin size={16} aria-label="Закреплено" className="text-primary" />}
                              <div className="min-w-0 break-all">
                                {b.comment && <b>{b.comment}</b>}
                                <p className="font-mono text-sm">{b.file_name}</p>
                              </div>
                              {b.encrypted && (
                                <Badge variant="secondary" className="text-[10px]">
                                  Под паролем
                                </Badge>
                              )}
                              <Badge variant="outline" className="text-[10px]">
                                {formatSize(b.size_bytes)}
                              </Badge>
                            </div>
                            <p className="mt-1 text-xs text-muted-foreground">{formatDateTime(b.created_at)}</p>
                            <div className="mt-2 flex flex-wrap gap-1">
                              {b.components.map((c) => (
                                <Badge key={c} variant="secondary" className="text-[10px]">
                                  {COMPONENT_LABELS[c] ?? c}
                                </Badge>
                              ))}
                              {b.node_name && (
                                <Badge variant="outline" className="text-[10px]">
                                  Узел: {b.node_name}
                                </Badge>
                              )}
                            </div>
                          </div>
                          <div className="flex flex-wrap gap-2 lg:shrink-0">
                            <Button
                              size="sm"
                              variant="ghost"
                              aria-label={'Описание архива ' + b.file_name}
                              onClick={() => {
                                setPinned(!!b.pinned)
                                setComment(b.comment ?? '')
                                setEditArchive(b)
                              }}
                            >
                              <Pencil size={15} />
                            </Button>
                            <Button
                              variant="outline"
                              size="sm"
                              className="gap-1.5"
                              title="Скачать"
                              onClick={async () => {
                                try {
                                  const res = await downloadBackup(b.file_name)
                                  triggerFileDownload(await res.blob(), b.file_name)
                                } catch (err) {
                                  notifyError(err instanceof ApiError ? err.message : 'Ошибка скачивания')
                                }
                              }}
                            >
                              <Download size={14} />
                              Скачать
                            </Button>
                            <Button
                              variant="outline"
                              size="sm"
                              className="gap-1.5"
                              onClick={() => setRestoring({ entry: b })}
                            >
                              <RotateCcw size={14} />
                              Восстановить
                            </Button>
                            <Button
                              variant="outline"
                              size="sm"
                              className="gap-1.5 border-destructive/30 text-destructive hover:bg-destructive/10"
                              disabled={!!b.pinned}
                              onClick={() => handleDelete(b.file_name)}
                            >
                              <Trash2 size={14} />
                              Удалить
                            </Button>
                          </div>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3 space-y-0">
                <div className="flex min-w-0 items-start gap-3">
                  <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                    <History size={16} aria-hidden />
                  </span>
                  <div className="min-w-0">
                    <CardTitle>Копии перед восстановлением</CardTitle>
                    <CardDescription className="mt-1">
                      Перед каждым восстановлением панель сохраняет базу, CIDR и .env, которые будут заменены, — через
                      них можно откатить неудачное восстановление. Хранятся последние 3. Списки AntiZapret и слой AWG
                      2.0 в эти копии не входят.
                    </CardDescription>
                  </div>
                </div>
                {snapshots.length > 0 && (
                  <Badge variant="secondary" className="shrink-0">
                    {formatSize(snapshotsTotalBytes)}
                  </Badge>
                )}
              </CardHeader>
              <CardContent>
                {snapshots.length === 0 ? (
                  <p className="rounded-lg border border-dashed border-muted-foreground/20 bg-muted/10 px-4 py-6 text-center text-xs text-muted-foreground">
                    Копии появятся после первого восстановления
                  </p>
                ) : (
                  <ul className="space-y-2">
                    {snapshots.map((snapshot) => (
                      <li
                        key={snapshot.snapshot_id}
                        className="rounded-lg border bg-card/50 p-3 transition-colors hover:bg-muted/30"
                      >
                        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <p className="text-sm font-medium">
                                До восстановления {formatDateTime(snapshot.created_at)}
                              </p>
                              <Badge variant="outline" className="text-[10px]">
                                {formatSize(snapshot.size_bytes)}
                              </Badge>
                            </div>
                            <div className="mt-2 flex flex-wrap gap-1">
                              {snapshot.components.map((c) => (
                                <Badge key={c} variant="secondary" className="text-[10px]">
                                  {COMPONENT_LABELS[c] ?? c}
                                </Badge>
                              ))}
                            </div>
                          </div>
                          <div className="flex flex-wrap gap-2 lg:shrink-0">
                            <Button
                              variant="outline"
                              size="sm"
                              className="gap-1.5"
                              onClick={() => handleRollback(snapshot)}
                            >
                              <RotateCcw size={14} />
                              Откатить
                            </Button>
                            <Button
                              variant="outline"
                              size="sm"
                              className="gap-1.5 border-destructive/30 text-destructive hover:bg-destructive/10"
                              onClick={() => handleDeleteSnapshot(snapshot)}
                            >
                              <Trash2 size={14} />
                              Удалить
                            </Button>
                          </div>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          )}
          {settingsDraft && (
            <SettingsCollapsible
              open={scheduleOpen}
              onOpenChange={setScheduleOpen}
              icon={<CalendarClock size={16} />}
              title="Автоматические копии"
              description="Расписание и хранение — архив AdminPanel на сервере панели и при необходимости отдельный архив на VPN-сервере"
            >
              <div className="grid gap-4 md:grid-cols-2">
                <ToggleRow
                  id="auto-backup"
                  label="Авто-копия AdminPanel"
                  description={
                    awg2Enabled
                      ? 'База, .env, списки AntiZapret и слой AWG 2.0 активного узла — файл adminpanelaz_*.tar.gz. Остальные узлы не входят'
                      : 'База, .env и списки AntiZapret активного узла — файл adminpanelaz_*.tar.gz. Остальные узлы не входят'
                  }
                  checked={settingsDraft.auto_backup_enabled}
                  onCheckedChange={(checked) => patchDraft({ auto_backup_enabled: checked })}
                />
                <ToggleRow
                  id="backup-az"
                  label="Плюс полный архив AntiZapret"
                  description="Дополнительно client.sh 8 на VPN-сервере — отдельный файл, не в списке панели"
                  checked={settingsDraft.backup_az_enabled}
                  onCheckedChange={(checked) => patchDraft({ backup_az_enabled: checked })}
                />
                {awg2Enabled && (
                  <ToggleRow
                    id="backup-awg2"
                    label="Плюс слой AWG 2.0"
                    description="Если слой установлен — overlay попадает в adminpanelaz_*.tar.gz, как списки маршрутизации"
                    checked={settingsDraft.backup_awg2_enabled}
                    onCheckedChange={(checked) => patchDraft({ backup_awg2_enabled: checked })}
                  />
                )}
              </div>

              {settingsDraft.auto_backup_enabled && (
                <div className="grid gap-4 rounded-lg border bg-muted/20 p-4 md:grid-cols-2">
                  <div className="space-y-3">
                    <Label className="text-xs text-muted-foreground">Интервал, дней</Label>
                    <div className="flex flex-wrap gap-2">
                      {INTERVAL_PRESETS.map((d) => (
                        <button
                          key={d}
                          type="button"
                          aria-pressed={settingsDraft.auto_backup_days === d}
                          onClick={() => patchDraft({ auto_backup_days: d })}
                          className={cn(
                            'rounded-lg border px-3 py-1.5 text-sm font-medium transition-all',
                            settingsDraft.auto_backup_days === d
                              ? 'border-primary/40 bg-primary/5 text-primary ring-1 ring-primary/20'
                              : 'hover:border-muted-foreground/30 hover:bg-muted/50',
                          )}
                        >
                          {d} дн.
                        </button>
                      ))}
                    </div>
                    <div className="flex items-center gap-2">
                      <Input
                        id="backup-days"
                        type="number"
                        min={1}
                        max={90}
                        className="h-9 w-20"
                        value={settingsDraft.auto_backup_days}
                        onChange={(e) => patchDraft({ auto_backup_days: Number(e.target.value) })}
                      />
                      <span className="text-xs text-muted-foreground">дней</span>
                    </div>
                  </div>

                  <div className="space-y-3">
                    <Label className="text-xs text-muted-foreground">Сколько копий хранить</Label>
                    <div className="flex flex-wrap gap-2">
                      {RETENTION_PRESETS.map((n) => (
                        <button
                          key={n}
                          type="button"
                          aria-pressed={settingsDraft.retention_count === n}
                          onClick={() => patchDraft({ retention_count: n })}
                          className={cn(
                            'rounded-lg border px-3 py-1.5 text-sm font-medium transition-all',
                            settingsDraft.retention_count === n
                              ? 'border-primary/40 bg-primary/5 text-primary ring-1 ring-primary/20'
                              : 'hover:border-muted-foreground/30 hover:bg-muted/50',
                          )}
                        >
                          {n}
                        </button>
                      ))}
                    </div>
                    <div className="flex items-center gap-2">
                      <Input
                        id="retention"
                        type="number"
                        min={1}
                        max={30}
                        className="h-9 w-20"
                        value={settingsDraft.retention_count}
                        onChange={(e) => patchDraft({ retention_count: Number(e.target.value) })}
                      />
                      <span className="text-xs text-muted-foreground">копий</span>
                    </div>
                  </div>
                </div>
              )}

              <div className="flex justify-end">
                <Button
                  disabled={!isSettingsDirty || savingSettings}
                  onClick={() => void saveSettingsDraft()}
                  className="gap-1.5"
                >
                  <Save size={16} />
                  {savingSettings ? 'Сохранение...' : 'Сохранить'}
                </Button>
              </div>
            </SettingsCollapsible>
          )}

          <SettingsAlert variant="info" title="Что восстанавливается откуда">
            <strong>AdminPanel</strong> — «Восстановить» в списке или «Загрузить и восстановить» для архива с компьютера
            (после переустановки): база, .env и при наличии списки маршрутизации и слой AWG 2.0.{' '}
            <strong>AntiZapret</strong> — полный архив VPN восстанавливается на VPN-сервере (не через этот список).
          </SettingsAlert>
        </>
      )}
    </div>
  )
}
