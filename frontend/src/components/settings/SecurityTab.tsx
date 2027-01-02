import './security.css'
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import type { LucideIcon } from 'lucide-react'
import {
  Ban,
  Clock,
  LogOut,
  Monitor,
  Network,
  Plus,
  Save,
  Shield,
  ShieldAlert,
  ShieldOff,
  Unlock,
  Webhook,
  X,
} from 'lucide-react'
import {
  ApiError,
  addTempWhitelist,
  clearScannerBans,
  getActiveWebSessions,
  getClientIp,
  getEventWebhookSettings,
  getAuditStreamSettings,
  getScannerBans,
  getSecuritySettings,
  removeTempWhitelist,
  revokeActiveWebSession,
  unbanScannerIp,
  updateEventWebhookSettings,
  updateAuditStreamSettings,
  testAuditStream,
  updateSecuritySettings,
} from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import SecretsRotationWizard from '@/components/settings/SecretsRotationWizard'
import {
  SettingsCard as Card,
  SettingsCardContent as CardContent,
  SettingsCardDescription as CardDescription,
  SettingsCardHeader as CardHeader,
  SettingsCardTitle as CardTitle,
} from '@/components/settings/SettingsCard'
import { SettingsDangerZone } from '@/components/settings/SettingsChrome'
import ToggleRow from '@/components/settings/ToggleRow'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import Spinner from '@/components/ui/Spinner'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { formatDateTime } from '@/lib/datetime'
import { LABEL_LAST_SEEN } from '@/lib/uiLabels'
import { cn } from '@/lib/utils'
import { webSessionRevokeConfirm } from '@/lib/webSessionConfirm'
import type { ActiveWebSession, AuditStreamSettings, EventWebhookSettings, ScannerBan, SecuritySettings } from '@/types'
import { allowlistSaveError, parseAllowlistInput } from './ipAllowlistUi'

function ListRow({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <li className="flex items-center justify-between gap-3 rounded-lg border border-border/70 bg-card/50 px-3 py-2 transition-colors hover:bg-muted/30">
      <div className="min-w-0 flex-1">{children}</div>
      {action ? <div className="shrink-0">{action}</div> : null}
    </li>
  )
}

/** Адрес из отказа сервера «в новом списке нет вас» или null. */
function ownIpNotAllowed(err: unknown): string | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null
  const payload = err.payload as { code?: string; client_ip?: string } | undefined
  return payload?.code === 'own_ip_not_allowed' ? (payload.client_ip ?? null) : null
}

/** Card header with the shared settings icon chip. */
function CardHead({
  icon: Icon,
  title,
  description,
  aside,
}: {
  icon: LucideIcon
  title: string
  description?: string
  aside?: ReactNode
}) {
  return (
    <CardHeader>
      <div className="flex items-start gap-3">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
          <Icon size={18} aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <CardTitle>{title}</CardTitle>
            {aside}
          </div>
          {description ? <CardDescription className="mt-1">{description}</CardDescription> : null}
        </div>
      </div>
    </CardHeader>
  )
}

/** Visual group heading inside the section — the cards follow as siblings. */
function PanelEmpty({ icon: Icon, title, description }: { icon: LucideIcon; title: string; description: string }) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-muted-foreground/20 bg-muted/10 px-4 py-8 text-center">
      <Icon className="mb-2 h-8 w-8 text-muted-foreground/70" />
      <p className="text-sm font-medium">{title}</p>
      <p className="mt-1 max-w-xs text-xs text-muted-foreground">{description}</p>
    </div>
  )
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback
}

function BlockLoadError({ title, message, onRetry }: { title: string; message: string; onRetry: () => void }) {
  return (
    <div className="space-y-3">
      <SettingsAlert variant="danger" title={title}>
        {message}
      </SettingsAlert>
      <Button type="button" variant="outline" size="sm" onClick={onRetry}>
        Повторить
      </Button>
    </div>
  )
}

