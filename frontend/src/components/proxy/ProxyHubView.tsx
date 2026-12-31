import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { routeTarget } from '@/components/nodes/infrastructure'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { Activity, Cable, ExternalLink, Network, Puzzle, RefreshCw, Settings2 } from 'lucide-react'
import { ApiError } from '@/api/client'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import { NodeStatusBadge } from '@/components/NodeSelector'
import ProxyNodePanel, { AZ_PROXY_SH_DOCS_URL } from '@/components/nodes/ProxyNodePanel'
import { DOCS } from '@/lib/docsUrls'
import { isProxyNode } from '@/components/nodes/nodeKind'
import { pickDefaultRemotesNodeId, proxyLinkedToVpnNode } from '@/lib/proxyLinkTarget'
import ProxyLinkBadge from '@/components/proxy/ProxyLinkBadge'
import RemoteHostsCard from '@/components/proxy/RemoteHostsCard'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { findNodeHaMembership } from '@/lib/nodeHa'
import type { Node, NodeSyncGroup } from '@/types'

const QUICK_LINKS = [
  {
    to: '/protocols/openvpn',
    label: 'Протоколы → OpenVPN',
    description: 'Адреса подключения, порты и профили',
    icon: Settings2,
  },
  {
    to: '/monitoring',
    label: 'Наблюдение → Подключения',
    description: 'Домашний IP и пометка «через прокси»',
    icon: Activity,
  },
  {
    to: '/settings/modules',
    label: 'Настройки → Разделы панели',
    description: 'Включить или выключить Прокси-узлы',
    icon: Puzzle,
  },
] as const

function vpnSelectLabel(node: Node, syncGroups: NodeSyncGroup[]): string {
  const membership = findNodeHaMembership(node.id, syncGroups)
  if (membership) {
    const group = syncGroups.find((g) => g.id === membership.groupId)
    const role = group?.primary_node_id === node.id ? 'основной' : 'резервный'
    return `${node.name} · HA «${membership.groupName}» (${role})`
  }
  return node.name
}

