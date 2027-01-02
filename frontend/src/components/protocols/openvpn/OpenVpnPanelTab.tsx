import { Link } from 'react-router-dom'
import { useNode } from '@/context/NodeContext'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { DOCS } from '@/lib/docsUrls'
import {
  Globe,
  BookOpen,
  Network,
  FileText as OvFile,
  ShieldCheck as OvShield,
  SlidersHorizontal as OvSliders,
  Server,
  Layers,
} from 'lucide-react'
import { useFeatureModules } from '@/context/FeatureModulesContext'

import { ApiError, getNodeOpenVpnMultihome, putNodeOpenVpnMultihome } from '@/api/client'
import RemoteHostsCard from '@/components/proxy/RemoteHostsCard'
import OpenVpnTuningCard from '@/components/protocols/openvpn/OpenVpnTuningCard'
import OpenVpnBufferGuardCard from '@/components/protocols/openvpn/OpenVpnBufferGuardCard'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { cn } from '@/lib/utils'
import { RefreshCw } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'

function OpenVpnMultihomeToggle({ nodeId, disabled }: { nodeId: number | null; disabled: boolean }) {
  const { success, error: notifyError, warning: notifyWarning } = useNotifications()
  const [enabled, setEnabled] = useState<boolean | null>(null)
  const [onDisk, setOnDisk] = useState<boolean | null>(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [restoring, setRestoring] = useState(false)
  const { confirm, dialogProps } = useConfirmDialog()

  const applyState = useCallback(
    (data: { enabled: boolean; on_disk?: boolean | null; warnings?: string[] }) => {
      setEnabled(Boolean(data.enabled))
      setOnDisk(typeof data.on_disk === 'boolean' ? data.on_disk : null)
      if (data.warnings?.length) {
        notifyWarning(data.warnings.join('; '))
      }
    },
    [notifyWarning],
  )

  const restoreToDisk = async () => {
    if (nodeId == null) return
    setRestoring(true)
    try {
      const data = await putNodeOpenVpnMultihome(nodeId, true)
      applyState(data)
      if (!data.warnings?.length) {
        success('OpenVPN multihome восстановлен активно после setup.sh')
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось восстановить multihome')
    } finally {
      setRestoring(false)
    }
  }

  const load = useCallback(async () => {
    setEnabled(null)
    setOnDisk(null)
    if (nodeId == null) {
      setLoadError(null)
      return
    }
    setLoading(true)
    setLoadError(null)
    try {
      const data = await getNodeOpenVpnMultihome(nodeId)
      applyState(data)
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Не удалось загрузить multihome'
      setLoadError(message)
    } finally {
      setLoading(false)
    }
  }, [applyState, nodeId])

  useEffect(() => {
    void load()
  }, [load])

  const onToggle = async (checked: boolean) => {
    if (nodeId == null || saving || disabled || restoring) return
    setSaving(true)
    try {
      const data = await putNodeOpenVpnMultihome(nodeId, checked)
      applyState(data)
      if (data.warnings?.length) {
        // warnings already shown in applyState
      } else {
        success(checked ? 'OpenVPN multihome включён' : 'OpenVPN multihome выключен')
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить multihome')
    } finally {
      setSaving(false)
    }
  }

  const restartNotice =
    'Панель поправит конфиги сервера и перезапустит включённые службы OpenVPN: все подключённые клиенты переподключатся.'

  const askRestore = () =>
    confirm({
      title: 'Восстановить multihome?',
      description: restartNotice,
      confirmLabel: 'Восстановить',
      destructive: true,
      onConfirm: restoreToDisk,
    })

  const askToggle = (checked: boolean) =>
    confirm({
      title: checked ? 'Включить multihome?' : 'Выключить multihome?',
      description: restartNotice,
      confirmLabel: checked ? 'Включить' : 'Выключить',
      destructive: true,
      onConfirm: () => onToggle(checked),
    })

  if (nodeId == null) {
    return <p className="text-xs text-muted-foreground">Выберите VPN-узел, чтобы настроить multihome.</p>
  }

  const busy = disabled || loading || saving || restoring

  return (
    <div className="space-y-3">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Label htmlFor="openvpn-multihome" className="font-medium leading-snug">
              Ответ с адреса подключения
            </Label>
            {onDisk === true && (
              <Badge variant="outline" className="px-1.5 py-0 text-[10px]">
                активно
              </Badge>
            )}
            {onDisk === false && enabled && (
              <Badge
                variant="outline"
                className="border-amber-500/40 px-1.5 py-0 text-[10px] text-amber-700 dark:text-amber-300"
              >
                нужна настройка
              </Badge>
            )}
          </div>
          <p className="text-xs leading-relaxed text-muted-foreground">
            Если у узла несколько публичных IP, ответ придёт с того же адреса, к которому подключился клиент.
          </p>
        </div>
        {enabled === null ? (
          <span role="status" className="text-xs text-muted-foreground">
            {loadError ? 'Состояние неизвестно' : 'Проверяем…'}
          </span>
        ) : (
          <Switch
            id="openvpn-multihome"
            checked={enabled}
            disabled={busy}
            className="mt-0.5"
            aria-label={`OpenVPN multihome: ${enabled ? 'включено' : 'выключено'}`}
            onCheckedChange={askToggle}
          />
        )}
      </div>
      {enabled && onDisk === false && !loadError && (
        <div className="flex flex-wrap items-center gap-2">
          <p className="text-xs text-amber-700 dark:text-amber-300">
            После переустановки настройка есть в панели, но отсутствует на узле.
          </p>
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={askRestore}>
            <RefreshCw className={cn('mr-1.5 h-3.5 w-3.5', restoring && 'animate-spin')} />
            Восстановить
          </Button>
        </div>
      )}
      {loadError && (
        <div className="flex flex-wrap items-center gap-2">
          <SettingsAlert variant="danger">{loadError}</SettingsAlert>
          <Button type="button" variant="outline" size="sm" disabled={loading} onClick={() => void load()}>
            <RefreshCw className={cn('mr-1.5 h-3.5 w-3.5', loading && 'animate-spin')} />
            Повторить
          </Button>
        </div>
      )}
      <ConfirmDialogHost dialogProps={dialogProps} />
    </div>
  )
}

type OpenVpnPanelTabProps = {
  activeNodeId: number | null
  nodeName?: string | null
  disabled?: boolean
}
export default function OpenVpnPanelTab({ activeNodeId, nodeName, disabled = false }: OpenVpnPanelTabProps) {
  const { activeNodeHa: ha, activeNode, syncGroups } = useNode()
  const { isEnabled } = useFeatureModules()
  const [tab, setTab] = useState(0)
  const [remote, setRemote] = useState(false)
  const [changes, setChanges] = useState<[boolean, boolean]>([false, false])
  const group = syncGroups.find((g) => g.primary_node_id === activeNodeId)
  const [memberId, setMember] = useState(activeNodeId)
  const member = group?.members?.find((m) => m.node_id === memberId)
  const [guard, setGuard] = useState(false)
  const dirty = [remote, ...changes, guard]
  useUnsavedGuard(dirty.some(Boolean))
  const sections = [
    ['Подключение', Network],
    ['Профили и логи', OvFile],
    ['Сервер', OvSliders],
    ['Buffer Guard', OvShield],
  ] as const
  if (!activeNodeId || activeNode?.node_kind === 'proxy')
    return <p>Выберите VPN-узел для управления OpenVPN.</p>
  return (
    <div className="ov-page">
      <div className="ov-head">
        <div>
          <h1>OpenVPN</h1>
          <p className="ov-intro">Настройки подключения, профилей и служб AntiZapret-VPN.</p>
          <div className="ov-summary">
            {ha && <span>HA-группа «{ha.group_name}»</span>}
            <span className="ov-node">
              <Server size={14} />
              {ha ? (ha.role === 'primary' ? 'Основной · ' : 'Реплика · ') : ''}
              {nodeName}
            </span>
          </div>
        </div>
        <div className="ov-tools">
          <Link to="/dns">
            <Globe size={15} />
            DNS
          </Link>
          <a href={DOCS.antizapretConfig} target="_blank" rel="noreferrer">
            <BookOpen size={15} />
            Инструкция
          </a>
        </div>
      </div>
      <div className="ov-bar">
        <div className="ov-nav">
          {sections.map(([name, Icon], i) => (
            <button type="button" aria-pressed={tab === i} key={name} onClick={() => setTab(i)}>
              <Icon size={15} />
              {name}
              {dirty[i] && <span> •</span>}
            </button>
          ))}
        </div>
      </div>
      <div hidden={tab !== 0}>
        <div className="ov-grid ov-connect">
          <section className="ov-card">
            <header>
              <Network />
              <div>
                <h2>Адреса подключения</h2>
                <p>Клиент пробует адреса сверху вниз. До 8 адресов в профиле .ovpn.</p>
              </div>
            </header>
            <div className="ov-remote">
              <RemoteHostsCard
                nodeId={activeNodeId}
                disabled={disabled}
                variant="embedded"
                onDirtyChange={setRemote}
              />
            </div>
          </section>
          <div className="ov-stack">
            <section className="ov-card">
              <header>
                <Layers />
                <h2>Multihome</h2>
              </header>
              <div className="ov-pad">
                <OpenVpnMultihomeToggle nodeId={activeNodeId} disabled={disabled} />
              </div>
            </section>
            <section className="ov-card">
              <header>
                <OvFile />
                <h2>Что изменится у клиентов</h2>
              </header>
              <div className="ov-help">
                <p>Первый адрес станет точкой входа. Остальные останутся запасными для OpenVPN.</p>
                <p>Чтобы получить новый список, клиенту нужно скачать и импортировать профиль заново.</p>
                {isEnabled('antizapret_config') && (
                  <Link to="/protocols/antizapret">Адреса в AntiZapret →</Link>
                )}
              </div>
            </section>
          </div>
        </div>
      </div>
      <div hidden={tab !== 1 && tab !== 2}>
        <OpenVpnTuningCard
          activeNodeId={activeNodeId}
          nodeName={nodeName}
          disabled={disabled}
          tab={tab}
          onChange={setChanges}
        />
      </div>
      <div hidden={tab !== 3}>
        <OpenVpnBufferGuardCard
          key={member?.node_id ?? activeNodeId}
          activeNodeId={member?.node_id ?? activeNodeId}
          nodeName={member ? member.node_name || 'Узел ' + member.node_id : nodeName}
          onChange={setGuard}
          members={group?.members}
          selectNode={setMember}
        />
      </div>
    </div>
  )
}