function formatRemainingSeconds(seconds: number): string {
  if (seconds < 60) return `${seconds} сек`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} мин`
  const hours = Math.floor(minutes / 60)
  const remMin = minutes % 60
  return remMin > 0 ? `${hours} ч ${remMin} мин` : `${hours} ч`
}

const TEMP_HOURS = [1, 12, 24] as const

const sameJson = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

function UnsavedNote() {
  return (
    <p className="text-xs text-amber-700 dark:text-amber-400">
      Есть несохранённые изменения. Они начнут действовать после «Сохранить».
    </p>
  )
}

export default function SecurityTab({
  part: requested,
  publicAccessAvailable = false,
}: { part?: string | null; publicAccessAvailable?: boolean }) {
  const part =
    requested && ['activity', 'protection', 'integrations', 'secrets'].includes(requested) ? requested : 'security'
  const [query, setQuery] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const { success, error: notifyError } = useNotifications()
  const { confirm, close, dialogProps } = useConfirmDialog()
  const [settings, setSettings] = useState<SecuritySettings | null>(null)
  // Набранные лимиты живут отдельно от ответа сервера: переключатели рядом его заменяют.
  const [limitsDraft, setLimitsDraft] = useState<Partial<SecuritySettings>>({})
  const [addressList, setAddressList] = useState<string[]>([])
  const [pendingIp, setPendingIp] = useState('')
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [scope, setScope] = useState('all')
  const [units, setUnits] = useState<Record<string, number>>({})
  const allowedIps = [...addressList, pendingIp].join(', ')
  const [bans, setBans] = useState<ScannerBan[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [clientIp, setClientIp] = useState<string | null>(null)
  const [tempHours, setTempHours] = useState<1 | 12 | 24>(1)
  const [tempIpInput, setTempIpInput] = useState('')
  const [addingTemp, setAddingTemp] = useState(false)
  const [removingTempIp, setRemovingTempIp] = useState<string | null>(null)
  const [clearingBans, setClearingBans] = useState(false)
  const [sessions, setSessions] = useState<ActiveWebSession[]>([])
  const [sessionsError, setSessionsError] = useState<string | null>(null)
  const [bansError, setBansError] = useState<string | null>(null)
  const [bansLoadedAtMs, setBansLoadedAtMs] = useState(() => Date.now())
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [revokingSession, setRevokingSession] = useState<string | null>(null)
  const [webhookSettings, setWebhookSettings] = useState<EventWebhookSettings | null>(null)
  const [webhookError, setWebhookError] = useState<string | null>(null)
  const [savedWebhook, setSavedWebhook] = useState<EventWebhookSettings | null>(null)
  const [savedAudit, setSavedAudit] = useState<AuditStreamSettings | null>(null)
  const [webhookUrl, setWebhookUrl] = useState('')
  const [webhookSecret, setWebhookSecret] = useState('')
  const [savingWebhooks, setSavingWebhooks] = useState(false)
  const [auditStream, setAuditStream] = useState<AuditStreamSettings | null>(null)
  const [auditStreamError, setAuditStreamError] = useState<string | null>(null)
  const [auditHttpUrl, setAuditHttpUrl] = useState('')
  const [auditSecret, setAuditSecret] = useState('')
  const [auditSyslogHost, setAuditSyslogHost] = useState('')
  const [savingAuditStream, setSavingAuditStream] = useState(false)
  const [testingAuditStream, setTestingAuditStream] = useState(false)

  const applyBans = useCallback((list: ScannerBan[]) => {
    const loadedAt = Date.now()
    setBans(list)
    setBansLoadedAtMs(loadedAt)
    setNowMs(loadedAt)
  }, [])

  useEffect(() => {
    if (bans.length === 0) return
    const id = window.setInterval(() => setNowMs(Date.now()), 30_000)
    return () => window.clearInterval(id)
  }, [bans])

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const s = await getSecuritySettings()
      setSettings(s)
      setAddressList([...new Set(s.allowed_ips)])
      setNotes(s.allowed_ip_notes ?? {})
      setPendingIp('')
      const [b, ipInfo, activeSessions, hooks, audit] = await Promise.allSettled([
        getScannerBans(),
        getClientIp(),
        getActiveWebSessions(),
        getEventWebhookSettings(),
        getAuditStreamSettings(),
      ])
      if (b.status === 'fulfilled') {
        applyBans(b.value.active_bans || [])
        setBansError(null)
      } else {
        setBansError(errorMessage(b.reason, 'Не удалось загрузить активные блокировки'))
      }
      if (ipInfo.status === 'fulfilled') {
        setClientIp(ipInfo.value.client_ip)
      } else {
        notifyError(errorMessage(ipInfo.reason, 'Не удалось определить IP-адрес'))
      }
      if (activeSessions.status === 'fulfilled') {
        setSessions(activeSessions.value)
        setSessionsError(null)
      } else {
        setSessionsError(errorMessage(activeSessions.reason, 'Не удалось загрузить активные сессии'))
      }
      if (hooks.status === 'fulfilled') {
        const hookSettings = hooks.value
        if (hookSettings) {
          setWebhookSettings(hookSettings)
          setWebhookUrl(hookSettings.url)
          setSavedWebhook(hookSettings)
        }
        setWebhookError(null)
      } else {
        setWebhookError(errorMessage(hooks.reason, 'Не удалось загрузить настройки уведомлений'))
      }
      if (audit.status === 'fulfilled') {
        const auditSettings = audit.value
        if (auditSettings) {
          setAuditStream(auditSettings)
          setAuditHttpUrl(auditSettings.http_url)
          setAuditSyslogHost(auditSettings.syslog_host)
          setSavedAudit(auditSettings)
        }
        setAuditStreamError(null)
      } else {
        setAuditStreamError(errorMessage(audit.reason, 'Не удалось загрузить настройки журнала'))
      }
    } catch (err) {
      const message = errorMessage(err, 'Ошибка загрузки')
      setLoadError(message)
      notifyError(message)
    } finally {
      setLoading(false)
    }
  }, [applyBans, notifyError])

  useEffect(() => {
    void load()
  }, [load])

  const ipRestrictionActive = settings?.ip_restriction_enabled ?? false
  const pending = parseAllowlistInput(pendingIp)
  const allowlistParse = { entries: [...new Set([...addressList, ...pending.entries])], invalid: pending.invalid }
  const collect = () => {
    if (!pending.entries.length || pending.invalid.length || saving) return
    setAddressList(allowlistParse.entries)
    setPendingIp('')
  }
  const notesChanged = allowlistParse.entries.some(
    (ip) => (notes[ip] ?? '').trim() !== (settings?.allowed_ip_notes?.[ip] ?? ''),
  )
  const allowlistError = allowlistSaveError(allowlistParse, ipRestrictionActive)

  const loadBans = async () => {
    try {
      const b = await getScannerBans()
      applyBans(b.active_bans || [])
      setBansError(null)
    } catch (err) {
      const message = errorMessage(err, 'Не удалось загрузить активные блокировки')
      setBansError(message)
      notifyError(message)
    }
  }

  const loadSessions = async () => {
    try {
      setSessions(await getActiveWebSessions())
      setSessionsError(null)
    } catch (err) {
      const message = errorMessage(err, 'Не удалось загрузить активные сессии')
      setSessionsError(message)
      notifyError(message)
    }
  }

  const loadWebhooks = async () => {
    try {
      const hooks = await getEventWebhookSettings()
      if (hooks) {
        setWebhookSettings(hooks)
        setWebhookUrl(hooks.url)
        setSavedWebhook(hooks)
      }
      setWebhookError(null)
    } catch (err) {
      const message = errorMessage(err, 'Не удалось загрузить настройки уведомлений')
      setWebhookError(message)
      notifyError(message)
    }
  }

  const loadAuditStream = async () => {
    try {
      const audit = await getAuditStreamSettings()
      if (audit) {
        setAuditStream(audit)
        setAuditHttpUrl(audit.http_url)
        setAuditSyslogHost(audit.syslog_host)
        setSavedAudit(audit)
      }
      setAuditStreamError(null)
    } catch (err) {
      const message = errorMessage(err, 'Не удалось загрузить настройки журнала')
      setAuditStreamError(message)
      notifyError(message)
    }
  }

  const persistSettings = async (
    snapshot: { settings: SecuritySettings; allowedIps: string },
    patch: Partial<SecuritySettings>,
    previousSettings?: SecuritySettings,
    confirmOwnLockout = false,
  ) => {
    setSaving(true)
    try {
      const updated = await updateSecuritySettings({
        ...patch,
        ...(patch.allowed_ips && notesChanged
          ? { allowed_ip_notes: Object.fromEntries(patch.allowed_ips.map((ip) => [ip, notes[ip]?.trim() || ''])) }
          : {}),
        ...(confirmOwnLockout ? { confirm_own_lockout: true } : {}),
      })
      setSettings(updated)
      if (patch.allowed_ips || patch.allowed_ip_notes) {
        setAddressList([...new Set(updated.allowed_ips)])
        setPendingIp('')
        setNotes(updated.allowed_ip_notes ?? {})
      }
      if (Object.keys(limitsDraft).some((key) => key in patch)) setLimitsDraft({})
      success('Настройки безопасности сохранены')
    } catch (err) {
      if (previousSettings) setSettings(previousSettings)
      const missingIp = ownIpNotAllowed(err)
      if (missingIp) {
        askAboutOwnLockout(missingIp, snapshot, patch, previousSettings)
        return
      }
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
    } finally {
      setSaving(false)
    }
  }

  const askAboutOwnLockout = (
    ip: string,
    snapshot: { settings: SecuritySettings; allowedIps: string },
    patch: Partial<SecuritySettings>,
    previousSettings?: SecuritySettings,
  ) => {
    const withOwnIp = [...parseAllowlistInput(snapshot.allowedIps).entries, ip]
    confirm({
      title: 'Вашего адреса нет в списке',
      description: `Сейчас вы открыли панель с ${ip}. Если сохранить так, она перестанет вас пускать.`,
      confirmLabel: 'Добавить мой адрес',
      children: (
        <Button
          type="button"
          variant="outline"
          onClick={() => {
            close()
            void persistSettings(snapshot, patch, previousSettings, true)
          }}
        >
          Сохранить без него
        </Button>
      ),
      onConfirm: () =>
        persistSettings(
          { ...snapshot, allowedIps: withOwnIp.join(', ') },
          { ...patch, allowed_ips: withOwnIp },
          previousSettings,
        ),
    })
  }

  const save = () => {
    if (!settings) return
    if (allowlistError) {
      notifyError(allowlistError)
      return
    }
    const patch =
      part === 'protection'
        ? limitsDraft
        : notesChanged && sameJson(allowlistParse.entries, settings.allowed_ips)
          ? { allowed_ip_notes: Object.fromEntries(addressList.map((ip) => [ip, notes[ip]?.trim() || ''])) }
          : { allowed_ips: allowlistParse.entries }
    void persistSettings({ settings, allowedIps }, patch)
  }

  const saveWithSettingsPatch = (patch: Partial<SecuritySettings>) => {
    if (saving || !settings) return
    const previous = settings
    const next = { ...settings, ...patch }
    // Выключение ограничения не отправляет список и не меняет периметр, поэтому его пропускаем.
    // В остальных случаях список проверяем на каждом сохранении: иначе опечатка в поле
    // молча отбрасывалась бы при смене другой настройки.
    if (patch.ip_restriction_enabled !== false) {
      const issue = allowlistSaveError(parseAllowlistInput(allowedIps), next.ip_restriction_enabled)
      if (issue) {
        notifyError(issue)
        return
      }
    }
    setSettings(next)
    void persistSettings({ settings: next, allowedIps }, patch, previous)
  }

  const toggleIpRestriction = (checked: boolean) => {
    if (!settings) return
    if (!checked) {
      saveWithSettingsPatch({ ip_restriction_enabled: false })
      return
    }
    const parsed = allowlistParse
    const issue = allowlistSaveError(parsed, true)
    if (issue) {
      notifyError(issue)
      return
    }
    // Включение сохраняет и набранный список: с пустым списком сервер откажет.
    saveWithSettingsPatch({ ip_restriction_enabled: true, allowed_ips: parsed.entries })
  }

  const handleUnban = async (ip: string) => {
    try {
      await unbanScannerIp(ip)
      success(`IP ${ip} разблокирован`)
      await loadBans()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка разблокировки')
    }
  }

  const handleClearBans = async () => {
    setClearingBans(true)
    try {
      const result = await clearScannerBans()
      success(result.message || 'Все баны сканеров сняты')
      await loadBans()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка снятия банов')
    } finally {
      setClearingBans(false)
    }
  }

  const handleRevokeSession = async (sessionId: string) => {
    setRevokingSession(sessionId)
    try {
      await revokeActiveWebSession(sessionId)
      success('Сессия отозвана')
      await loadSessions()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка отзыва сессии')
    } finally {
      setRevokingSession(null)
    }
  }

  const webhookDirty =
    savedWebhook != null &&
    (webhookUrl !== savedWebhook.url || Boolean(webhookSecret) || !sameJson(webhookSettings, savedWebhook))
  const auditDirty =
    savedAudit != null &&
    (auditHttpUrl !== savedAudit.http_url ||
      auditSyslogHost !== savedAudit.syslog_host ||
      Boolean(auditSecret) ||
      !sameJson(auditStream, savedAudit))
  const addressesChanged =
    !!settings && (!!pendingIp.trim() || notesChanged || addressList.join(', ') !== settings.allowed_ips.join(', '))
  const thresholdsChanged = (Object.keys(limitsDraft) as (keyof SecuritySettings)[]).some(
    (key) => limitsDraft[key] !== settings?.[key],
  )
  useUnsavedGuard(webhookDirty || auditDirty || addressesChanged || thresholdsChanged)

  const saveAuditStream = async (): Promise<boolean> => {
    if (!auditStream) return false
    setSavingAuditStream(true)
    try {
      const updated = await updateAuditStreamSettings({
        enabled: auditStream.enabled,
        mode: auditStream.mode,
        format: auditStream.format,
        http_url: auditHttpUrl,
        secret: auditSecret || undefined,
        syslog_host: auditSyslogHost,
        syslog_port: auditStream.syslog_port,
        syslog_protocol: auditStream.syslog_protocol,
      })
      setAuditStream(updated)
      setAuditHttpUrl(updated.http_url)
      setAuditSyslogHost(updated.syslog_host)
      setSavedAudit(updated)
      setAuditSecret('')
      success('Настройки пересылки журнала сохранены')
      return true
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить пересылку журнала')
      return false
    } finally {
      setSavingAuditStream(false)
    }
  }

  const runAuditStreamTest = async () => {
    setTestingAuditStream(true)
    try {
      if (!(await saveAuditStream())) return
      const res = await testAuditStream()
      const lines = Object.entries(res.results ?? {}).map(([channel, status]) => `${channel}: ${status}`)
      success(lines.length ? `Тест audit stream: ${lines.join('; ')}` : 'Тестовое событие отправлено')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Тест audit stream не удался')
    } finally {
      setTestingAuditStream(false)
    }
  }

  const confirmRevokeSession = (session: ActiveWebSession) => {
    confirm({
      ...webSessionRevokeConfirm(session),
      destructive: true,
      onConfirm: () => handleRevokeSession(session.session_id),
    })
  }

  const handleAddTempWhitelist = async (ip?: string) => {
    const targetIp = (ip ?? (tempIpInput.trim() || clientIp))?.trim()
    if (!targetIp) {
      notifyError('Не удалось определить IP-адрес')
      return
    }
    setAddingTemp(true)
    try {
      const updated = await addTempWhitelist(targetIp, tempHours)
      setSettings(updated)
      setTempIpInput('')
      success(`IP ${targetIp} добавлен на ${tempHours} ч.`)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка добавления IP')
    } finally {
      setAddingTemp(false)
    }
  }

  const handleRemoveTempWhitelist = async (ip: string) => {
    setRemovingTempIp(ip)
    try {
      const updated = await removeTempWhitelist(ip)
      setSettings(updated)
      success(`IP ${ip} удалён из временного whitelist`)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка удаления IP')
    } finally {
      setRemovingTempIp(null)
    }
  }

  const scannerDetailsVisible =
    settings?.block_scanners || Boolean(settings?.ip_restriction_enabled && settings?.block_ip_blocked_dwell)

  if (loading) {
    return <Spinner label="Загрузка настроек безопасности..." className="py-12" />
  }

  if (loadError && !settings) {
    return (
      <div className="space-y-3">
        <SettingsAlert variant="danger" title="Не удалось загрузить настройки безопасности">
          {loadError}
        </SettingsAlert>
        <Button type="button" variant="outline" size="sm" onClick={() => void load()}>
          Повторить
        </Button>
      </div>
    )
  }

  if (!settings) return null

  const term = query.trim().toLowerCase()
  const me = sessions.find((x) => x.is_current)?.username
  const others = sessions.filter((x) => me && x.username === me && !x.is_current)
  const matchingSessions = sessions.filter(
    (session) =>
      (scope === 'all' ||
        (scope === 'mine'
          ? session.username === me
          : /android|iphone|mobile/i.test(session.user_agent ?? '') === (scope === 'mobile'))) &&
      [session.username, session.remote_addr, session.user_agent].join(' ').toLowerCase().includes(term),
  )
  const matchingBans = bans.filter((ban) => ban.ip.toLowerCase().includes(term))
  const form = { ...settings, ...limitsDraft }
  const timeControl = (
    key: 'scanner_ban_seconds' | 'scanner_window_seconds' | 'ip_blocked_dwell_seconds',
    id: string,
    title: string,
    min: number,
    max: number,
  ) => {
    const unit = units[key] ?? 1
    const scale = unit === 1 ? 'сек' : unit === 60 ? 'мин' : 'ч'
    return (
      <div className="space-y-1.5">
        <Label htmlFor={id} className="text-xs">
          {title}, {scale}
        </Label>
        <div className="sc-time">
          <Input
            id={id}
            type="number"
            step="any"
            min={min / unit}
            max={max / unit}
            disabled={saving}
            value={form[key] / unit}
            onChange={(event) =>
              setLimitsDraft({ ...limitsDraft, [key]: Math.round(Number(event.target.value) * unit) })
            }
          />
          <select
            aria-label={'Единица · ' + title}
            value={unit}
            onChange={(event) => setUnits({ ...units, [key]: Number(event.target.value) })}
          >
            <option value={1}>сек</option>
            <option value={60}>мин</option>
            <option value={3600}>ч</option>
          </select>
        </div>
        <small>
          От {formatRemainingSeconds(min)} до {formatRemainingSeconds(max)}
        </small>
      </div>
    )
  }
  const valid = (value: number, min: number, max: number) => Number.isInteger(value) && value >= min && value <= max
  const invalidThreshold =
    !valid(form.scanner_max_attempts, 1, 20) ||
    !valid(form.scanner_ban_seconds, 60, 86400) ||
    !valid(form.scanner_window_seconds, 10, 3600) ||
    !valid(form.ip_blocked_dwell_seconds, 30, 3600)

  return (
    <div className="space-y-4">
      <InlineProgressBar active={saving} label="Сохранение настроек..." />

      {settings.ip_restriction_ineffective && (
        <SettingsAlert variant="warning" title="Ограничение по IP не действует">
          Переключатель включён, но список разрешённых адресов пуст — сейчас панель открыта всем. Добавьте хотя бы один
          адрес и нажмите «Сохранить» или выключите ограничение.
        </SettingsAlert>
      )}

      {part === 'security' && (
        <div className="sc-body sc-security">
          <div className="sc-summary">
            <span data-on={ipRestrictionActive}>
              {ipRestrictionActive ? 'Ограничение включено' : 'Ограничение выключено'}
            </span>
            <span>
              Ваш IP <b>{clientIp || 'не определён'}</b>
            </span>
            {publicAccessAvailable && (
              <Link className="inline-flex min-h-11 items-center text-primary hover:underline" to="/settings/config_delivery?part=public">
                Публичный доступ к маршрутам →
              </Link>
            )}
            {clientIp && !allowlistParse.entries.includes(clientIp) && (
              <button type="button" disabled={saving} onClick={() => setAddressList([...addressList, clientIp])}>
                Добавить мой IP
              </button>
            )}
          </div>

          <div className="sc-pair">
            <Card className="flex h-full min-w-0 flex-col">
              <CardHead
                icon={Network}
                title="Постоянный доступ"
                description="Разрешите вход только с доверенных адресов — особенно если панель доступна из интернета"
              />
              <CardContent className="flex flex-1 flex-col space-y-3">
                <ToggleRow
                  id="ip-restriction"
                  disabled={saving}
                  label="Разрешать вход только с указанных IP-адресов"
                  description="Остальные увидят страницу «Доступ ограничен». Список не действует на Mini App в Telegram (и для администратора), страницы клиентов, публичные ссылки и вебхук бота: их выключают отдельно, в «Модулях» и настройках Telegram"
                  checked={settings.ip_restriction_enabled}
                  onCheckedChange={toggleIpRestriction}
                />

                <div className="space-y-2 rounded-lg border border-border/70 bg-muted/20 p-4">
                  <Label htmlFor="allowed-ips">Разрешённые адреса</Label>
                  {addressList.map((ip) => (
                    <div key={ip} className="sc-entry">
                      <div>
                        <code>{ip}</code>
                        {ip === clientIp && <Badge variant="secondary">Ваш IP</Badge>}
                      </div>
                      <input
                        type="text"
                        maxLength={100}
                        disabled={saving}
                        aria-label={'Комментарий ' + ip}
                        placeholder="Комментарий"
                        value={notes[ip] ?? ''}
                        onChange={(e) => setNotes({ ...notes, [ip]: e.target.value })}
                      />
                      <Button
                        disabled={saving}
                        size="sm"
                        variant="ghost"
                        aria-label={'Удалить ' + ip}
                        onClick={() => setAddressList(addressList.filter((x) => x !== ip))}
                      >
                        <X size={15} />
                      </Button>
                    </div>
                  ))}
                  <div className="sc-add">
                    <Input
                      id="allowed-ips"
                      disabled={saving}
                      value={pendingIp}
                      onChange={(e) => setPendingIp(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault()
                          collect()
                        }
                      }}
                      placeholder="IP или подсеть"
                    />
                    <Button
                      variant="outline"
                      disabled={saving || !pending.entries.length || !!pending.invalid.length}
                      onClick={collect}
                    >
                      Добавить
                    </Button>
                  </div>
                  <small>Можно вставить несколько адресов через запятую или пробел.</small>
                  {allowlistError ? (
                    <p className="text-xs text-destructive">{allowlistError}</p>
                  ) : (
                    !ipRestrictionActive && (
                      <p className="text-xs text-muted-foreground">
                        Адреса начнут действовать после включения ограничения.
                      </p>
                    )
                  )}
                </div>

                {ipRestrictionActive && (
                  <>
                    <ToggleRow
                      id="whitelist-firewall"
                      label="Дополнительная блокировка на уровне сервера"
                      description={[
                        'Закрывает порт панели для всех, кроме адресов из списка (только при прямом подключении без Nginx — HTTP или HTTPS на uvicorn). Вместе с панелью закроются Mini App, страницы клиентов, публичные ссылки и вебхук бота.',
                        settings.whitelist_firewall_active && 'Сейчас включено.',
                        !settings.whitelist_firewall_applicable &&
                          'Недоступно: панель работает через Nginx или только на localhost.',
                        !settings.firewall_tools_ready &&
                          settings.whitelist_firewall_applicable &&
                          `Требуются системные средства: ${settings.firewall_tools_detail}`,
                      ]
                        .filter(Boolean)
                        .join(' ')}
                      checked={settings.whitelist_firewall}
                      disabled={saving || !settings.whitelist_firewall_applicable || !settings.firewall_tools_ready}
                      onCheckedChange={(checked) => saveWithSettingsPatch({ whitelist_firewall: checked })}
                    />
                  </>
                )}
                <div className="sc-actions">
                  {addressesChanged && (
                    <>
                      <small>Есть изменения</small>
                      <Button
                        variant="outline"
                        disabled={saving}
                        onClick={() => {
                          setNotes(settings.allowed_ip_notes ?? {})
                          setAddressList([...new Set(settings.allowed_ips)])
                          setPendingIp('')
                        }}
                      >
                        Отменить
                      </Button>
                    </>
                  )}
                  <Button onClick={save} disabled={saving || !addressesChanged || Boolean(allowlistError)}>
                    <Save size={16} />
                    Сохранить
                  </Button>
                </div>
              </CardContent>
            </Card>

            <Card className="flex h-full min-w-0 flex-col">
              <CardHead
                icon={Clock}
                title="Временный доступ"
                description="Разрешить вход с адреса на ограниченное время — без добавления в постоянный список"
              />
              <CardContent className="flex flex-1 flex-col space-y-3">
                {!ipRestrictionActive ? (
                  <div className="flex flex-1 items-start">
                    <SettingsAlert variant="info" className="w-full">
                      Включите ограничение по IP — тогда здесь можно выдать временный доступ.
                    </SettingsAlert>
                  </div>
                ) : (
                  <fieldset disabled={addingTemp} className="space-y-4">
                    <div className="space-y-2">
                      <Label>Срок доступа</Label>
                      <div className="flex flex-wrap gap-2">
                        {TEMP_HOURS.map((h) => (
                          <button
                            key={h}
                            type="button"
                            onClick={() => setTempHours(h)}
                            className={cn(
                              'rounded-lg border px-4 py-2 text-sm font-medium transition-all',
                              tempHours === h
                                ? 'border-primary/40 bg-primary/5 text-primary ring-1 ring-primary/20'
                                : 'border-border/70 hover:border-muted-foreground/30 hover:bg-muted/50',
                            )}
                          >
                            {h} ч.
                          </button>
                        ))}
                      </div>
                    </div>

                    <div className="space-y-2">
                      <Label htmlFor="temp-ip">IP-адрес (необязательно)</Label>
                      <Input
                        id="temp-ip"
                        value={tempIpInput}
                        onChange={(e) => setTempIpInput(e.target.value)}
                        placeholder={clientIp ? `Пусто = ${clientIp}` : '192.168.1.100'}
                        className="w-full font-mono"
                      />
                    </div>

                    <div className="flex flex-col gap-2 sm:flex-row">
                      <Button
                        type="button"
                        className="flex-1"
                        disabled={!clientIp}
                        onClick={() => handleAddTempWhitelist(clientIp ?? undefined)}
                      >
                        <Plus size={16} />
                        {addingTemp ? 'Добавление...' : 'Текущий IP'}
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        className="flex-1"
                        disabled={!tempIpInput.trim()}
                        onClick={() => handleAddTempWhitelist()}
                      >
                        Указанный IP
                      </Button>
                    </div>
                  </fieldset>
                )}

                {settings.temp_whitelist.length > 0 && (
                  <ul className="space-y-2 border-t border-border/70 pt-3">
                    <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                      Активные пропуска
                    </p>
                    {settings.temp_whitelist.map((entry) => (
                      <ListRow
                        key={entry.ip}
                        action={
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-8 w-8 text-muted-foreground hover:text-destructive"
                            disabled={!ipRestrictionActive || removingTempIp === entry.ip}
                            onClick={() => handleRemoveTempWhitelist(entry.ip)}
                            title="Удалить"
                          >
                            {removingTempIp === entry.ip ? '…' : <X size={14} />}
                          </Button>
                        }
                      >
                        <p className="truncate font-mono text-sm font-medium">{entry.ip}</p>
                        <p className="text-xs text-muted-foreground">
                          до {formatDateTime(entry.expires_at)} · {entry.hours} ч
                        </p>
                      </ListRow>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          </div>
        </div>
      )}
      {part === 'protection' && (
        <div className="sc-body sc-protection">
          {allowlistError && (
            <SettingsAlert variant="warning" title="Проверьте доступ по IP">
              {allowlistError}
            </SettingsAlert>
          )}

          <Card>
            <CardHead
              icon={ShieldAlert}
              title="Защита от перебора и сканирования"
              description="Временный запрет для адресов, которые продолжают обращаться к закрытой для них панели"
            />
            <CardContent className="space-y-3">
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                <ToggleRow
                  id="block-scanners"
                  disabled={saving}
                  label="Блокировать адреса, которые продолжают обращаться к закрытой панели"
                  description={
                    settings.ip_restriction_enabled
                      ? 'Считаются обращения с адресов не из белого списка. Неверные пароли сюда не входят: для них есть лимит попыток и капча.'
                      : 'Сейчас не действует: сначала включите ограничение по IP. Подбор пароля и без него сдерживают лимит попыток и капча.'
                  }
                  checked={settings.block_scanners}
                  onCheckedChange={(checked) => saveWithSettingsPatch({ block_scanners: checked })}
                />

                {settings.ip_restriction_enabled && (
                  <ToggleRow
                    id="block-dwell"
                    disabled={saving}
                    label="Блокировать «зависших» на странице отказа"
                    description="Адрес временно блокируется только для панели: SSH и VPN продолжают работать"
                    checked={settings.block_ip_blocked_dwell}
                    onCheckedChange={(checked) => saveWithSettingsPatch({ block_ip_blocked_dwell: checked })}
                  />
                )}
              </div>

              {settings.block_scanners && (
                <div className="sc-presets">
                  Режим защиты
                  {(
                    [
                      ['Мягкий', 12, 60, 600],
                      ['Обычный', 8, 60, 1800],
                      ['Строгий', 4, 120, 3600],
                    ] as const
                  ).map(([label, scanner_max_attempts, scanner_window_seconds, scanner_ban_seconds]) => (
                    <button
                      key={label}
                      type="button"
                      disabled={saving}
                      aria-pressed={
                        form.scanner_max_attempts === scanner_max_attempts &&
                        form.scanner_window_seconds === scanner_window_seconds &&
                        form.scanner_ban_seconds === scanner_ban_seconds
                      }
                      onClick={() =>
                        setLimitsDraft((prev) => ({
                          ...prev,
                          scanner_max_attempts,
                          scanner_window_seconds,
                          scanner_ban_seconds,
                        }))
                      }
                    >
                      {label}
                    </button>
                  ))}
                </div>
              )}
              {settings.block_scanners && (
                <div className="grid grid-cols-1 gap-3 rounded-lg border border-border/70 bg-muted/20 p-4 sm:grid-cols-2 md:grid-cols-3">
                  <div className="space-y-1.5">
                    <Label htmlFor="scanner-max" className="text-xs">
                      Отклонённых обращений
                    </Label>
                    <Input
                      id="scanner-max"
                      type="number"
                      disabled={saving}
                      min={1}
                      max={20}
                      value={form.scanner_max_attempts}
                      onChange={(e) =>
                        setLimitsDraft((prev) => ({ ...prev, scanner_max_attempts: Number(e.target.value) }))
                      }
                    />
                    <p className="text-[11px] text-muted-foreground">До блокировки</p>
                  </div>
                  {timeControl('scanner_ban_seconds', 'scanner-ban', 'Блокировка', 60, 86400)}
                  {timeControl('scanner_window_seconds', 'scanner-window', 'Окно', 10, 3600)}
                </div>
              )}

              {settings.block_ip_blocked_dwell && settings.ip_restriction_enabled && (
                <div className="max-w-sm space-y-1.5 rounded-lg border border-border/70 bg-muted/20 p-4">
                  {timeControl(
                    'ip_blocked_dwell_seconds',
                    'dwell-seconds',
                    'Макс. время на странице блокировки',
                    30,
                    3600,
                  )}
                </div>
              )}

              {scannerDetailsVisible && (
                <div className="flex flex-col-reverse gap-2 border-t border-border/70 pt-3 sm:flex-row sm:justify-end">
                  {thresholdsChanged && (
                    <Button variant="outline" disabled={saving} onClick={() => setLimitsDraft({})}>
                      Отменить
                    </Button>
                  )}
                  <Button
                    onClick={save}
                    disabled={saving || !thresholdsChanged || invalidThreshold || !!allowlistError}
                    className="w-full sm:w-auto"
                  >
                    <Save size={16} />
                    {saving ? 'Сохранение...' : 'Сохранить'}
                  </Button>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      )}
      {part === 'activity' && (
        <div className="sc-body sc-activity">
          <div className="sc-summary">
            <span>
              Веб-сессии <b>{sessionsError ? '—' : sessions.length}</b>
            </span>
            <span>
              Блокировки <b>{bansError ? '—' : bans.length}</b>
            </span>
            <Input
              type="search"
              aria-label="Поиск по сессиям и адресам"
              placeholder="Логин, IP или устройство"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <select aria-label="Фильтр сеансов" value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="all">Все сеансы</option>
              <option value="mine" disabled={!me}>
                Мои
              </option>
              <option value="mobile">Мобильные</option>
              <option value="desktop">Компьютеры</option>
            </select>
            <button
              type="button"
              disabled={refreshing}
              onClick={async () => {
                setRefreshing(true)
                try {
                  await Promise.all([loadSessions(), loadBans()])
                } finally {
                  setRefreshing(false)
                }
              }}
            >
              {refreshing ? 'Обновление…' : 'Обновить'}
            </button>
            {others.length > 0 && (
              <Button
                variant="outline"
                disabled={!!revokingSession || !!sessionsError}
                onClick={() =>
                  confirm({
                    title: 'Завершить остальные сеансы?',
                    description:
                      'Аккаунт ' +
                      me +
                      ' · сеансов для отключения: ' +
                      others.length +
                      '. Этот сеанс и другие пользователи останутся в сети.',
                    confirmLabel: 'Завершить сеансы',
                    destructive: true,
                    onConfirm: async () => {
                      setRevokingSession('others')
                      try {
                        for (const session of others) await revokeActiveWebSession(session.session_id)
                        success('Остальные сеансы завершены')
                      } catch {
                        notifyError('Не все сеансы удалось завершить')
                      } finally {
                        await loadSessions()
                        setRevokingSession(null)
                      }
                    },
                  })
                }
              >
                Завершить остальные сеансы
              </Button>
            )}
          </div>

          <div className="sc-pair">
            <Card className="flex h-full min-w-0 flex-col">
              <CardHead
                icon={Monitor}
                title="Веб-сессии"
                description="Открытые вкладки. «Отозвать» сразу завершает сессию на сервере."
                aside={
                  !sessionsError && sessions.length > 0 ? (
                    <Badge variant="secondary" className="shrink-0 tabular-nums">
                      {sessions.length}
                    </Badge>
                  ) : null
                }
              />
              <CardContent className="flex flex-1 flex-col">
                {sessionsError ? (
                  <BlockLoadError
                    title="Не удалось загрузить активные сессии"
                    message={sessionsError}
                    onRetry={() => void loadSessions()}
                  />
                ) : sessions.length === 0 ? (
                  <PanelEmpty
                    icon={Shield}
                    title="Нет активных сессий"
                    description="Сессии появятся после входа в панель"
                  />
                ) : (
                  <ul className="space-y-2">
                    {!matchingSessions.length && <li>Нет совпадений</li>}
                    {matchingSessions.map((s) => (
                      <ListRow
                        key={s.session_id}
                        action={!s.is_current && (
                          <Button
                            size="sm"
                            variant="outline"
                            className="gap-1.5"
                            disabled={!!revokingSession}
                            onClick={() => confirmRevokeSession(s)}
                          >
                            <LogOut size={14} />
                            {revokingSession === s.session_id ? '…' : 'Отозвать'}
                          </Button>
                        )}
                      >
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-medium">{s.username}</span>
                          {s.is_current ? <Badge variant="default">вы</Badge> : null}
                        </div>
                        <p className="mt-0.5 font-mono text-xs text-muted-foreground">{s.remote_addr || '—'}</p>
                        <p className="truncate text-xs text-muted-foreground" title={s.user_agent || ''}>
                          {s.user_agent || '—'}
                        </p>
                        <p className="mt-1 text-[11px] text-muted-foreground">
                          {LABEL_LAST_SEEN}: {formatDateTime(s.last_seen_at)}
                        </p>
                      </ListRow>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>

            <Card className="flex h-full min-w-0 flex-col">
              <CardHead
                icon={Ban}
                title="Заблокированные адреса"
                description="Адреса, которые сейчас не могут подключиться к панели"
                aside={
                  !bansError && bans.length > 0 ? (
                    <Badge variant="secondary" className="shrink-0 tabular-nums">
                      {bans.length}
                    </Badge>
                  ) : null
                }
              />
              <CardContent className="flex flex-1 flex-col space-y-3">
                {bansError ? (
                  <BlockLoadError
                    title="Не удалось загрузить активные блокировки"
                    message={bansError}
                    onRetry={() => void loadBans()}
                  />
                ) : bans.length === 0 ? (
                  <PanelEmpty
                    icon={ShieldOff}
                    title="Активных банов нет"
                    description="Заблокированные сканеры появятся здесь автоматически"
                  />
                ) : (
                  <>
                    <ul className="space-y-2">
                      {!matchingBans.length && <li>Нет совпадений</li>}
                      {matchingBans.map((b) => (
                        <ListRow
                          key={b.ip}
                          action={
                            <Button size="sm" variant="outline" className="gap-1.5" onClick={() => handleUnban(b.ip)}>
                              <Unlock size={14} />
                              Разблок.
                            </Button>
                          }
                        >
                          <p className="truncate font-mono text-sm font-medium">{b.ip}</p>
                          <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                            <span className="text-xs text-muted-foreground">
                              {formatRemainingSeconds(
                                Math.max(0, b.remaining_seconds - Math.floor((nowMs - bansLoadedAtMs) / 1000)),
                              )}
                            </span>
                            <Badge variant={b.long_term ? 'destructive' : 'secondary'} className="text-[10px]">
                              {b.strikes} попыток{b.long_term ? ' · долгий' : ''}
                            </Badge>
                          </div>
                        </ListRow>
                      ))}
                    </ul>
                    <SettingsDangerZone
                      title="Снять все блокировки"
                      description="Разблокирует сразу каждый адрес из списка — новый бан появится только после повторных попыток."
                    >
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={clearingBans}
                        onClick={() => confirm({
                          title: 'Снять все блокировки?',
                          description: `Будут разблокированы все адреса, в том числе скрытые фильтром. Сейчас в списке: ${bans.length}.`,
                          confirmLabel: 'Снять все',
                          destructive: true,
                          onConfirm: handleClearBans,
                        })}
                      >
                        {clearingBans ? 'Снятие...' : 'Снять все'}
                      </Button>
                    </SettingsDangerZone>
                  </>
                )}
              </CardContent>
            </Card>
          </div>
        </div>
      )}
      {part === 'integrations' && (
        <div className="sc-body sc-integrations">
          {' '}
          <div className="sc-pair">
            <Card className="flex h-full min-w-0 flex-col">
              <CardHead
                icon={Webhook}
                title="События по вебхуку"
                description="События из журнала действий на внешний URL"
              />
              <CardContent className="flex flex-1 flex-col space-y-3">
                {webhookError ? (
                  <BlockLoadError
                    title="Не удалось загрузить настройки уведомлений"
                    message={webhookError}
                    onRetry={() => void loadWebhooks()}
                  />
                ) : (
                  <>
                    <ToggleRow
                      id="webhook-enabled"
                      label="Отправлять события на внешний URL"
                      description="Интеграция с системами мониторинга и автоматизации"
                      checked={webhookSettings?.enabled ?? false}
                      onCheckedChange={(checked) =>
                        setWebhookSettings((prev) => (prev ? { ...prev, enabled: checked } : prev))
                      }
                    />

                    {webhookSettings?.enabled && (
                      <div className="space-y-3 rounded-lg border border-border/70 bg-muted/20 p-4">
                        <div className="space-y-2">
                          <Label htmlFor="webhook-url">Адрес для уведомлений</Label>
                          <Input
                            id="webhook-url"
                            value={webhookUrl}
                            onChange={(e) => setWebhookUrl(e.target.value)}
                            placeholder="https://example.com/hooks/adminpanel"
                          />
                        </div>
                        <div className="space-y-2">
                          <Label htmlFor="webhook-secret">Секретный ключ</Label>
                          <Input
                            id="webhook-secret"
                            type="password"
                            value={webhookSecret}
                            onChange={(e) => setWebhookSecret(e.target.value)}
                            placeholder={webhookSettings?.secret_configured ? '••••••••' : 'не задан'}
                          />
                        </div>
                        {webhookSettings.events?.length ? (
                          <div className="space-y-2">
                            <Label className="text-xs">События</Label>
                            <div className="grid gap-1 sm:grid-cols-2">
                              {webhookSettings.events.map((event) => (
                                <label
                                  key={event.key}
                                  className="flex cursor-pointer items-center gap-2 rounded-lg border border-border/70 bg-card/50 px-2.5 py-2 text-sm transition-colors hover:bg-muted/50"
                                >
                                  <input
                                    type="checkbox"
                                    checked={event.enabled}
                                    onChange={(e) =>
                                      setWebhookSettings((prev) =>
                                        prev
                                          ? {
                                              ...prev,
                                              events: prev.events.map((item) =>
                                                item.key === event.key ? { ...item, enabled: e.target.checked } : item,
                                              ),
                                            }
                                          : prev,
                                      )
                                    }
                                    className="h-4 w-4 rounded border"
                                  />
                                  <span className="text-xs">{event.label}</span>
                                </label>
                              ))}
                            </div>
                          </div>
                        ) : null}
                      </div>
                    )}
                    {webhookSettings && Boolean(webhookSettings.pending_count || webhookSettings.failed_count) && (
                      <SettingsAlert variant="warning" title="Не всё доставлено">
                        В очереди: {webhookSettings.pending_count ?? 0} · не доставлено:{' '}
                        {webhookSettings.failed_count ?? 0}
                        {webhookSettings.last_error && (
                          <span className="block break-words">Последняя ошибка: {webhookSettings.last_error}</span>
                        )}
                      </SettingsAlert>
                    )}
                    {webhookDirty && <UnsavedNote />}
                    <Button
                      className="mt-auto w-full"
                      variant={webhookSettings?.enabled ? 'default' : 'outline'}
                      disabled={savingWebhooks || !webhookDirty}
                      onClick={async () => {
                        setSavingWebhooks(true)
                        try {
                          const updated = await updateEventWebhookSettings({
                            url: webhookUrl,
                            secret: webhookSecret || undefined,
                            enabled: webhookSettings?.enabled,
                            events: webhookSettings?.events.map((e) => ({ key: e.key, enabled: e.enabled })),
                          })
                          setWebhookSettings(updated)
                          setWebhookUrl(updated.url)
                          setSavedWebhook(updated)
                          setWebhookSecret('')
                          success('Настройки уведомлений сохранены')
                        } catch (err) {
                          notifyError(
                            err instanceof ApiError ? err.message : 'Не удалось сохранить настройки уведомлений',
                          )
                        } finally {
                          setSavingWebhooks(false)
                        }
                      }}
                    >
                      <Save size={16} />
                      {savingWebhooks ? 'Сохранение…' : 'Сохранить'}
                    </Button>
                  </>
                )}
              </CardContent>
            </Card>

            <Card className="flex h-full min-w-0 flex-col">
              <CardHead
                icon={Shield}
                title="Журнал во внешнюю систему"
                description="SIEM, syslog или HTTP для продвинутых сценариев"
              />
              <CardContent className="flex flex-1 flex-col space-y-3">
                {auditStreamError ? (
                  <BlockLoadError
                    title="Не удалось загрузить настройки журнала"
                    message={auditStreamError}
                    onRetry={() => void loadAuditStream()}
                  />
                ) : (
                  <>
                    <ToggleRow
                      id="audit-stream-enabled"
                      label="Пересылать журнал действий"
                      description="HTTP-эндпоинт или syslog для мониторинга безопасности"
                      checked={auditStream?.enabled ?? false}
                      onCheckedChange={(checked) =>
                        setAuditStream((prev) => (prev ? { ...prev, enabled: checked } : prev))
                      }
                    />

                    {auditStream?.enabled && (
                      <div className="space-y-3 rounded-lg border border-border/70 bg-muted/20 p-4">
                        <div className="grid gap-3 sm:grid-cols-2">
                          <div className="space-y-2">
                            <Label htmlFor="audit-mode">Режим</Label>
                            <Select
                              value={auditStream.mode ?? 'http'}
                              onValueChange={(value) =>
                                setAuditStream((prev) =>
                                  prev ? { ...prev, mode: value as AuditStreamSettings['mode'] } : prev,
                                )
                              }
                            >
                              <SelectTrigger id="audit-mode">
                                <SelectValue />
                              </SelectTrigger>
                              <SelectContent>
                                <SelectItem value="http">HTTP</SelectItem>
                                <SelectItem value="syslog">Syslog</SelectItem>
                                <SelectItem value="both">HTTP + Syslog</SelectItem>
                              </SelectContent>
                            </Select>
                          </div>
                          <div className="space-y-2">
                            <Label htmlFor="audit-format">Формат</Label>
                            <Select
                              value={auditStream.format ?? 'json'}
                              onValueChange={(value) =>
                                setAuditStream((prev) =>
                                  prev ? { ...prev, format: value as AuditStreamSettings['format'] } : prev,
                                )
                              }
                            >
                              <SelectTrigger id="audit-format">
                                <SelectValue />
                              </SelectTrigger>
                              <SelectContent>
                                <SelectItem value="json">JSON</SelectItem>
                                <SelectItem value="cef">CEF</SelectItem>
                              </SelectContent>
                            </Select>
                          </div>
                        </div>
                        {(auditStream.mode === 'http' || auditStream.mode === 'both') && (
                          <div className="space-y-3 rounded-lg border bg-card/50 p-3">
                            <div className="space-y-2">
                              <Label htmlFor="audit-http-url">HTTP URL</Label>
                              <Input
                                id="audit-http-url"
                                value={auditHttpUrl}
                                onChange={(e) => setAuditHttpUrl(e.target.value)}
                                placeholder="https://siem.example.com/ingest"
                              />
                            </div>
                            <div className="space-y-2">
                              <Label htmlFor="audit-http-secret">Ключ подписи (HMAC)</Label>
                              <Input
                                id="audit-http-secret"
                                type="password"
                                value={auditSecret}
                                onChange={(e) => setAuditSecret(e.target.value)}
                                placeholder={auditStream.secret_configured ? '••••••••' : ''}
                              />
                            </div>
                          </div>
                        )}
                        {(auditStream.mode === 'syslog' || auditStream.mode === 'both') && (
                          <div className="grid gap-3 rounded-lg border bg-card/50 p-3 sm:grid-cols-2">
                            <div className="space-y-2">
                              <Label htmlFor="audit-syslog-host">Хост syslog</Label>
                              <Input
                                id="audit-syslog-host"
                                value={auditSyslogHost}
                                onChange={(e) => setAuditSyslogHost(e.target.value)}
                                placeholder="127.0.0.1"
                              />
                            </div>
                            <div className="space-y-2">
                              <Label htmlFor="audit-syslog-port">Порт</Label>
                              <Input
                                id="audit-syslog-port"
                                type="number"
                                value={auditStream.syslog_port ?? 514}
                                onChange={(e) =>
                                  setAuditStream((prev) =>
                                    prev ? { ...prev, syslog_port: Number(e.target.value) || 514 } : prev,
                                  )
                                }
                              />
                            </div>
                          </div>
                        )}
                        <Button
                          variant="outline"
                          className="w-full"
                          disabled={testingAuditStream || savingAuditStream}
                          onClick={() => void runAuditStreamTest()}
                        >
                          {testingAuditStream ? 'Тест…' : 'Тестовое событие'}
                        </Button>
                      </div>
                    )}
                    {auditDirty && <UnsavedNote />}
                    <Button
                      className="mt-auto w-full"
                      variant={auditStream?.enabled ? 'default' : 'outline'}
                      disabled={savingAuditStream || testingAuditStream || !auditDirty}
                      onClick={() => void saveAuditStream()}
                    >
                      <Save size={16} />
                      {savingAuditStream ? 'Сохранение…' : 'Сохранить'}
                    </Button>
                  </>
                )}
              </CardContent>
            </Card>
          </div>
        </div>
      )}
      {part === 'secrets' && (
        <div className="sc-body sc-secrets">
          {' '}
          <SecretsRotationWizard />
        </div>
      )}
      <ConfirmDialogHost dialogProps={dialogProps} />
    </div>
  )
}
