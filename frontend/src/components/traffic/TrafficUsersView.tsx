import { Fragment, useEffect, useMemo, useState, type ReactNode } from 'react'
import { ChevronDown, Clock, User } from 'lucide-react'
import ResponsiveDataView from '@/components/shared/ResponsiveDataView'
import RowToggle from '@/components/shared/RowToggle'
import ShareBar from '@/components/shared/ShareBar'
import { Badge } from '@/components/ui/badge'
import { ProtocolBadge } from '@/components/ui/protocol-badge'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatDateTime } from '@/lib/datetime'
import { formatBytes, formatPeriodBytes, protocolLabel, sumPeriodBytes } from '@/lib/trafficFormat'
import { TRAFFIC_DOWN, TRAFFIC_UP } from '@/lib/uiLabels'
import type { TrafficUserGroup } from '@/lib/userGrouping'
import { cn } from '@/lib/utils'
import type { TrafficClientRow } from '@/types'

type TrafficUsersViewProps = {
  groups: TrafficUserGroup[]
  /** Весь трафик выборки — 100 % для доли. */
  totalBytes: number
  periodLabel?: string
  selectedClient: string
  selectedProtocol: string
  onToggleClient: (clientName: string, protocol: string) => void
  renderDetails: (row: TrafficClientRow) => ReactNode
}

function UserSummary({ group, open }: { group: TrafficUserGroup; open: boolean }) {
  return (
    <>
      <div className="flex min-w-0 items-start gap-3">
        <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border bg-muted/60">
          <User size={16} className={group.isActive ? 'text-primary' : 'text-muted-foreground'} />
        </span>
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="truncate text-base font-semibold">{group.username}</span>
            <Badge variant={group.isActive ? 'success' : 'secondary'} className="text-[10px]">
              {group.isActive ? 'Онлайн' : 'Офлайн'}
            </Badge>
            <Badge variant="outline" className="text-[10px]">
              {group.activeConfigsCount}/{group.configsCount} конфигов
            </Badge>
            {group.protocols.map((protocol) => (
              <ProtocolBadge key={protocol} protocol={protocol} />
            ))}
          </div>
          <p className="inline-flex items-center gap-1 text-xs text-muted-foreground">
            <Clock size={11} className="shrink-0" />
            {formatDateTime(group.lastSeenAt)}
          </p>
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-4 pl-11 sm:pl-0">
        <div className="text-right">
          <p className="text-[10px] uppercase tracking-wide text-muted-foreground">За период</p>
          <p className="mono text-sm font-medium tabular-nums">{formatBytes(sumPeriodBytes(group.rows, 'traffic_period'))}</p>
          <small className="flow-proto">Всего {formatBytes(group.totalBytes)}</small>
        </div>
        <ChevronDown
          size={18}
          className={cn('shrink-0 text-muted-foreground transition-transform', open && 'rotate-180')}
        />
      </div>
    </>
  )
}

/**
 * Traffic rows grouped by the user who owns the configs.
 *
 * Groups are collapsed by default and show per-user totals; expanding reveals
 * the individual config rows. Selecting a config still opens the usual chart
 * and policy details through ``renderDetails``.
 */
