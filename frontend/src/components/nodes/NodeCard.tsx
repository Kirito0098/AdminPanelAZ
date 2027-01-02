import { formatDurationShort } from '@/lib/formatTraffic'
import { Check, Globe, Server, Star } from 'lucide-react'
import ProxyLinkBadge from '@/components/proxy/ProxyLinkBadge'
import { NodeStatusBadge } from '@/components/NodeSelector'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { isNodeHaReplica } from '@/lib/nodeHa'
import { cn } from '@/lib/utils'
import type { Node, NodeSyncGroup, NodeTransportId } from '@/types'
import NodeActions from './NodeActions'
import NodeConnectionErrorAlert from './NodeConnectionErrorAlert'
import NodeTransportBadge from './NodeTransportBadge'
import ProxyDestinationLine from './ProxyDestinationLine'
import ProxyNodePanel from './ProxyNodePanel'
import { formatLastSeen, getNodeMeta, nodeUsesInsecureHttp } from './nodeHelpers'
import { isProxyNode } from './nodeKind'

type NodeCardProps = {
  node: Node
  isActive: boolean
  isDefault: boolean
  showProxyUi: boolean
  nodes: Node[]
  syncGroups: NodeSyncGroup[]
  healthLoading: boolean
  activateLoading: boolean
  selected?: boolean
  onToggleSelect?: () => void
  onActivate: () => void
  onMakeDefault: () => void
  onHealth: () => void
  onUpdate: () => void
  onRestart: () => void
  onRotateKey: () => void
  onTransportChange: (transport: NodeTransportId) => void
  onConfigureSsh?: () => void
  onEdit: () => void
  onDelete: () => void
  /** Stage 4: выдать сервер пользователям (показывается только для доступных серверов). */
  onAssignToUsers?: () => void
  onProxyUpdated?: () => void | Promise<void>
}

