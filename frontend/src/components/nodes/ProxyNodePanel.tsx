import { useCallback, useEffect, useRef, useState } from 'react'
import { ExternalLink, Loader2, RefreshCw, Save } from 'lucide-react'
import { ApiError, getProxyNodeStatus, putProxyDestination, putProxyNodeStatus, updateNode } from '@/api/client'
import ProxyLinkSelect from '@/components/proxy/ProxyLinkSelect'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import {
  PROXY_LINK_NONE,
  linkedVpnNodeIdFromSelectorValue,
  proxyLinkSelectorOptions,
  resolveProxyLinkSelectorValue,
} from '@/lib/proxyLinkTarget'
import type { Node, NodeSyncGroup, ProxyStatusResponse } from '@/types'
import { AZ_PROXY_SH_DOCS_URL } from '@/lib/docsUrls'

/** AntiZapret upstream docs — admin installs proxy.sh manually; panel never does. */
export { AZ_PROXY_SH_DOCS_URL } from '@/lib/docsUrls'

type ProxyNodePanelProps = {
  node: Node
  nodes?: Node[]
  syncGroups?: NodeSyncGroup[]
  onUpdated?: () => void | Promise<void>
}

export default function ProxyNodePanel({ node, nodes = [], syncGroups = [], onUpdated }: ProxyNodePanelProps) {
  const { success, error: notifyError } = useNotifications()
  const { confirm, dialogProps } = useConfirmDialog()
  const [status, setStatus] = useState<ProxyStatusResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [savingLink, setSavingLink] = useState(false)
  const [destination, setDestination] = useState(node.destination_ip ?? '')
  const destinationTouchedRef = useRef(false)
  const [linkValue, setLinkValue] = useState(() =>
    resolveProxyLinkSelectorValue(node.linked_vpn_node_id, nodes, syncGroups),
  )

  const applyStatus = useCallback((payload: ProxyStatusResponse, { forceDestination = false } = {}) => {
    setStatus(payload)
    if (payload.destination_ip != null && (forceDestination || !destinationTouchedRef.current)) {
      setDestination(payload.destination_ip)
      destinationTouchedRef.current = false
    }
  }, [])

  const loadStatus = useCallback(async () => {
    setLoading(true)
    try {
      applyStatus(await getProxyNodeStatus(node.id))
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось получить статус прокси')
      setStatus(null)
    } finally {
      setLoading(false)
    }
  }, [applyStatus, node.id, notifyError])

  useEffect(() => {
    void loadStatus()
  }, [loadStatus])

  useEffect(() => {
    setLinkValue(resolveProxyLinkSelectorValue(node.linked_vpn_node_id, nodes, syncGroups))
  }, [node.linked_vpn_node_id, node.id, nodes, syncGroups])

  const handleRefresh = async () => {
    setLoading(true)
    try {
      applyStatus(await putProxyNodeStatus(node.id))
      await onUpdated?.()
      success('Статус прокси обновлён')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось обновить статус')
    } finally {
      setLoading(false)
    }
  }

  const askSaveDestination = () => {
    const trimmed = destination.trim()
    if (!trimmed) {
      notifyError('Укажите DESTINATION IP')
      return
    }
    if (!/^(?:\d{1,3}\.){3}\d{1,3}$/.test(trimmed) || trimmed.split('.').some((v) => Number(v) > 255)) {
      notifyError('Введите корректный IPv4-адрес')
      return
    }
    const current = status?.destination_ip ?? node.destination_ip
    confirm({
      title: 'Сменить адрес назначения прокси?',
      description: (
        <>
          Узел <strong>{node.name}</strong>: было <code>{current || 'не задан'}</code>, станет <code>{trimmed}</code>
        </>
      ),
      alert: {
        variant: 'warning',
        children: (
          <span>
            Маршрут изменится для всех клиентов прокси «{node.name}». Число подключений через него неизвестно.{' '}
            {nodes.find((n) => n.host === trimmed && n.node_kind !== 'proxy')?.status === 'online'
              ? 'Узел в сети · ' + labelFor(trimmed)
              : 'Доступность нового назначения не подтверждена. Клиенты могут потерять связь.'}
          </span>
        ),
      },
      confirmLabel: 'Сменить адрес',
      onConfirm: () => saveDestination(trimmed),
    })
  }

  const saveDestination = async (trimmed: string) => {
    setSaving(true)
    try {
      applyStatus(await putProxyDestination(node.id, trimmed), { forceDestination: true })
      await onUpdated?.()
      success('Адрес назначения обновлён')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить DESTINATION')
    } finally {
      setSaving(false)
    }
  }

  const handleLinkChange = async (value: string) => {
    const previous = linkValue
    setLinkValue(value)
    const linkedVpnNodeId = linkedVpnNodeIdFromSelectorValue(value, proxyLinkSelectorOptions(nodes, syncGroups))
    const current = node.linked_vpn_node_id ?? null
    if (linkedVpnNodeId === current) return

    setSavingLink(true)
    try {
      await updateNode(node.id, { linked_vpn_node_id: linkedVpnNodeId })
      await onUpdated?.()
      success(linkedVpnNodeId == null ? 'Привязка прокси снята' : 'Привязка прокси сохранена')
    } catch (err) {
      setLinkValue(previous)
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить привязку')
    } finally {
      setSavingLink(false)
    }
  }

  const currentIp = status?.destination_ip ?? node.destination_ip
  const labelFor = (ip: string) => nodes.find((n) => n.host === ip && n.node_kind !== 'proxy')?.name || 'Внешний адрес'
  const changed = !!destination.trim() && destination.trim() !== currentIp
  const showLinkSelect = nodes.length > 0

  return (
    <div className="nx-proxy">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <p className="text-sm font-medium">Маршрут прокси</p>
          {status && (
            <Badge variant={status.installed ? 'default' : 'secondary'} className="text-[10px]">
              {status.installed ? 'Установлен' : 'Не установлен'}
            </Badge>
          )}
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={loading || saving || savingLink}
          onClick={() => void handleRefresh()}
        >
          {loading ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
          Статус
        </Button>
      </div>

      <div className="nx-routes">
        <div>
          <small>Сейчас</small>
          <b>
            {node.name} → {currentIp ? labelFor(currentIp) : 'Не настроено'}
          </b>
          <code>{currentIp}</code>
        </div>
        {changed && (
          <div>
            <small>После сохранения</small>
            <b>
              {node.name} → {labelFor(destination.trim())}
            </b>
            <code>{destination.trim()}</code>
          </div>
        )}
      </div>
      {showLinkSelect && (
        <ProxyLinkSelect
          id={`proxy-link-${node.id}`}
          value={linkValue || PROXY_LINK_NONE}
          onChange={(value) => void handleLinkChange(value)}
          nodes={nodes}
          syncGroups={syncGroups}
          disabled={savingLink || loading || saving}
          orphanNodeId={node.linked_vpn_node_id ?? null}
        />
      )}

      {loading && !status ? (
        <p className="flex items-center gap-2 text-xs text-muted-foreground">
          <Loader2 size={14} className="animate-spin" />
          Загрузка статуса…
        </p>
      ) : (
        <>
          {status && !status.installed && (
            <SettingsAlert variant="warning" title="proxy.sh не установлен на этом сервере">
              Установите прокси сами по инструкции AntiZapret, затем обновите статус. Панель не ставит и не запускает
              proxy.sh.{' '}
              <a
                href={AZ_PROXY_SH_DOCS_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 font-medium underline underline-offset-2"
              >
                Настроить прокси-сервер
                <ExternalLink size={12} />
              </a>
            </SettingsAlert>
          )}

          {status?.detail && <p className="text-xs text-muted-foreground">{status.detail}</p>}

          {status?.persisted === false && (
            <SettingsAlert variant="warning" title="DESTINATION не сохранён после перезагрузки">
              {status.warn ??
                'Правила применены, но netfilter-persistent save не подтвердил сохранение: после перезагрузки прокси-сервера DESTINATION может вернуться к прежнему. Сохраните правила вручную.'}
            </SettingsAlert>
          )}

          <div className="grid gap-2">
            <Label htmlFor={`proxy-dest-${node.id}`}>IP назначения</Label>
            <div className="flex flex-wrap gap-2">
              <Input
                id={`proxy-dest-${node.id}`}
                value={destination}
                onChange={(e) => {
                  destinationTouchedRef.current = true
                  setDestination(e.target.value)
                }}
                placeholder="x.x.x.x"
                className="font-mono text-xs"
                disabled={saving}
              />
              <Button
                type="button"
                size="sm"
                disabled={!changed || saving || loading || savingLink}
                onClick={askSaveDestination}
              >
                {saving ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />}
                Сохранить
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">
              Все подключения через этот прокси пойдут на новый адрес. Привязка для мониторинга сохранится.
            </p>
          </div>
        </>
      )}
    </div>
  )
}
