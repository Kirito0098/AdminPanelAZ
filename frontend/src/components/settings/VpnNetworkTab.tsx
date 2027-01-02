import './publication.css'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { PublicationHistory, PublicationStatus } from './PublicationHeader'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useOutletContext, useSearchParams } from 'react-router-dom'
import {
  ApiError,
  getBackgroundTask,
  getBackgroundTaskForApiBase,
  getVpnNetworkDomainSsl,
  getVpnNetworkPortStatus,
  getVpnNetworkSettings,
  publishVpnNetwork,
} from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import CloudflareProxyCard from '@/components/settings/CloudflareProxyCard'
import PublishAccessWizard from '@/components/settings/PublishAccessWizard'
import PublishAwaitDialog, { type PublishAwaitDialogState } from '@/components/settings/PublishAwaitDialog'
import DdnsSettingsCard from '@/components/settings/DdnsSettingsCard'
import SettingsAlert from '@/components/settings/SettingsAlert'
import Spinner from '@/components/ui/Spinner'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useNotifications } from '@/context/NotificationContext'
import { useBackgroundTaskState, useProgress } from '@/context/ProgressContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import type {
  VpnNetworkPortStatus,
  VpnNetworkPublishMode,
  VpnNetworkPublishModeKey,
  VpnNetworkDomainSslStatus,
  VpnNetworkSettings,
} from '@/types'
import {
  buildPublishConfirmPlan,
  domainChangeTodo,
  currentDomainSslStatus,
  domainFromSslSuggestion,
  formatAzVpnHostConflictMessage,
  guessPublishAccessUrl,
  inlinePublishWarnings,
  isPublishPathMovedPollMessage,
  isPublishStartTransientError,
  isPublishTransientRestartError,
  formatPublishStartError,
  panelDomainConflictsAzHosts,
  publishConflictTaskId,
  PUBLISH_CONFIRM_NOTICE,
  PUBLISH_START_LOST_CONNECTION_NOTICE,
  resolvePublishTaskErrorMessage,
} from '@/components/settings/publishWizardUi'
import { apiBase, apiBaseForAccessPath, isValidAccessPath, normalizeAccessPathInput } from '@/lib/panelBase'

function envRowValue(rows: VpnNetworkSettings['env_rows'], labelPrefix: string): string {
  const row = rows.find((r) => r.label.startsWith(labelPrefix))
  return row && row.value !== '—' ? row.value : ''
}

const PUBLISH_MODE_ORDER = [
  'nginx_le',
  'nginx_custom',
  'nginx_selfsigned',
  'uvicorn_le',
  'uvicorn_custom',
  'uvicorn_selfsigned',
  'http_direct',
]

function orderPublishModes(modes: VpnNetworkPublishMode[]): VpnNetworkPublishMode[] {
  const byKey = new Map(modes.map((mode) => [mode.key, mode]))
  const ordered: VpnNetworkPublishMode[] = []
  for (const key of PUBLISH_MODE_ORDER) {
    const mode = byKey.get(key)
    if (mode) ordered.push(mode)
  }
  for (const mode of modes) {
    if (!ordered.some((entry) => entry.key === mode.key)) ordered.push(mode)
  }
  return ordered
}