export default function NodeCard({
  node,
  isActive,
  isDefault,
  showProxyUi,
  nodes,
  syncGroups,
  healthLoading,
  activateLoading,
  selected = false,
  onToggleSelect,
  onActivate,
  onMakeDefault,
  onHealth,
  onUpdate,
  onRestart,
  onRotateKey,
  onTransportChange,
  onConfigureSsh,
  onEdit,
  onDelete,
  onAssignToUsers,
  onProxyUpdated,
}: NodeCardProps) {
  const meta = getNodeMeta(node)
  const lastSeen = formatLastSeen(node.last_seen_at)
  const address = node.is_local ? 'local' : `${node.host}:${node.port}`
  const isProxy = isProxyNode(node)
  const isReplica = isNodeHaReplica(node.id, syncGroups)
  const showProxyAffordance = showProxyUi && isProxy

  return (
    <Card
      className={cn(
        'overflow-hidden border-border/70 transition-colors',
        isActive && 'border-primary/40 bg-primary/[0.04]',
        node.status === 'offline' && !isActive && 'border-destructive/20',
      )}
    >
      <div
        className={cn(
          'h-1 w-full',
          isActive
            ? 'bg-primary'
            : node.status === 'online'
              ? 'bg-emerald-500/70'
              : node.status === 'offline'
                ? 'bg-destructive/70'
                : 'bg-muted-foreground/30',
        )}
        aria-hidden
      />
      <CardHeader className="pb-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 space-y-1">
            <CardTitle className="flex flex-wrap items-center gap-2 text-base">
              {onToggleSelect && (
                <input
                  type="checkbox"
                  checked={selected}
                  onChange={onToggleSelect}
                  aria-label={`Выбрать ${node.name}`}
                  className="h-4 w-4 rounded border"
                />
              )}
              <Server size={16} className="shrink-0 text-muted-foreground" />
              <span className="truncate font-semibold tracking-tight">{node.name}</span>
              {isProxy && (
                <Badge variant="outline" className="border-amber-500/40 text-[10px] text-amber-800 dark:text-amber-100">
                  Прокси
                </Badge>
              )}
              {isProxy && !showProxyUi && (
                <Badge variant="secondary" className="text-[10px]">
                  модуль выкл
                </Badge>
              )}
              {showProxyAffordance && (
                <ProxyLinkBadge
                  linkedVpnNodeId={node.linked_vpn_node_id}
                  nodes={nodes}
                  syncGroups={syncGroups}
                  showUnlinked
                />
              )}
              {isActive && (
                <Badge variant="default" className="text-[10px]">
                  <Check size={10} />
                  открыт у вас
                </Badge>
              )}
              {isDefault && (
                <Badge variant="secondary" className="text-[10px]">
                  <Star size={10} />
                  основной для пользователей
                </Badge>
              )}
            </CardTitle>
            <CardDescription className="font-mono text-xs tabular-nums text-muted-foreground">
              {address}
            </CardDescription>
          </div>
          <NodeStatusBadge status={node.status} />
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
          <div>
            <p className="text-xs text-muted-foreground">IP сервера</p>
            <p className="font-mono text-xs">{meta.serverIp ?? '—'}</p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Службы</p>
            <p>{meta.servicesLabel ?? '—'}</p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Agent</p>
            <p className="font-mono text-xs">{meta.agentVersion ?? '—'}</p>
            {node.agent_outdated && (
              <p className="text-xs text-amber-700 dark:text-amber-300">устарел, обновите узел</p>
            )}
            {typeof node.metadata?.clock_skew_seconds === 'number' && (
              <p className="text-xs text-amber-700 dark:text-amber-300">
                часы {node.metadata.clock_skew_seconds > 0 ? 'спешат' : 'отстают'} на{' '}
                {formatDurationShort(Math.abs(node.metadata.clock_skew_seconds))}: проверьте время на сервере
              </p>
            )}
          </div>
        </div>
        <div className="rounded-md border border-border/60 bg-muted/20 p-3 space-y-2">
          <p className="text-xs font-medium text-muted-foreground">Связь</p>
          <div className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
            <div>
              <span className="text-muted-foreground">TLS </span>
              {meta.listenTls === null && meta.expectedTls === null ? (
                <span>— (обновите агент ≥1.8)</span>
              ) : (
                <span>
                  факт {meta.listenTls == null ? '—' : meta.listenTls ? 'HTTPS' : 'HTTP'}
                  {' / '}
                  ожид. {meta.expectedTls == null ? '—' : meta.expectedTls ? 'HTTPS' : 'HTTP'}
                  {meta.tlsMismatch ? ' · mismatch' : ''}
                </span>
              )}
            </div>
            <div>
              <span className="text-muted-foreground">Uptime </span>
              <span>
                {meta.uptimeSec == null
                  ? '—'
                  : meta.uptimeSec < 120
                    ? `${meta.uptimeSec} с`
                    : `${Math.floor(meta.uptimeSec / 60)} мин`}
              </span>
            </div>
            <div className="sm:col-span-2">
              <span className="text-muted-foreground">Последний ok </span>
              <span>{meta.lastHealthOkAt ? formatLastSeen(meta.lastHealthOkAt) : '—'}</span>
            </div>
            {meta.lastLinkError?.message && (
              <div className="sm:col-span-2 text-amber-800 dark:text-amber-100">
                <span className="font-mono">{meta.lastLinkError.code ?? 'error'}</span>
                {': '}
                {meta.lastLinkError.message}
                {meta.lastLinkError.hint ? ` — ${meta.lastLinkError.hint}` : ''}
              </div>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          {node.is_local ? (
            <Badge variant="secondary">Локальный</Badge>
          ) : (
            <Badge variant="outline">
              <Globe size={10} />
              Удалённый
            </Badge>
          )}
          <NodeTransportBadge node={node} />
          {nodeUsesInsecureHttp(node) && (
            <span
              className="text-amber-800 dark:text-amber-100"
              title={
                isProxy
                  ? 'API-ключ и данные узла идут открытым текстом. Включите HTTPS + mTLS для proxy_agent (сертификаты ставятся вручную) или SSH-туннель.'
                  : 'API-ключ и данные узла идут открытым текстом. Включите HTTPS + mTLS (сертификаты панель выдаст сама) или SSH-туннель.'
              }
            >
              открытый текст — включите mTLS
            </span>
          )}
          {lastSeen && <span>Последняя проверка: {lastSeen}</span>}
        </div>
        {node.status === 'offline' && meta.lastError && (
          <NodeConnectionErrorAlert node={node} lastError={meta.lastError} />
        )}
        {showProxyAffordance && (
          onProxyUpdated ? (
            <ProxyNodePanel node={node} nodes={nodes} syncGroups={syncGroups} onUpdated={onProxyUpdated} />
          ) : (
            <ProxyDestinationLine node={node} />
          )
        )}
        <NodeActions
          node={node}
          isActive={isActive}
          isDefault={isDefault}
          isReplica={isReplica}
          isProxy={isProxy}
          healthLoading={healthLoading}
          activateLoading={activateLoading}
          onActivate={onActivate}
          onMakeDefault={onMakeDefault}
          onHealth={onHealth}
          onUpdate={onUpdate}
          onRestart={onRestart}
          onRotateKey={onRotateKey}
          onTransportChange={onTransportChange}
          onConfigureSsh={onConfigureSsh}
          onEdit={onEdit}
          onDelete={onDelete}
          onAssignToUsers={onAssignToUsers}
        />
      </CardContent>
    </Card>
  )
}
