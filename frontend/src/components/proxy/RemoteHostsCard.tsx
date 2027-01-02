import {
  ApiError,
  allowFirstRemoteHost,
  getNodeRemoteHosts,
  putNodeRemoteHosts,
} from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { isNodeHaReplica } from '@/lib/nodeHa'
import { protocolLabel } from '@/lib/vpnTypes'
import { AZ_PROXY_SH_DOCS_URL } from '@/components/nodes/ProxyNodePanel'
import { ArrowDown, ArrowUp, Cable, Plus, RefreshCw, Save, Shield, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

const MAX_REMOTE_HOSTS = 8

export function firstNonEmptyRemoteHost(hosts: string[]): string | undefined {
  return hosts.find((host) => host.trim().length > 0)
}

type RemoteHostsCardProps = {
  nodeId: number | null
  disabled?: boolean
  /** Standalone card vs list block embedded in AntiZapret «OpenVPN (панель)». */
  variant?: 'card' | 'embedded'
  /** Override empty-state when no nodeId (Proxy hub has its own VPN picker). */
  missingNodeMessage?: string
  /** Card header description; default mentions the selected VPN node. */
  cardDescription?: string
  /** Fired when draft vs saved dirty state changes. */
  onDirtyChange?: (dirty: boolean) => void
}

function RemoteHostsListBody({
  nodeId,
  disabled,
  remoteHosts,
  savedRemoteHosts,
  applyToWireguard,
  remoteHostsDirty,
  remoteHostsSaving,
  remoteHostsLoading,
  remoteHostsLoadError,
  allowFirstBusy,
  missingNodeMessage,
  onRetry,
  onRemoteHostsChange,
  onApplyToWireguardChange,
  onSave,
  onAllowFirst,
}: {
  nodeId: number | null
  disabled: boolean
  remoteHosts: string[]
  savedRemoteHosts: string[]
  applyToWireguard: boolean
  remoteHostsDirty: boolean
  remoteHostsSaving: boolean
  remoteHostsLoading: boolean
  remoteHostsLoadError: string | null
  allowFirstBusy: boolean
  missingNodeMessage?: string
  onRetry: () => void
  onRemoteHostsChange: (hosts: string[]) => void
  onApplyToWireguardChange: (value: boolean) => void
  onSave: () => void
  onAllowFirst: () => void
}) {
  const listDisabled =
    disabled || remoteHostsSaving || remoteHostsLoading || nodeId == null || remoteHostsLoadError != null
  const canAdd = remoteHosts.length < MAX_REMOTE_HOSTS
  const canAllowFirst =
    !listDisabled && !allowFirstBusy && savedRemoteHosts.length > 0 && !remoteHostsDirty

  const moveHost = (index: number, delta: number) => {
    const next = index + delta
    if (next < 0 || next >= remoteHosts.length) return
    const updated = [...remoteHosts]
    const [item] = updated.splice(index, 1)
    updated.splice(next, 0, item)
    onRemoteHostsChange(updated)
  }

  if (nodeId == null) {
    return (
      <SettingsAlert variant="warning" title="Нет VPN-узла">
        {missingNodeMessage ??
          'Выберите VPN-узел, чтобы редактировать список адресов подключения.'}
      </SettingsAlert>
    )
  }

  if (remoteHostsLoadError != null) {
    return (
      <div className="space-y-3">
        <SettingsAlert variant="danger" title="Не удалось загрузить адреса">
          {remoteHostsLoadError}
        </SettingsAlert>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          disabled={disabled || remoteHostsSaving}
          onClick={onRetry}
        >
          <RefreshCw className="mr-1.5 h-4 w-4" />
          Повторить загрузку адресов
        </Button>
      </div>
    )
  }

  return (
    <>
      <div className="space-y-1">
        <h3 className="text-sm font-medium">Список remote OpenVPN</h3>
        <p className="text-xs text-muted-foreground">
          Упорядоченный список адресов в клиентских .ovpn (до {MAX_REMOTE_HOSTS}). Сохраняется
          отдельно от остальных параметров setup.
        </p>
      </div>

      {remoteHostsLoading && (
        <p className="text-xs text-muted-foreground" role="status">
          Загрузка адресов подключения…
        </p>
      )}

      <details className="text-xs text-muted-foreground">
        <summary className="cursor-pointer py-1 font-medium text-foreground">Как устроен список</summary>
        <ul className="list-disc mt-2 space-y-1.5 pl-5 text-xs leading-relaxed text-muted-foreground">
          <li>Порядок сверху вниз — порядок попыток OpenVPN.</li>
          <li>
            <span className="font-medium text-foreground">Первый адрес — слот входа.</span> Если есть
            российский прокси (proxy.sh) — ставьте его первым: OpenVPN идёт сюда первым, при
            сохранении адрес пишется в OPENVPN_HOST, кнопка allow-ips берёт только его. Остальные
            строки — запасные remote только для OpenVPN.
          </li>
          <li>Адресов сколько нужно (до {MAX_REMOTE_HOSTS}); схема у каждого админа своя.</li>
          <li>
            Российский прокси ставится отдельно скриптом AntiZapret (
            <a
              href={AZ_PROXY_SH_DOCS_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-primary underline-offset-4 hover:underline"
            >
              инструкция
            </a>
            ); панель его не устанавливает и не запускает.
          </li>
          <li>Один proxy.sh направляет на один зарубежный сервер.</li>
          <li>Список хранится в панели и не пропадает при обновлении AntiZapret.</li>
          <li>
            IP прокси должен быть в allow-ips.txt на VPN-сервере (кнопка ниже — только первый адрес;
            панель не ставит proxy.sh).
          </li>
          <li>
            {protocolLabel('wireguard')} по умолчанию берут хост из WIREGUARD_HOST (как client.sh). Первый
            адрес (слот прокси) попадает в их Endpoint только если включить галочку ниже — и только
            если на прокси форвардятся UDP 52443/52080 (как в proxy.sh).
          </li>
          <li>
            Трафик считается на зарубежном VPN, куда подключились; прокси в статистике панели
            отдельно не учитывается.
          </li>
        </ul>
      </details>

      <div className="space-y-2">
        {!remoteHostsLoading && remoteHosts.length === 0 && (
          <p className="text-xs text-muted-foreground">
            Список пуст — в .ovpn останутся remote из файла AntiZapret без патча.
          </p>
        )}
        {remoteHosts.map((host, index) => (
          <div key={`remote-host-${index}`} className="flex flex-wrap items-center gap-2 sm:flex-nowrap">
            <span className="flex w-14 shrink-0 flex-col items-center justify-center gap-0.5 text-center font-mono text-[10px] text-muted-foreground">
              {index + 1}
              {index === 0 && (
                <span className="font-sans font-medium leading-none text-foreground">вход</span>
              )}
            </span>
            <Input
              className="min-w-0 flex-1"
              value={host}
              disabled={listDisabled}
              placeholder={index === 0 ? 'IP или домен прокси (вход)' : 'Запасной remote OpenVPN'}
              aria-label={
                index === 0
                  ? 'Первый адрес — слот входа / прокси'
                  : `Запасной адрес OpenVPN ${index + 1}`
              }
              onChange={(e) => {
                const updated = [...remoteHosts]
                updated[index] = e.target.value
                onRemoteHostsChange(updated)
              }}
            />
            <div className="flex shrink-0 gap-1 max-sm:w-full max-sm:justify-end">
              <Button
                type="button"
                variant="outline"
                size="icon"
                className="h-9 w-9"
                disabled={listDisabled || index === 0}
                aria-label="Переместить вверх"
                onClick={() => moveHost(index, -1)}
              >
                <ArrowUp className="h-4 w-4" />
              </Button>
              <Button
                type="button"
                variant="outline"
                size="icon"
                className="h-9 w-9"
                disabled={listDisabled || index >= remoteHosts.length - 1}
                aria-label="Переместить вниз"
                onClick={() => moveHost(index, 1)}
              >
                <ArrowDown className="h-4 w-4" />
              </Button>
              <Button
                type="button"
                variant="outline"
                size="icon"
                className="h-9 w-9"
                disabled={listDisabled}
                aria-label="Удалить адрес"
                onClick={() => onRemoteHostsChange(remoteHosts.filter((_, i) => i !== index))}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>
          </div>
        ))}
      </div>

      <label className="flex items-start gap-2 rounded-lg border bg-muted/30 px-3 py-2.5 text-sm">
        <Checkbox
          className="mt-0.5"
          checked={applyToWireguard}
          disabled={listDisabled}
          onCheckedChange={onApplyToWireguardChange}
          aria-label={`Подставлять первый адрес в Endpoint ${protocolLabel('wireguard')} и ${protocolLabel('amneziawg2')}`}
        />
        <span>
          <span className="font-medium">
            Также для {protocolLabel('wireguard')} / {protocolLabel('amneziawg2')}
          </span>
          <span className="mt-0.5 block text-xs text-muted-foreground">
            Первый адрес (прокси) пишется в WIREGUARD_HOST и при скачивании в Endpoint
            стокового {protocolLabel('wireguard')} и {protocolLabel('amneziawg2')} (порт в конфиге не меняется). Для стока нужен
            proxy.sh с 52443/52080; для AWG 2.0 — ещё DNAT своих UDP-портов на RU (см. docs).
          </span>
        </span>
      </label>

      <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
        <Button
          type="button"
          variant="secondary"
          size="sm"
          disabled={listDisabled || !canAdd}
          onClick={() => onRemoteHostsChange([...remoteHosts, ''])}
        >
          <Plus className="mr-1.5 h-4 w-4" />
          Добавить адрес
        </Button>
        <Button
          type="button"
          size="sm"
          disabled={listDisabled || !remoteHostsDirty}
          onClick={onSave}
        >
          <Save className="mr-1.5 h-4 w-4" />
          {remoteHostsSaving ? 'Сохранение...' : 'Сохранить адреса'}
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-auto min-h-9 whitespace-normal py-2"
          disabled={!canAllowFirst}
          onClick={onAllowFirst}
          title={
            savedRemoteHosts.length === 0
              ? 'Сначала сохраните хотя бы один адрес'
              : remoteHostsDirty
                ? 'Сначала сохраните изменения списка'
                : 'Добавить первый адрес списка в allow-ips.txt на VPN-узле'
          }
        >
          <Shield className="mr-1.5 h-4 w-4" />
          {allowFirstBusy ? 'Добавление в allow-ips...' : 'Добавить первый адрес в allow-ips'}
        </Button>
      </div>
    </>
  )
}

export default function RemoteHostsCard({
  nodeId,
  disabled = false,
  variant = 'card',
  missingNodeMessage,
  cardDescription,
  onDirtyChange,
}: RemoteHostsCardProps) {
  const { syncGroups } = useNode()
  const { success, error: notifyError, warning: notifyWarning } = useNotifications()
  const { trackBackgroundTask } = useProgress()
  const haReplicaReadonly = nodeId != null && isNodeHaReplica(nodeId, syncGroups)
  const controlsDisabled = disabled || haReplicaReadonly

  const [remoteHosts, setRemoteHosts] = useState<string[]>([])
  const [savedRemoteHosts, setSavedRemoteHosts] = useState<string[]>([])
  const [applyToWireguard, setApplyToWireguard] = useState(false)
  const [savedApplyToWireguard, setSavedApplyToWireguard] = useState(false)
  const [remoteHostsSaving, setRemoteHostsSaving] = useState(false)
  const [remoteHostsLoading, setRemoteHostsLoading] = useState(nodeId != null)
  const [allowFirstBusy, setAllowFirstBusy] = useState(false)
  const [remoteHostsLoadError, setRemoteHostsLoadError] = useState<string | null>(null)
  const loadedNodeIdRef = useRef<number | null>(null)
  const nodeIdRef = useRef(nodeId)
  const draftTouchedRef = useRef(false)
  const onDirtyChangeRef = useRef(onDirtyChange)

  useEffect(() => {
    nodeIdRef.current = nodeId
  }, [nodeId])

  useEffect(() => {
    onDirtyChangeRef.current = onDirtyChange
  }, [onDirtyChange])

  const remoteHostsDirty = useMemo(
    () =>
      remoteHostsLoadError == null &&
      (JSON.stringify(remoteHosts) !== JSON.stringify(savedRemoteHosts) ||
        applyToWireguard !== savedApplyToWireguard),
    [
      remoteHosts,
      savedRemoteHosts,
      applyToWireguard,
      savedApplyToWireguard,
      remoteHostsLoadError,
    ],
  )

  useEffect(() => {
    onDirtyChangeRef.current?.(remoteHostsDirty)
  }, [remoteHostsDirty])

  const loadRemoteHosts = useCallback(
    async (idToLoad: number) => {
      if (loadedNodeIdRef.current !== idToLoad) {
        setRemoteHosts([])
        setSavedRemoteHosts([])
        setApplyToWireguard(false)
        setSavedApplyToWireguard(false)
        loadedNodeIdRef.current = null
      }
      draftTouchedRef.current = false
      setRemoteHostsLoading(true)
      try {
        const hostsResp = await getNodeRemoteHosts(idToLoad)
        // Ignore stale response if the selected VPN changed while the request was in flight.
        if (nodeIdRef.current !== idToLoad) return false
        const applyWg = Boolean(hostsResp.apply_to_wireguard)
        setSavedRemoteHosts(hostsResp.hosts)
        setSavedApplyToWireguard(applyWg)
        if (!draftTouchedRef.current) {
          setRemoteHosts(hostsResp.hosts)
          setApplyToWireguard(applyWg)
        }
        loadedNodeIdRef.current = idToLoad
        setRemoteHostsLoadError(null)
        return true
      } catch (err) {
        if (nodeIdRef.current !== idToLoad) return false
        const message =
          err instanceof ApiError ? err.message : 'Не удалось загрузить адреса подключения'
        setRemoteHostsLoadError(message)
        notifyError(message)
        if (loadedNodeIdRef.current !== idToLoad) {
          setRemoteHosts([])
          setSavedRemoteHosts([])
          setApplyToWireguard(false)
          setSavedApplyToWireguard(false)
        }
        return false
      } finally {
        if (nodeIdRef.current === idToLoad) setRemoteHostsLoading(false)
      }
    },
    [notifyError],
  )

  useEffect(() => {
    if (nodeId == null) {
      setRemoteHosts([])
      setSavedRemoteHosts([])
      setApplyToWireguard(false)
      setSavedApplyToWireguard(false)
      setRemoteHostsLoading(false)
      loadedNodeIdRef.current = null
      setRemoteHostsLoadError(null)
      return
    }
    void loadRemoteHosts(nodeId)
  }, [nodeId, loadRemoteHosts])

  const saveRemoteHosts = useCallback(async () => {
    if (nodeId == null) {
      notifyError('Нет VPN-узла для сохранения адресов')
      return
    }
    if (remoteHostsLoading || loadedNodeIdRef.current !== nodeId) {
      notifyError('Дождитесь загрузки списка адресов')
      return
    }
    if (remoteHostsLoadError != null) {
      notifyError('Сначала загрузите список адресов')
      return
    }
    setRemoteHostsSaving(true)
    try {
      const result = await putNodeRemoteHosts(nodeId, remoteHosts, applyToWireguard)
      const applyWg = Boolean(result.apply_to_wireguard)
      setRemoteHosts(result.hosts)
      setSavedRemoteHosts(result.hosts)
      setApplyToWireguard(applyWg)
      setSavedApplyToWireguard(applyWg)
      draftTouchedRef.current = false
      loadedNodeIdRef.current = nodeId
      setRemoteHostsLoadError(null)
      success('Адреса подключения сохранены')
      for (const w of result.warnings ?? []) {
        notifyWarning(w)
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения адресов')
    } finally {
      setRemoteHostsSaving(false)
    }
  }, [
    nodeId,
    remoteHosts,
    applyToWireguard,
    remoteHostsLoading,
    remoteHostsLoadError,
    notifyError,
    notifyWarning,
    success,
  ])

  const allowFirst = useCallback(async () => {
    if (nodeId == null) {
      notifyError('Нет VPN-узла')
      return
    }
    if (savedRemoteHosts.length === 0) {
      notifyError('Сначала задайте и сохраните адреса подключения')
      return
    }
    if (remoteHostsDirty) {
      notifyError('Сначала сохраните изменения списка адресов')
      return
    }
    setAllowFirstBusy(true)
    try {
      const result = await allowFirstRemoteHost(nodeId)
      if (result.added) {
        success(`Адрес ${result.host} добавлен в allow-ips.txt`)
        if (result.apply_task_id) {
          trackBackgroundTask(result.apply_task_id, {
            onComplete: () => success('doall для allow-ips завершён'),
            onError: (task, message) => notifyError(task?.error || task?.message || message),
          })
        }
      } else {
        notifyWarning(
          result.detail ? `${result.host}: ${result.detail}` : `${result.host} уже есть в allow-ips`,
        )
      }
      for (const w of result.warnings ?? []) {
        notifyWarning(w)
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось добавить адрес в allow-ips')
    } finally {
      setAllowFirstBusy(false)
    }
  }, [
    nodeId,
    savedRemoteHosts.length,
    remoteHostsDirty,
    notifyError,
    notifyWarning,
    success,
    trackBackgroundTask,
  ])

  const listProps = {
    nodeId,
    disabled: controlsDisabled,
    remoteHosts,
    savedRemoteHosts,
    applyToWireguard,
    remoteHostsDirty,
    remoteHostsSaving,
    remoteHostsLoading,
    remoteHostsLoadError,
    allowFirstBusy,
    missingNodeMessage,
    onRetry: () => {
      if (nodeId != null) void loadRemoteHosts(nodeId)
    },
    onRemoteHostsChange: (hosts: string[]) => {
      draftTouchedRef.current = true
      setRemoteHosts(hosts)
    },
    onApplyToWireguardChange: (value: boolean) => {
      draftTouchedRef.current = true
      setApplyToWireguard(value)
    },
    onSave: () => void saveRemoteHosts(),
    onAllowFirst: () => void allowFirst(),
  }

  if (variant === 'embedded') {
    return (
      <div className="space-y-4">
        <RemoteHostsListBody {...listProps} />
      </div>
    )
  }

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-start justify-between gap-3">
          <div className="flex gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <Cable className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <CardTitle className="text-base">Адреса подключения</CardTitle>
              <CardDescription className="mt-1">
                {cardDescription ??
                  'Список remote OpenVPN для выбранного VPN-узла. Первый адрес — слот входа (прокси, если он есть). Нельзя совпадать с доменом панели.'}
              </CardDescription>
            </div>
          </div>
          {remoteHostsDirty && (
            <Badge
              variant="outline"
              className="shrink-0 border-amber-500/40 px-1.5 py-0 text-[10px] text-amber-700 dark:text-amber-300"
            >
              адреса не сохранены
            </Badge>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <RemoteHostsListBody {...listProps} />
      </CardContent>
    </Card>
  )
}