export default function VpnNetworkTab() {
  const { error: notifyError } = useNotifications()
  const { trackBackgroundTask } = useProgress()
  const { backgroundTaskPolling } = useBackgroundTaskState()
  const { isEnabled } = useFeatureModules()
  const clientPortalEnabled = isEnabled('client_portal')
  const { confirm, dialogProps } = useConfirmDialog()
  const [searchParams, setSearchParams] = useSearchParams()
  const activeInnerTab = useMemo(() => {
    const raw = searchParams.get('tab')
    return raw === 'cloudflare' || raw === 'ddns' ? raw : 'publish'
  }, [searchParams])
  const setActiveInnerTab = useCallback(
    (value: string) => {
      const next = value === 'cloudflare' || value === 'ddns' ? value : 'publish'
      setSearchParams(
        (prev) => {
          const params = new URLSearchParams(prev)
          if (next === 'publish') params.delete('tab')
          else params.set('tab', next)
          return params
        },
        { replace: true },
      )
    },
    [setSearchParams],
  )
  const [settings, setSettings] = useState<VpnNetworkSettings | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [selectedMode, setSelectedMode] = useState<string>('nginx_le')
  const [backendPort, setBackendPort] = useState('8000')
  const [domain, setDomain] = useState('')
  const [email, setEmail] = useState('')
  const [httpsPublicPort, setHttpsPublicPort] = useState('443')
  const [httpAcmePort, setHttpAcmePort] = useState('80')
  const [sslCert, setSslCert] = useState('')
  const [sslKey, setSslKey] = useState('')
  const [accessPath, setAccessPath] = useState('')
  const [nginxSubpathIntegrate, setNginxSubpathIntegrate] = useState(false)
  const [configurePortal, setConfigurePortal] = useState(false)
  const [portalDomain, setPortalDomain] = useState('')
  const [publishAwait, setPublishAwait] = useState<PublishAwaitDialogState | null>(null)
  const { publicationPending } = useOutletContext<{ publicationPending: boolean }>()
  useEffect(() => {
    if (publicationPending && publishAwait && publishAwait.status !== 'failed' && !publishAwait.restartCommand) {
      setPublishAwait(null)
      window.scrollTo(0, 0)
    }
  }, [publicationPending, publishAwait])
  const readonly = useHaReplicaReadonly()
  const [cf, setCf] = useState(false)
  const [cfDirty, setCfDirty] = useState(false)
  const [ddnsDirty, setDdnsDirty] = useState(false)
  const [ddnsVisited, setDdnsVisited] = useState(false)
  const [pathEnabled, setPathEnabled] = useState(false)
  const previousPath = useRef('/admin')
  useEffect(() => {
    if (activeInnerTab === 'ddns') setDdnsVisited(true)
  }, [activeInnerTab])
  const [domainSslStatus, setDomainSslStatus] = useState<VpnNetworkDomainSslStatus | null>(null)
  const [portStatuses, setPortStatuses] = useState<Record<string, VpnNetworkPortStatus | null>>({})
  const userPickedModeRef = useRef(false)
  const hasSettingsRef = useRef(false)
  const suppressSslAutofillRef = useRef(false)
  const domainSslSeqRef = useRef(0)
  const portStatusSeqRef = useRef(0)
  const notifyErrorRef = useRef(notifyError)
  notifyErrorRef.current = notifyError

  const loadSettings = useCallback(async (options?: { syncSelectedMode?: boolean }) => {
    const syncSelectedMode = options?.syncSelectedMode ?? false
    if (!hasSettingsRef.current) {
      setLoading(true)
    }
    setLoadError(null)
    try {
      const data = await getVpnNetworkSettings()
      setSettings(data)
      hasSettingsRef.current = true
      setNginxSubpathIntegrate(Boolean(data.shared_domain_status_openvpn || data.shared_domain_foreign_vhost))
      setConfigurePortal(false)
      setEmail('')
      setBackendPort(data.backend_port || '8000')
      setDomain(envRowValue(data.env_rows, 'DOMAIN'))
      setHttpsPublicPort(envRowValue(data.env_rows, 'HTTPS_PUBLIC_PORT') || '443')
      setHttpAcmePort(envRowValue(data.env_rows, 'HTTP_ACME_PORT') || '80')
      const certVal = data.known_ssl_cert || envRowValue(data.env_rows, 'SSL_CERT')
      setSslCert(certVal)
      const keyVal = data.known_ssl_key || envRowValue(data.env_rows, 'SSL_KEY')
      setSslKey(keyVal)
      suppressSslAutofillRef.current = Boolean(certVal && keyVal)
      const accessPathVal = envRowValue(data.env_rows, 'ACCESS_PATH')
      const path = isValidAccessPath(accessPathVal) ? normalizeAccessPathInput(accessPathVal) : accessPathVal
      setAccessPath(path)
      setPathEnabled(!!path)
      if (path) previousPath.current = path
      setPortalDomain(data.portal_domain || data.suggested_portal_domain || '')
      if (syncSelectedMode && !userPickedModeRef.current) {
        const active = data.active_publish_mode
        if (active && data.publish_modes?.some((m) => m.key === active)) {
          setSelectedMode(active)
        } else if (data.publish_modes?.length) {
          setSelectedMode(data.publish_modes[0].key)
        }
      }
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Ошибка загрузки'
      setLoadError(message)
      notifyErrorRef.current(message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadSettings({ syncSelectedMode: true })
  }, [loadSettings])

  useEffect(() => {
    const host = domain.trim().split(':')[0]
    if (!host) {
      setDomainSslStatus(null)
      return
    }
    // Статус прежнего хоста не должен висеть, пока идёт проверка нового.
    setDomainSslStatus(null)
    const seq = ++domainSslSeqRef.current
    const timer = window.setTimeout(() => {
      void getVpnNetworkDomainSsl(host)
        .then((data) => {
          if (seq === domainSslSeqRef.current) setDomainSslStatus(data)
        })
        .catch(() => {
          if (seq === domainSslSeqRef.current) setDomainSslStatus(null)
        })
    }, 300)
    return () => window.clearTimeout(timer)
  }, [domain])

  const selectedModeInfo: VpnNetworkPublishMode | undefined = settings?.publish_modes?.find(
    (m) => m.key === selectedMode,
  )

  useEffect(() => {
    const usesNginxPorts = selectedModeInfo?.uses_nginx_ports === true
    const checks: Array<{ key: string; port: number; role: 'backend' | 'nginx_https' | 'nginx_http' }> = []
    const backend = Number(backendPort)
    if (Number.isInteger(backend) && backend >= 1 && backend <= 65535) {
      checks.push({ key: 'backend', port: backend, role: 'backend' })
    }
    if (usesNginxPorts) {
      const https = Number(httpsPublicPort)
      const http = Number(httpAcmePort)
      if (Number.isInteger(https) && https >= 1 && https <= 65535) {
        checks.push({ key: 'nginx_https', port: https, role: 'nginx_https' })
      }
      if (Number.isInteger(http) && http >= 1 && http <= 65535) {
        checks.push({ key: 'nginx_http', port: http, role: 'nginx_http' })
      }
    }

    if (checks.length === 0) {
      setPortStatuses({})
      return
    }

    const seq = ++portStatusSeqRef.current
    const timer = window.setTimeout(() => {
      void Promise.all(
        checks.map(async (check) => {
          try {
            const data = await getVpnNetworkPortStatus(check.port, check.role)
            return [check.key, data] as const
          } catch {
            return [check.key, null] as const
          }
        }),
      ).then((entries) => {
        if (seq !== portStatusSeqRef.current) return
        setPortStatuses(Object.fromEntries(entries))
      })
    }, 350)

    return () => window.clearTimeout(timer)
  }, [backendPort, httpsPublicPort, httpAcmePort, selectedModeInfo?.uses_nginx_ports])

  useEffect(() => {
    if (!selectedModeInfo?.requires_ssl_cert || !settings) return
    if (suppressSslAutofillRef.current) return
    if (sslCert.trim() && sslKey.trim()) return
    if (settings.known_ssl_cert && settings.known_ssl_key) {
      setSslCert(settings.known_ssl_cert)
      setSslKey(settings.known_ssl_key)
    }
  }, [
    selectedMode,
    selectedModeInfo?.requires_ssl_cert,
    settings?.known_ssl_cert,
    settings?.known_ssl_key,
    settings,
  ])

  // Статус SSL применим, только пока введён тот же хост, для которого его проверяли.
  const sslStatus = currentDomainSslStatus(domainSslStatus, domain)

  const current = (name:string) => envRowValue(settings?.env_rows || [], name)
  const dirty = Boolean(settings && (
    selectedMode !== (settings.active_publish_mode || settings.publish_modes[0]?.key) ||
    backendPort !== (settings.backend_port || '8000') || configurePortal ||
    (selectedMode !== 'http_direct' && domain !== current('DOMAIN')) ||
    (selectedMode.startsWith('nginx_') && (
      httpsPublicPort !== (current('HTTPS_PUBLIC_PORT') || '443') || httpAcmePort !== (current('HTTP_ACME_PORT') || '80') ||
      pathEnabled !== Boolean(current('ACCESS_PATH')) || accessPath !== current('ACCESS_PATH') ||
      (pathEnabled && nginxSubpathIntegrate !== Boolean(settings.shared_domain_foreign_vhost || settings.shared_domain_status_openvpn))
    )) ||
    (selectedMode.endsWith('_le') && email.trim()) ||
    (selectedMode.endsWith('_custom') && (sslCert !== (settings.known_ssl_cert || current('SSL_CERT')) ||
      sslKey !== (settings.known_ssl_key || current('SSL_KEY'))))
  ))
  useUnsavedGuard(dirty && !publishAwait)

  const handlePublish = () => {
    if (readonly || publicationPending) return
    if (!selectedModeInfo) {
      notifyError('Режим публикации не выбран или не загружен')
      return
    }

    const isUvicornHttps = selectedModeInfo.uses_uvicorn_https_port === true
    const port = Number(backendPort)
    const httpsPort = Number(isUvicornHttps ? backendPort : httpsPublicPort)
    const httpPort = Number(httpAcmePort)
    if (!Number.isInteger(port) || port < 1 || port > 65535) {
      notifyError(
        isUvicornHttps
          ? 'Укажите корректный HTTPS-порт (от 1 до 65535)'
          : 'Укажите корректный порт приложения (от 1 до 65535)',
      )
      return
    }
    if (selectedModeInfo.uses_nginx_ports) {
      if (!Number.isInteger(httpsPort) || httpsPort < 1 || httpsPort > 65535) {
        notifyError('Укажите корректный порт HTTPS')
        return
      }
      if (!Number.isInteger(httpPort) || httpPort < 1 || httpPort > 65535) {
        notifyError('Укажите корректный порт HTTP (ACME)')
        return
      }
      if (port === httpsPort || port === httpPort) {
        notifyError('Порт приложения не должен совпадать с публичными портами Nginx')
        return
      }
      if (httpPort === httpsPort) {
        notifyError('Порт HTTP (ACME) не должен совпадать с портом HTTPS')
        return
      }
    }
    if (selectedModeInfo.requires_domain && !domain.trim()) {
      notifyError('Укажите адрес сайта (домен)')
      return
    }
    const reservedAzHosts = [
      ...new Set([...(settings?.az_vpn_hosts || []), ...(sslStatus?.az_vpn_hosts || [])]),
    ]
    if (sslStatus?.az_vpn_host_conflict || panelDomainConflictsAzHosts(domain, reservedAzHosts)) {
      notifyError(formatAzVpnHostConflictMessage(domain, reservedAzHosts, sslStatus?.az_vpn_conflict_message))
      return
    }
    if (selectedModeInfo.requires_ssl_cert) {
      const hasPaths = sslCert.trim() && sslKey.trim()
      const hasKnown = Boolean(settings?.known_ssl_cert && settings?.known_ssl_key)
      const hasSuggestions = (settings?.ssl_cert_suggestions?.length ?? 0) > 0
      if (!hasPaths && !hasKnown && !hasSuggestions) {
        notifyError('Укажите пути к сертификату и приватному ключу')
        return
      }
    }
    const rawAccessPath = accessPath.trim()
    if (rawAccessPath && !isValidAccessPath(rawAccessPath)) {
      notifyError(
        'Некорректный путь доступа (ACCESS_PATH). Допустимы латинские буквы, цифры, «_» и «-» в сегментах через «/».',
      )
      return
    }
    const normalizedAccessPath = normalizeAccessPathInput(rawAccessPath)
    if (pathEnabled && !normalizedAccessPath) {
      notifyError('Укажите путь к панели или выберите «Только домен».')
      return
    }
    const integrate = Boolean(
      normalizedAccessPath &&
        nginxSubpathIntegrate &&
        (showGenericSubpathIntegrate || showStatusOpenVpnIntegrate),
    )
    if (normalizedAccessPath && !selectedMode.startsWith('nginx_')) {
      notifyError('Путь доступа (ACCESS_PATH) поддерживается только с режимами Nginx')
      return
    }

    const confirmPlan = buildPublishConfirmPlan(
      selectedMode,
      selectedModeInfo,
      settings,
      domain,
      backendPort,
      httpsPublicPort,
      domainLetsEncrypt,
      normalizedAccessPath,
      integrate,
    )
    const todoAfterDomainChange = selectedMode === 'http_direct' ? [] : domainChangeTodo(domain, settings)
    confirm({
      title: 'Применить настройки доступа?',
      description: (
        <span>
          Режим: <strong>{selectedModeInfo.title}</strong>. {PUBLISH_CONFIRM_NOTICE}
        </span>
      ),
      alert: {
        variant: confirmPlan.alertVariant,
        title: confirmPlan.alertTitle,
        children: (
          <ul className="list-disc space-y-1.5 pl-4 text-sm leading-relaxed">
            {confirmPlan.bullets.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        ),
      },
      children: (
        <div className="space-y-3">
          {todoAfterDomainChange.length > 0 && (
            <SettingsAlert variant="warning" title="Домен меняется. Что придётся сделать после">
              <ul className="list-disc space-y-1.5 pl-4">
                {todoAfterDomainChange.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </SettingsAlert>
          )}
          {selectedMode.startsWith('nginx_') && <details>
            <summary className="cursor-pointer text-primary">Предпросмотр Nginx</summary>
            <div className="pd-config">HTTPS · {domain}:{httpsPort}<br/>
              HTTP · {httpPort}<br/>Путь · {normalizedAccessPath || '/'}<br/>
              Приложение · 127.0.0.1:{port}<br/>Интеграция · {integrate ? 'Да' : 'Нет'}
            </div>
          </details>}
          {clientPortalEnabled && configurePortal && <p>Портал · {portalDomain}</p>}
          <div className="rounded-lg border bg-muted/25 px-3 py-2.5 text-sm">
            <dl className="grid gap-1.5">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                <dt className="text-muted-foreground">Домен</dt>
                <dd className="font-mono text-xs">{domain.trim() || '—'}</dd>
              </div>
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                <dt className="text-muted-foreground">Порт приложения</dt>
                <dd className="font-mono text-xs">{backendPort}</dd>
              </div>
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                <dt className="text-muted-foreground">Путь доступа</dt>
                <dd className="font-mono text-xs">{accessPath.trim() || '/'}</dd>
              </div>
              {confirmPlan.accessUrl && (
                <div className="space-y-2">
                  <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                    <dt className="text-muted-foreground">Адрес после применения</dt>
                    <dd className="break-all font-mono text-xs text-primary">{confirmPlan.accessUrl}</dd>
                  </div>
                  <p className="text-xs leading-relaxed text-muted-foreground">
                    Сохраните этот адрес до применения настроек.
                  </p>
                </div>
              )}
            </dl>
          </div>
        </div>
      ),
      confirmLabel: 'Применить',
      destructive: confirmPlan.destructive,
      onConfirm: async () => {
        userPickedModeRef.current = false
        const expectedAccessUrl = confirmPlan.accessUrl?.trim() || ''
        const fallbackApiBase = normalizedAccessPath ? apiBaseForAccessPath(normalizedAccessPath) : null
        const publishTaskFetcher = async (taskId: string) => {
          try {
            return await getBackgroundTask(taskId)
          } catch (err) {
            if (
              fallbackApiBase &&
              fallbackApiBase !== apiBase &&
              err instanceof ApiError &&
              (err.status === 404 || err.status === 502 || err.status === 503)
            ) {
              return await getBackgroundTaskForApiBase(taskId, fallbackApiBase)
            }
            throw err
          }
        }
        const publishPollOptions = {
          showProgress: false as const,
          fetchTask: fallbackApiBase && fallbackApiBase !== apiBase ? publishTaskFetcher : undefined,
          formatPollError: (message: string) => resolvePublishTaskErrorMessage(message, expectedAccessUrl),
          isTransientPollError: (err: unknown, message: string) =>
            isPublishTransientRestartError(err, message) ||
            isPublishPathMovedPollMessage(message, expectedAccessUrl),
        }
        const startPublishTracking = (taskId: string, fallbackMessage?: string) => {
          setPublishAwait({ accessUrl: expectedAccessUrl, status: 'running' })
          trackBackgroundTask(taskId, {
            ...publishPollOptions,
            onComplete: (task) => {
              const result = task?.result as
                | {
                    requires_manual_restart?: boolean
                    panel_restarted?: boolean
                    restart_command?: string
                    access_url?: string
                  }
                | undefined
              const restartCmd =
                result?.restart_command ||
                settings?.panel_restart_command ||
                'sudo systemctl restart adminpanelaz'
              const accessUrl = result?.access_url?.trim() || expectedAccessUrl
              const baseMessage = task?.message || fallbackMessage || 'Настройки применены'
              setPublishAwait({
                accessUrl,
                status: 'completed',
                message: result?.requires_manual_restart
                  ? `${baseMessage}. Перезапустите панель вручную:`
                  : baseMessage,
                restartCommand: result?.requires_manual_restart ? restartCmd : undefined,
              })
              userPickedModeRef.current = false
              void loadSettings({ syncSelectedMode: true })
            },
            onError: (task, message) => {
              if (task?.status === 'failed') {
                setPublishAwait({
                  accessUrl: expectedAccessUrl,
                  status: 'failed',
                  message: task.error || task.message || message,
                })
                return
              }
              if (
                expectedAccessUrl &&
                (isPublishPathMovedPollMessage(message, expectedAccessUrl) ||
                  isPublishTransientRestartError(null, message))
              ) {
                return
              }
              setPublishAwait({
                accessUrl: expectedAccessUrl,
                status: 'failed',
                message: task?.error || task?.message || message,
              })
            },
          })
        }
        try {
          const resp = await publishVpnNetwork({
            mode: selectedMode as VpnNetworkPublishModeKey,
            backend_port: port,
            domain: domain.trim().split(':')[0] || null,
            email: email.trim() || null,
            https_public_port: httpsPort,
            http_acme_port: httpPort,
            ssl_cert: sslCert.trim() || null,
            ssl_key: sslKey.trim() || null,
            access_path: normalizedAccessPath || null,
            nginx_subpath_integrate: integrate,
            configure_portal: clientPortalEnabled && configurePortal,
            portal_domain:
              clientPortalEnabled && configurePortal ? portalDomain.trim().split(':')[0] || null : null,
          })
          startPublishTracking(resp.task_id, resp.message)
        } catch (err) {
          const conflictTaskId = publishConflictTaskId(err)
          if (conflictTaskId) {
            startPublishTracking(conflictTaskId)
            return
          }
          if (isPublishStartTransientError(err)) {
            setPublishAwait({
              accessUrl: expectedAccessUrl,
              status: 'running',
              message: PUBLISH_START_LOST_CONNECTION_NOTICE,
              allowDismissWhileRunning: true,
            })
            return
          }
          setPublishAwait({
            accessUrl: expectedAccessUrl,
            status: 'failed',
            notStarted: true,
            message: formatPublishStartError(err),
          })
        }
      },
    })
  }

  if (loading && !settings) {
    return <Spinner label="Загрузка настроек сайта..." className="py-12" />
  }

  if (loadError && !settings) {
    return (
      <div className="space-y-3">
        <SettingsAlert variant="danger" title="Не удалось загрузить настройки">
          {loadError}
        </SettingsAlert>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => void loadSettings({ syncSelectedMode: true })}
        >
          Повторить
        </Button>
      </div>
    )
  }

  if (!settings) {
    return null
  }

  const showLetsEncryptEmail = selectedMode === 'nginx_le' || selectedMode === 'uvicorn_le'
  const showSslPaths = selectedModeInfo?.requires_ssl_cert === true
  const uvicornWarnings = inlinePublishWarnings(selectedMode, settings, domain)
  const domainLetsEncrypt = sslStatus?.has_letsencrypt ?? null
  const orderedPublishModes = orderPublishModes(settings.publish_modes || [])
  const previewAccessUrl =
    pathEnabled && (!isValidAccessPath(accessPath) || !normalizeAccessPathInput(accessPath))
      ? ''
      : guessPublishAccessUrl(
          selectedMode,
          domain,
          backendPort,
          httpsPublicPort,
          settings,
          isValidAccessPath(accessPath) ? normalizeAccessPathInput(accessPath) : '',
        )
  const showAccessPathField = selectedMode.startsWith('nginx_')
  const domainHostForShared = domain.trim().split(':')[0]
  const sharedDomainForeignVhost = domainHostForShared
    ? Boolean(sslStatus?.shared_domain_foreign_vhost)
    : Boolean(settings.shared_domain_foreign_vhost)
  const sharedDomainStatusOpenVpn = domainHostForShared
    ? Boolean(sslStatus?.shared_domain_status_openvpn)
    : Boolean(settings.shared_domain_status_openvpn)
  const showGenericSubpathIntegrate =
    showAccessPathField &&
    Boolean(accessPath.trim()) &&
    sharedDomainForeignVhost &&
    !sharedDomainStatusOpenVpn
  const showStatusOpenVpnIntegrate =
    showAccessPathField && Boolean(accessPath.trim()) && sharedDomainStatusOpenVpn
  return (
    <div className="pd">
      <PublishAwaitDialog state={publishAwait} onDismiss={() => setPublishAwait(null)} />
      <ConfirmDialogHost dialogProps={dialogProps} />

      <PublicationStatus settings={settings} />
      <Tabs value={activeInnerTab} onValueChange={setActiveInnerTab} className="space-y-4">
        <div className="pd-tabs"><TabsList className="pd-nav">
          <TabsTrigger value="publish">Публикация{dirty && ' •'}</TabsTrigger>
          <TabsTrigger value="ddns">Динамический DNS{ddnsDirty && ' •'}</TabsTrigger>
          <TabsTrigger value="cloudflare">Cloudflare{cfDirty && ' •'}</TabsTrigger>
        </TabsList>{isEnabled('action_logs') && <PublicationHistory/>}</div>
        <TabsContent value="publish" className="mt-0 space-y-4 focus-visible:outline-none">
          <PublishAccessWizard
            dirty={dirty}
            cf={cf}
            reset={() => {
              userPickedModeRef.current = false
              void loadSettings({syncSelectedMode:true})
            }}
            navigate={setActiveInnerTab}
            settings={settings}
            publishModes={orderedPublishModes}
            selectedMode={selectedMode}
            onSelectMode={(modeKey) => {
              userPickedModeRef.current = true
              if (!modeKey.startsWith('nginx_') && selectedMode.startsWith('nginx_')) {
                setAccessPath('')
                setPathEnabled(false)
              }
              suppressSslAutofillRef.current = false
              setSelectedMode(modeKey)
            }}
            selectedModeInfo={selectedModeInfo}
            backendPort={backendPort}
            onBackendPortChange={setBackendPort}
            domain={domain}
            onDomainChange={setDomain}
            email={email}
            onEmailChange={setEmail}
            httpsPublicPort={httpsPublicPort}
            onHttpsPublicPortChange={setHttpsPublicPort}
            httpAcmePort={httpAcmePort}
            onHttpAcmePortChange={setHttpAcmePort}
            sslCert={sslCert}
            onSslCertChange={(value) => {
              suppressSslAutofillRef.current = true
              setSslCert(value)
            }}
            sslKey={sslKey}
            onSslKeyChange={(value) => {
              suppressSslAutofillRef.current = true
              setSslKey(value)
            }}
            pathEnabled={pathEnabled}
            onPathEnabledChange={(enabled) => {
              if (accessPath && isValidAccessPath(accessPath)) previousPath.current = accessPath
              setPathEnabled(enabled)
              setAccessPath(enabled ? previousPath.current : '')
              if (!enabled) setNginxSubpathIntegrate(false)
            }}
            accessPath={accessPath}
            onAccessPathChange={setAccessPath}
            onAccessPathBlur={() =>
              setAccessPath((value) => (isValidAccessPath(value) ? normalizeAccessPathInput(value) : value))
            }
            nginxSubpathIntegrate={nginxSubpathIntegrate}
            onIntegrateChange={setNginxSubpathIntegrate}
            portStatuses={portStatuses}
            domainSslStatus={sslStatus}
            previewAccessUrl={previewAccessUrl}
            uvicornWarnings={uvicornWarnings}
            publishing={backgroundTaskPolling || readonly || publicationPending}
            onPublish={handlePublish}
            showLetsEncryptEmail={showLetsEncryptEmail}
            showSslPaths={showSslPaths}
            showAccessPathField={showAccessPathField}
            showStatusOpenVpnIntegrate={showStatusOpenVpnIntegrate}
            showGenericSubpathIntegrate={showGenericSubpathIntegrate}
            onPickSslSuggestion={(cert, key) => {
              setSslCert(cert)
              setSslKey(key)
              const item = settings.ssl_cert_suggestions?.find((entry) => entry.cert === cert)
              if (item) {
                const suggestedDomain = domainFromSslSuggestion(item)
                if (suggestedDomain) setDomain(suggestedDomain)
              }
            }}
            clientPortalEnabled={clientPortalEnabled}
            configurePortal={configurePortal}
            onConfigurePortalChange={setConfigurePortal}
            portalDomain={portalDomain}
            onPortalDomainChange={setPortalDomain}
            suggestedPortalDomain={settings.suggested_portal_domain || ''}
          />

        </TabsContent>

        <TabsContent
          value="ddns"
          forceMount
          hidden={activeInnerTab !== 'ddns'}
          className="mt-0 focus-visible:outline-none"
        >
          {(activeInnerTab === 'ddns' || ddnsVisited) && (
            <DdnsSettingsCard
              readonly={readonly} onDirty={setDdnsDirty}
              onSuggestDomain={(fqdn) => { setDomain(fqdn); setActiveInnerTab('publish') }}
            />
          )}
        </TabsContent>
        <TabsContent value="cloudflare" forceMount hidden={activeInnerTab !== 'cloudflare'} className="mt-0 focus-visible:outline-none">
          <CloudflareProxyCard readonly={readonly} nginx={settings.active_publish_mode?.startsWith('nginx_') ?? settings.mode_key === 'reverse_proxy'} onEnabled={setCf} onDirty={setCfDirty} />
        </TabsContent>
      </Tabs>
    </div>
  )
}