export default function ProxyHubView({
  embedded = false,
  proxyId,
  onDirtyChange,
}: { embedded?: boolean; proxyId?: number; onDirtyChange?: (dirty: boolean) => void } = {}) {
  const { confirm, dialogProps } = useConfirmDialog()
  const [dirty, setDirty] = useState(false)
  useEffect(() => {
    onDirtyChange?.(dirty)
    return () => onDirtyChange?.(false)
  }, [dirty, onDirtyChange])
  const { activeNode, nodes, syncGroups, refreshNodes, refreshSyncGroups } = useNode()
  const { error: notifyError } = useNotifications()
  const [bootstrapped, setBootstrapped] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [remotesNodeId, setRemotesNodeId] = useState<number | null>(null)
  const [remotesPicked, setRemotesPicked] = useState(false)

  const proxyNodes = useMemo(() => nodes.filter(isProxyNode), [nodes])
  const vpnNodes = useMemo(() => nodes.filter((n) => !isProxyNode(n)), [nodes])

  const load = useCallback(async () => {
    setRefreshing(true)
    setLoadError(null)
    try {
      await Promise.all([refreshNodes(), refreshSyncGroups()])
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Не удалось загрузить прокси-узлы'
      setLoadError(message)
      notifyError(message)
    } finally {
      setRefreshing(false)
      setBootstrapped(true)
    }
  }, [notifyError, refreshNodes, refreshSyncGroups])

  useEffect(() => {
    if (!embedded) void load()
    // Mount bootstrap only — manual refresh uses load(); panel updates use refreshNodes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const focusedProxy = proxyNodes.find((n) => n.id === proxyId) ?? (proxyNodes.length === 1 ? proxyNodes[0] : undefined)
  const target = focusedProxy ? routeTarget(focusedProxy, vpnNodes) : null
  useEffect(() => {
    setRemotesPicked(false)
  }, [proxyId])
  useEffect(() => {
    setRemotesNodeId((prev) => {
      if ((dirty || remotesPicked) && prev != null && vpnNodes.some((n) => n.id === prev)) return prev
      if (target) return target.id
      return pickDefaultRemotesNodeId(vpnNodes, proxyNodes, activeNode, syncGroups)
    })
  }, [vpnNodes, proxyNodes, activeNode, syncGroups, remotesPicked, target, dirty])

  const pickRemotesNode = (id: number) => {
    if (id === remotesNodeId) return
    const select = () => {
      setRemotesPicked(true)
      setRemotesNodeId(id)
      setDirty(false)
    }
    if (!dirty) return select()
    confirm({
      title: 'Сменить VPN-узел?',
      description: 'Несохранённые адреса подключения будут потеряны.',
      confirmLabel: 'Сменить без сохранения',
      destructive: true,
      onConfirm: select,
    })
  }

  const handlePanelUpdated = useCallback(async () => {
    try {
      await refreshNodes()
    } catch {
      // Best-effort; panel already showed its own success/error toast.
    }
  }, [refreshNodes])

  const remotesNode = useMemo(
    () => (remotesNodeId == null ? null : (vpnNodes.find((n) => n.id === remotesNodeId) ?? null)),
    [remotesNodeId, vpnNodes],
  )

  const remotesNodeLabel = remotesNode ? vpnSelectLabel(remotesNode, syncGroups) : null

  const proxiesLinkedToRemotes = useMemo(() => {
    if (remotesNodeId == null) return []
    return proxyNodes.filter((p) => proxyLinkedToVpnNode(p.linked_vpn_node_id, remotesNodeId, syncGroups))
  }, [proxyNodes, remotesNodeId, syncGroups])

  return (
    <div className="space-y-6">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <HaReplicaBanner />

      {!embedded && (
        <>
          <PageSectionHeader
            icon={Network}
            title="Прокси"
            docsHref={DOCS.proxyNodes}
            docsLabel="Инструкция"
            description={
              <>
                Сводка по прокси-узлам и адресам OpenVPN. Адреса remote хранятся на VPN-узле — выберите узел ниже (у
                одной HA можно указать прокси, у другой — только зарубежные). Панель не ставит и не запускает{' '}
                <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">proxy.sh</code>.
              </>
            }
            actions={
              <div className="flex flex-wrap gap-2">
                <Button type="button" variant="secondary" size="sm" onClick={() => void load()} disabled={refreshing}>
                  <RefreshCw className="mr-1.5 h-4 w-4" />
                  Обновить
                </Button>
                <Button type="button" variant="outline" size="sm" asChild>
                  <a href={AZ_PROXY_SH_DOCS_URL} target="_blank" rel="noopener noreferrer">
                    AntiZapret proxy.sh
                    <ExternalLink className="ml-1.5 h-3.5 w-3.5" />
                  </a>
                </Button>
              </div>
            }
          />

          <section className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold tracking-tight">Прокси-узлы</h3>
              {bootstrapped && !loadError && <Badge variant="secondary">{proxyNodes.length}</Badge>}
            </div>

            {!bootstrapped ? (
              <Spinner label="Загрузка прокси-узлов..." className="py-8" />
            ) : loadError ? (
              <div className="space-y-3">
                <SettingsAlert variant="danger" title="Ошибка загрузки">
                  {loadError}
                </SettingsAlert>
                <Button type="button" variant="secondary" size="sm" onClick={() => void load()}>
                  <RefreshCw className="mr-1.5 h-4 w-4" />
                  Повторить
                </Button>
              </div>
            ) : proxyNodes.length === 0 ? (
              <EmptyState
                icon={Network}
                title="Нет прокси-узлов"
                description="Для добавления прокси включите модуль «Узлы»."
              />
            ) : (
              <div className="space-y-4">
                {proxyNodes.map((node) => (
                  <Card key={node.id}>
                    <CardHeader className="pb-3">
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="min-w-0 space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <CardTitle className="text-base">{node.name}</CardTitle>
                            <Badge variant="outline" className="text-[10px]">
                              Прокси
                            </Badge>
                            <ProxyLinkBadge
                              linkedVpnNodeId={node.linked_vpn_node_id}
                              nodes={nodes}
                              syncGroups={syncGroups}
                              showUnlinked
                            />
                            <NodeStatusBadge status={node.status} />
                          </div>
                          <CardDescription className="font-mono text-xs">
                            {node.host}:{node.port}
                          </CardDescription>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {node.linked_vpn_node_id != null &&
                            vpnNodes.some((v) => v.id === node.linked_vpn_node_id) && (
                              <Button
                                type="button"
                                variant={
                                  node.linked_vpn_node_id != null &&
                                  proxyLinkedToVpnNode(node.linked_vpn_node_id, remotesNodeId, syncGroups)
                                    ? 'secondary'
                                    : 'outline'
                                }
                                size="sm"
                                onClick={() => pickRemotesNode(node.linked_vpn_node_id!)}
                              >
                                <Cable className="mr-1.5 h-3.5 w-3.5" />
                                Адреса VPN
                              </Button>
                            )}
                        </div>
                      </div>
                    </CardHeader>
                    <CardContent>
                      <ProxyNodePanel
                        node={node}
                        nodes={nodes}
                        syncGroups={syncGroups}
                        onUpdated={handlePanelUpdated}
                      />
                    </CardContent>
                  </Card>
                ))}
              </div>
            )}
          </section>
        </>
      )}

      <section className={embedded ? 'fl-box space-y-3' : 'space-y-3 rounded-xl border bg-card p-4'}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold">Адреса подключения</h2>
          <a className="text-sm text-primary" href={AZ_PROXY_SH_DOCS_URL} target="_blank" rel="noopener noreferrer">
            Инструкция proxy.sh ↗
          </a>
        </div>
        <p className="text-sm text-muted-foreground">
          Адреса OpenVPN хранятся отдельно на каждом VPN-узле. Сохранение списка не меняет назначение прокси.
        </p>
        {focusedProxy && (!target || target.id !== remotesNodeId) && (
          <SettingsAlert variant="warning" title="Проверьте назначение прокси">
            {focusedProxy.name} → {focusedProxy.destination_ip || 'адрес не задан'}.{' '}
            {target ? 'Выбран другой VPN-узел.' : 'Не удалось однозначно определить VPN-узел по IP-адресу.'}
          </SettingsAlert>
        )}
        {vpnNodes.length === 0 ? (
          <SettingsAlert variant="warning" title="Нет VPN-узлов">
            Добавьте VPN-узел на странице Узлы — без него список remote задать нельзя.
          </SettingsAlert>
        ) : (
          <div className="space-y-3">
            <div className="grid min-w-0 max-w-lg grid-cols-1 gap-1.5">
              <Label htmlFor="proxy-remotes-vpn">VPN-узел</Label>
              <Select
                value={remotesNodeId != null ? String(remotesNodeId) : undefined}
                onValueChange={(value) => pickRemotesNode(Number(value))}
              >
                <SelectTrigger id="proxy-remotes-vpn">
                  <SelectValue placeholder="Выберите VPN-узел" />
                </SelectTrigger>
                <SelectContent>
                  {vpnNodes.map((node) => (
                    <SelectItem key={node.id} value={String(node.id)}>
                      {vpnSelectLabel(node, syncGroups)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {remotesNodeLabel && (
                <p className="text-xs text-muted-foreground">
                  Редактируется: <span className="font-medium text-foreground">{remotesNodeLabel}</span>
                  {proxiesLinkedToRemotes.length > 0
                    ? ` · прокси: ${proxiesLinkedToRemotes.map((p) => p.name).join(', ')}`
                    : ' · прокси не привязан (можно оставить только зарубежные адреса)'}
                </p>
              )}
            </div>
            {remotesNode &&
              findNodeHaMembership(remotesNode.id, syncGroups) &&
              syncGroups.some((g) => g.replica_node_ids.includes(remotesNode.id)) && (
                <SettingsAlert variant="info">
                  Это резервный узел. Измените адреса на основном узле HA-группы.
                </SettingsAlert>
              )}
            <RemoteHostsCard
              key={remotesNodeId ?? 'none'}
              nodeId={remotesNodeId}
              variant="embedded"
              onDirtyChange={setDirty}
              missingNodeMessage="Выберите VPN-узел в списке выше."
            />
          </div>
        )}
      </section>

      <section className="space-y-3">
        <h3 className="text-sm font-semibold tracking-tight">Быстрые ссылки</h3>
        <div className="grid gap-3 sm:grid-cols-2">
          {QUICK_LINKS.map((item) => {
            const Icon = item.icon
            return (
              <Link
                key={item.to}
                to={item.to}
                className="group flex items-start gap-3 rounded-xl border bg-card p-4 transition-colors hover:bg-muted/40"
              >
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                  <Icon className="h-4 w-4" />
                </div>
                <div className="min-w-0">
                  <p className="text-sm font-medium group-hover:text-foreground">{item.label}</p>
                  <p className="text-xs text-muted-foreground">{item.description}</p>
                </div>
              </Link>
            )
          })}
        </div>
      </section>
    </div>
  )
}
