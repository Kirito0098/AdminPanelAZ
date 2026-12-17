import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  Activity,
  Cable,
  ExternalLink,
  Network,
  Puzzle,
  RefreshCw,
  Server,
  Settings2,
} from 'lucide-react'
import { ApiError } from '@/api/client'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import { NodeStatusBadge } from '@/components/NodeSelector'
import ProxyNodePanel, { AZ_PROXY_SH_DOCS_URL } from '@/components/nodes/ProxyNodePanel'
import { DOCS } from '@/lib/docsUrls'
import { isProxyNode } from '@/components/nodes/nodeKind'
import {
  pickDefaultRemotesNodeId,
  proxyLinkedToVpnNode,
} from '@/lib/proxyLinkTarget'
import ProxyLinkBadge from '@/components/proxy/ProxyLinkBadge'
import RemoteHostsCard from '@/components/proxy/RemoteHostsCard'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { findNodeHaMembership } from '@/lib/nodeHa'
import type { Node, NodeSyncGroup } from '@/types'

const ANTIZAPRET_REMOTES_HASH = encodeURIComponent('section-Адреса подключения')

const QUICK_LINKS = [
  {
    to: '/nodes',
    label: 'Узлы',
    description: 'Добавить или изменить прокси-узел',
    icon: Server,
  },
  {
    to: `/protocols/antizapret#${ANTIZAPRET_REMOTES_HASH}`,
    label: 'Конфиг AntiZapret',
    description: 'Адреса подключения и параметры setup',
    icon: Settings2,
  },
  {
    to: '/monitoring',
    label: 'NOC → Подключения',
    description: 'Домашний IP и пометка «через прокси»',
    icon: Activity,
  },
  {
    to: '/settings/modules',
    label: 'Настройки → Модули',
    description: 'Включить или выключить Прокси-узлы',
    icon: Puzzle,
  },
] as const

function vpnSelectLabel(node: Node, syncGroups: NodeSyncGroup[]): string {
  const membership = findNodeHaMembership(node.id, syncGroups)
  if (membership) {
    const group = syncGroups.find((g) => g.id === membership.groupId)
    const role = group?.primary_node_id === node.id ? 'primary' : 'replica'
    return `${node.name} · HA «${membership.groupName}» (${role})`
  }
  return node.name
}

export default function ProxyHubView() {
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
    void load()
    // Mount bootstrap only — manual refresh uses load(); panel updates use refreshNodes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    setRemotesNodeId((prev) => {
      if (remotesPicked && prev != null && vpnNodes.some((n) => n.id === prev)) return prev
      return pickDefaultRemotesNodeId(vpnNodes, proxyNodes, activeNode, syncGroups)
    })
  }, [vpnNodes, proxyNodes, activeNode, syncGroups, remotesPicked])

  const pickRemotesNode = useCallback((id: number) => {
    setRemotesPicked(true)
    setRemotesNodeId(id)
  }, [])

  const handlePanelUpdated = useCallback(async () => {
    try {
      await refreshNodes()
    } catch {
      // Best-effort; panel already showed its own success/error toast.
    }
  }, [refreshNodes])

  const remotesNode = useMemo(
    () => (remotesNodeId == null ? null : vpnNodes.find((n) => n.id === remotesNodeId) ?? null),
    [remotesNodeId, vpnNodes],
  )

  const remotesNodeLabel = remotesNode ? vpnSelectLabel(remotesNode, syncGroups) : null

  const proxiesLinkedToRemotes = useMemo(() => {
    if (remotesNodeId == null) return []
    return proxyNodes.filter((p) =>
      proxyLinkedToVpnNode(p.linked_vpn_node_id, remotesNodeId, syncGroups),
    )
  }, [proxyNodes, remotesNodeId, syncGroups])

  return (
    <div className="space-y-6">
      <HaReplicaBanner />

      <PageSectionHeader
        icon={Network}
        title="Прокси"
        docsHref={DOCS.proxyNodes}
        docsLabel="Инструкция"
        description={
          <>
            Сводка по прокси-узлам и адресам OpenVPN. Адреса remote хранятся на VPN-узле — выберите
            узел ниже (у одной HA можно указать прокси, у другой — только зарубежные). Панель не ставит
            и не запускает{' '}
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
          {bootstrapped && !loadError && (
            <Badge variant="secondary">{proxyNodes.length}</Badge>
          )}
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
            description="Добавьте узел типа «Прокси» на странице Узлы (модуль Прокси-узлы должен быть включён)."
            action={
              <Button asChild>
                <Link to="/nodes">Добавить на Узлах</Link>
              </Button>
            }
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
                              proxyLinkedToVpnNode(
                                node.linked_vpn_node_id,
                                remotesNodeId,
                                syncGroups,
                              )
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
                      <Button type="button" variant="ghost" size="sm" asChild>
                        <Link to="/nodes">Открыть на Узлах</Link>
                      </Button>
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

      <section className="space-y-3">
        <div className="space-y-1">
          <h3 className="text-sm font-semibold tracking-tight">Адреса подключения (VPN)</h3>
          <p className="text-xs text-muted-foreground">
            Список remote OpenVPN хранится отдельно на каждом VPN-узле. Полный блок setup — в{' '}
            <Link
              to={`/antizapret#${ANTIZAPRET_REMOTES_HASH}`}
              className="font-medium text-primary underline-offset-4 hover:underline"
            >
              Конфиг AntiZapret
            </Link>{' '}
            (там тоже для активного узла).
          </p>
        </div>

        {vpnNodes.length === 0 ? (
          <SettingsAlert variant="warning" title="Нет VPN-узлов">
            Добавьте VPN-узел на странице Узлы — без него список remote задать нельзя.
          </SettingsAlert>
        ) : (
          <div className="space-y-3">
            <div className="grid max-w-lg gap-1.5">
              <Label htmlFor="proxy-remotes-vpn">VPN-узел для списка remote</Label>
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
                  Редактируется:{' '}
                  <span className="font-medium text-foreground">{remotesNodeLabel}</span>
                  {proxiesLinkedToRemotes.length > 0
                    ? ` · прокси: ${proxiesLinkedToRemotes.map((p) => p.name).join(', ')}`
                    : ' · прокси не привязан (можно оставить только зарубежные адреса)'}
                </p>
              )}
            </div>
            <RemoteHostsCard
              key={remotesNodeId ?? 'none'}
              nodeId={remotesNodeId}
              variant="card"
              missingNodeMessage="Выберите VPN-узел в списке выше."
              cardDescription={
                remotesNodeLabel
                  ? `Список remote OpenVPN для «${remotesNode?.name ?? ''}». Первый адрес — слот входа (RU-прокси, если нужен). Нельзя совпадать с доменом панели.`
                  : undefined
              }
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
