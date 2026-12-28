import { useMemo, useState } from 'react'
import { ChevronDown, ChevronsDownUp, ChevronsUpDown, Clock, User } from 'lucide-react'
import MonitoringConnectionsList, {
  type DeviceDisconnectTarget,
  type MonitoringConnectionRow,
} from '@/components/monitoring/MonitoringConnectionsList'
import { Badge } from '@/components/ui/badge'
import { ProtocolBadge } from '@/components/ui/protocol-badge'
import { Button } from '@/components/ui/button'
import type { NocSortDir, NocSortKey } from '@/components/noc/NocConnectionFilters'
import { groupConnectionsByOwner } from '@/lib/connectionUserGroups'
import { formatDateTime } from '@/lib/datetime'
import { pluralRu } from '@/lib/plural'
import { formatBytes } from '@/lib/trafficFormat'
import { TRAFFIC_DOWN, TRAFFIC_UP } from '@/lib/uiLabels'
import { cn } from '@/lib/utils'

type MonitoringUsersListProps = {
  rows: MonitoringConnectionRow[]
  showNodeColumn: boolean
  sortKey?: NocSortKey
  sortDir?: NocSortDir
  onSortChange?: (key: NocSortKey, dir: NocSortDir) => void
  onDisconnectOpenVpn?: (clientName: string, nodeId?: number | null) => void
  onDisconnectDevice?: (target: DeviceDisconnectTarget, blockMinutes?: number) => void
}

/**
 * NOC connections grouped by the user who owns the config.
 *
 * A collapsed row shows the per-user totals (connections, online, traffic,
 * nodes); expanding reuses the regular connection list for that user, so
 * sorting, pagination and the disconnect action stay identical.
 */
export default function MonitoringUsersList({
  rows,
  showNodeColumn,
  sortKey,
  sortDir,
  onSortChange,
  onDisconnectOpenVpn,
  onDisconnectDevice,
}: MonitoringUsersListProps) {
  const groups = useMemo(
    () => groupConnectionsByOwner(rows, sortKey && sortDir ? { key: sortKey, dir: sortDir } : undefined),
    [rows, sortKey, sortDir],
  )
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set())
  const allExpanded = groups.length > 0 && groups.every((group) => expanded.has(group.key))

  const toggle = (key: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const toggleAll = () => {
    setExpanded(allExpanded ? new Set() : new Set(groups.map((group) => group.key)))
  }

  if (groups.length === 0) return null

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">
          {groups.length} {pluralRu(groups.length, ['пользователь', 'пользователя', 'пользователей'])} ·{' '}
          {rows.length} {pluralRu(rows.length, ['подключение', 'подключения', 'подключений'])}
        </p>
        <Button type="button" variant="ghost" size="sm" className="gap-1.5 text-xs" onClick={toggleAll}>
          {allExpanded ? <ChevronsDownUp size={14} /> : <ChevronsUpDown size={14} />}
          {allExpanded ? 'Свернуть все' : 'Развернуть все'}
        </Button>
      </div>

      {groups.map((group) => {
        const open = expanded.has(group.key)
        const lastActivity = group.lastActivity > 0 ? formatDateTime(new Date(group.lastActivity).toISOString()) : null
        return (
          <div key={group.key} className="overflow-hidden rounded-xl border border-border/80 bg-card">
            <button
              type="button"
              onClick={() => toggle(group.key)}
              aria-expanded={open}
              className={cn(
                'flex w-full flex-col gap-3 p-4 text-left transition-colors hover:bg-muted/40 sm:flex-row sm:items-center sm:justify-between',
                open && 'bg-primary/5',
              )}
            >
              <div className="flex min-w-0 items-start gap-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border bg-muted/60">
                  <User size={16} className={group.onlineCount > 0 ? 'text-primary' : 'text-muted-foreground'} />
                </span>
                <div className="min-w-0 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="truncate text-base font-semibold">{group.ownerName}</span>
                    <Badge variant={group.onlineCount > 0 ? 'success' : 'secondary'} className="text-[10px]">
                      {group.onlineCount > 0 ? 'Онлайн' : 'Офлайн'}
                    </Badge>
                    <Badge variant="outline" className="text-[10px]">
                      {group.onlineCount}/{group.connectionsCount}{' '}
                      {pluralRu(group.connectionsCount, ['подключение', 'подключения', 'подключений'])}
                    </Badge>
                    {group.protocols.map((protocol) => (
                      <ProtocolBadge key={protocol} protocol={protocol} />
                    ))}
                  </div>
                  <p className="truncate text-xs text-muted-foreground">
                    {group.nodes.length > 0 ? `Узлы: ${group.nodes.join(', ')}` : 'Узел не определён'}
                    {lastActivity ? ' · активность: ' : ''}
                    {lastActivity ? (
                      <span className="inline-flex items-center gap-1 align-middle">
                        <Clock size={11} className="shrink-0" />
                        {lastActivity}
                      </span>
                    ) : null}
                  </p>
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-4 pl-11 sm:pl-0">
                <div className="text-right">
                  <p className="text-[10px] uppercase tracking-wide text-muted-foreground">{TRAFFIC_DOWN} / {TRAFFIC_UP}</p>
                  <p className="mono text-sm font-medium tabular-nums">
                    {formatBytes(group.tx)} / {formatBytes(group.rx)}
                  </p>
                </div>
                <ChevronDown
                  size={18}
                  className={cn('shrink-0 text-muted-foreground transition-transform', open && 'rotate-180')}
                />
              </div>
            </button>
            {open && (
              <div className="border-t bg-muted/10 p-3 sm:p-4">
                <MonitoringConnectionsList
                  rows={group.rows}
                  showNodeColumn={showNodeColumn}
                  sortKey={sortKey}
                  sortDir={sortDir}
                  onSortChange={onSortChange}
                  onDisconnectOpenVpn={onDisconnectOpenVpn}
                  onDisconnectDevice={onDisconnectDevice}
                />
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