export default function TrafficUsersView({
  groups,
  totalBytes,
  periodLabel,
  selectedClient,
  selectedProtocol,
  onToggleClient,
  renderDetails,
}: TrafficUsersViewProps) {
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set())
  const selectedGroupKey = useMemo(
    () =>
      groups.find((group) =>
        group.rows.some((row) => row.common_name === selectedClient && row.protocol_type === selectedProtocol),
      )?.key ?? null,
    [groups, selectedClient, selectedProtocol],
  )

  const isGroupOpen = (group: TrafficUserGroup) => expanded.has(group.key)

  useEffect(() => {
    if (!selectedGroupKey) return
    setExpanded((prev) => {
      if (prev.has(selectedGroupKey)) return prev
      const next = new Set(prev)
      next.add(selectedGroupKey)
      return next
    })
  }, [selectedGroupKey])

  const toggleGroup = (key: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const isRowSelected = (row: TrafficClientRow) =>
    row.common_name === selectedClient && row.protocol_type === selectedProtocol

  return (
    <ResponsiveDataView
      mobile={groups.map((group) => {
        const open = isGroupOpen(group)
        return (
          <div
            key={group.key}
            className={cn('overflow-hidden rounded-lg border transition-colors', open && 'border-primary/50')}
          >
            <button
              type="button"
              onClick={() => toggleGroup(group.key)}
              aria-expanded={open}
              className={cn(
                'flex w-full flex-col gap-3 p-4 text-left transition-colors hover:bg-muted/40',
                open && 'bg-primary/5',
              )}
            >
              <UserSummary group={group} open={open} />
            </button>
            {open && (
              <div className="border-t bg-muted/10">
                {group.rows.map((row) => {
                  const rowSelected = isRowSelected(row)
                  return (
                    <div key={`${row.common_name}-${row.protocol_type}`} className="border-b last:border-b-0">
                      <button
                        type="button"
                        onClick={() => onToggleClient(row.common_name, row.protocol_type)}
                        aria-expanded={rowSelected}
                        className={cn(
                          'flex w-full items-center justify-between gap-3 p-3 text-left transition-colors hover:bg-muted/40',
                          rowSelected && 'bg-primary/5',
                        )}
                      >
                        <div className="min-w-0">
                          <p className="truncate text-sm font-medium">{row.common_name}</p>
                          <ProtocolBadge protocol={row.protocol_type} className="mt-1" />
                        </div>
                        <div className="shrink-0 text-right">
                          <p className="mono text-sm tabular-nums">{formatBytes(row.total_bytes)}</p>
                          <p className="text-[10px] text-muted-foreground">
                            за период: {formatPeriodBytes(row, row.traffic_period)}
                          </p>
                        </div>
                      </button>
                      {rowSelected && <div className="border-t bg-card p-3">{renderDetails(row)}</div>}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        )
      })}
      desktop={
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-8" />

              <TableHead>Абонент</TableHead>
              <TableHead>Протокол</TableHead>
              <TableHead className="text-right">За период · {periodLabel}</TableHead>
              <TableHead className="text-right">{TRAFFIC_DOWN}</TableHead>
              <TableHead className="text-right">{TRAFFIC_UP}</TableHead>
              <TableHead className="text-right">За всё время</TableHead>
              <TableHead>Доля</TableHead>
              <TableHead>Статус</TableHead>
              <TableHead>Активность</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {groups.map((group) => (
              <UserGroupRows
                key={group.key}
                group={group}
                open={isGroupOpen(group)}
                totalBytes={totalBytes}
                isRowSelected={isRowSelected}
                onToggleGroup={() => toggleGroup(group.key)}
                onToggleClient={onToggleClient}
                renderDetails={renderDetails}
              />
            ))}
          </TableBody>
        </Table>
      }
      mobileClassName="space-y-3"
      desktopClassName="overflow-x-auto rounded-md border"
    />
  )
}

function UserGroupRows({
  group,
  open,
  totalBytes,
  isRowSelected,
  onToggleGroup,
  onToggleClient,
  renderDetails,
}: {
  group: TrafficUserGroup
  open: boolean
  totalBytes: number
  isRowSelected: (row: TrafficClientRow) => boolean
  onToggleGroup: () => void
  onToggleClient: (clientName: string, protocol: string) => void
  renderDetails: (row: TrafficClientRow) => ReactNode
}) {
  return (
    <>
      <TableRow className={cn('cursor-pointer hover:bg-muted/50', open && 'bg-primary/5')} onClick={onToggleGroup}>
        <TableCell className="w-8 px-2">
          <ChevronDown size={16} className={cn('text-muted-foreground transition-transform', open && 'rotate-180')} />
        </TableCell>
        <TableCell>
          <RowToggle open={open} onToggle={onToggleGroup}>
            <span className="font-medium">{group.username}</span>
          </RowToggle>{' '}
          <small title="Активные конфигурации" className="flow-count">
            {group.activeConfigsCount}/{group.configsCount}
          </small>
        </TableCell>
        <TableCell className="flow-network">
          {group.protocols.map((p) => (
            <span key={p}>{protocolLabel(p)}</span>
          ))}
        </TableCell>
        <TableCell className="flow-period-value">{formatBytes(sumPeriodBytes(group.rows, 'traffic_period'))}</TableCell>
        <TableCell className="flow-num">{formatBytes(sumPeriodBytes(group.rows, 'period_sent'))}</TableCell>
        <TableCell className="flow-num">{formatBytes(sumPeriodBytes(group.rows, 'period_received'))}</TableCell>
        <TableCell className="flow-num">{formatBytes(group.totalBytes)}</TableCell>
        <TableCell className="flow-share">
          <div title="Доля от общего трафика выборки">
            <ShareBar value={group.totalBytes} max={totalBytes} />
          </div>
        </TableCell>
        <TableCell>
          <span className="flow-status" data-live={group.isActive}>
            {group.isActive ? 'Онлайн' : 'Офлайн'}
          </span>
        </TableCell>
        <TableCell className="flow-time">{formatDateTime(group.lastSeenAt)}</TableCell>
      </TableRow>
      {open &&
        group.rows.map((row) => {
          const rowSelected = isRowSelected(row)
          return (
            <Fragment key={`${row.common_name}-${row.protocol_type}`}>
              <TableRow
                className={cn('cursor-pointer hover:bg-muted/50', rowSelected && 'bg-primary/5')}
                onClick={() => onToggleClient(row.common_name, row.protocol_type)}
              >
                <TableCell className="w-8 px-2">
                  <ChevronDown
                    size={14}
                    className={cn('text-muted-foreground transition-transform', rowSelected && 'rotate-180')}
                  />
                </TableCell>
                <TableCell className="pl-6 text-sm">
                  <RowToggle open={rowSelected} onToggle={() => onToggleClient(row.common_name, row.protocol_type)}>
                    {row.common_name}
                  </RowToggle>
                </TableCell>
                <TableCell className="flow-network">
                  <span>{protocolLabel(row.protocol_type)}</span>
                </TableCell>
                <TableCell className="flow-period-value">{formatPeriodBytes(row, row.traffic_period)}</TableCell>
                <TableCell className="flow-num">{formatPeriodBytes(row, row.period_sent)}</TableCell>
                <TableCell className="flow-num">{formatPeriodBytes(row, row.period_received)}</TableCell>
                <TableCell className="flow-num">{formatBytes(row.total_bytes)}</TableCell>
                <TableCell className="flow-share">
                  <div title="Доля от общего трафика выборки">
                    <ShareBar value={row.total_bytes} max={totalBytes} />
                  </div>
                </TableCell>
                <TableCell>
                  <span className="flow-status" data-live={row.is_active}>
                    {row.is_active ? 'Онлайн' : 'Офлайн'}
                  </span>
                </TableCell>
                <TableCell className="flow-time">{formatDateTime(row.last_seen_at)}</TableCell>
              </TableRow>
              {rowSelected && (
                <TableRow className="bg-muted/20 hover:bg-muted/20">
                  <TableCell colSpan={10} className="p-0">
                    <div className="border-t border-primary/30 p-3">{renderDetails(row)}</div>
                  </TableCell>
                </TableRow>
              )}
            </Fragment>
          )
        })}
    </>
  )
}
