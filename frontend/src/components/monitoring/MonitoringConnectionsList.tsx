import ConnectionDiagnosis from './ConnectionDiagnosis'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  ArrowDown,
  ArrowDownToLine,
  ArrowUp,
  ArrowUpFromLine,
  ChevronDown,
  Clock,
  Laptop,
  MapPin,
  MoreHorizontal,
  Unplug,
} from 'lucide-react'
import { formatBytes } from '@/lib/trafficFormat'
import {
  getConnectionDisplayAddress,
  getConnectionGeoLabel,
  NodeScopeBadge,
} from '@/components/monitoring/ConnectionAddress'
import EmptyState from '@/components/ui/EmptyState'
import ResponsiveDataView from '@/components/shared/ResponsiveDataView'
import { Badge } from '@/components/ui/badge'
import { ProtocolBadge } from '@/components/ui/protocol-badge'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { formatDateTime, parseTimestamp } from '@/lib/datetime'
import { formatBitrate, formatDurationShort, sessionDurationSeconds } from '@/lib/formatTraffic'
import { formatHaBadgeLabel, haBadgeTitle } from '@/lib/haBadgeLabel'
import { COL_CONNECTED_SINCE, COL_HANDSHAKE, COL_VPN_IP, TRAFFIC_DOWN, TRAFFIC_UP } from '@/lib/uiLabels'
import { cn } from '@/lib/utils'
import type { HaNodePresence, OpenVpnClient, VpnConfigHaInfo, WireGuardPeer } from '@/types'
import type { NocSortDir, NocSortKey } from '@/components/noc/NocConnectionFilters'
import { NOC_SORT_LABELS } from '@/components/noc/NocConnectionFilters'

const PAGE_SIZE = 25

type SortKey = NocSortKey
type SortDir = NocSortDir

type MonitoringConnectionProtocol = 'openvpn' | 'wireguard' | 'amneziawg2'

export type MonitoringConnectionRow = {
  key: string
  protocol: MonitoringConnectionProtocol
  clientName: string
  online: boolean
  nodeName?: string | null
  activeNodeName?: string | null
  haNodes?: HaNodePresence[]
  ha?: VpnConfigHaInfo | null
  ownerId?: number | null
  ownerName?: string | null
  address: string
  geoLabel: string | null
  city?: string | null
  isp?: string | null
  viaProxy?: boolean
  proxyResolved?: boolean
  vpnIp: string
  rx: number
  tx: number
  timeLabel: string
  sortTime: number
  durationSec: number | null
  rxBps: number | null
  txBps: number | null
  ratePending?: boolean
  interfaceName?: string
  /** OpenVPN profile (unit suffix) the session lives in, e.g. ``antizapret-udp``. */
  profile?: string | null
  clientId?: string | null
  peerId?: string | null
  cipher?: string | null
  nodeId?: number | null
}

/** AEAD ciphers are the only ones OpenVPN 2.7 should negotiate; others are a warning. */
function isAeadCipher(cipher: string) {
  return /^(AES-\d+-GCM|CHACHA20-POLY1305)/i.test(cipher.trim())
}

export type DeviceDisconnectTarget = {
  profile: string
  clientId: string
  nodeId?: number | null
  clientName: string
  address?: string
}

/** Блокировка действует на клиента целиком (banned_clients по common name), не на устройство. */
const DEVICE_BLOCK_MINUTES = [5, 15, 60]

function DeviceDisconnectMenu({
  target,
  onDisconnect,
  labeled = false,
}: {
  target: DeviceDisconnectTarget
  onDisconnect: (target: DeviceDisconnectTarget, blockMinutes?: number) => void
  labeled?: boolean
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant={labeled ? 'outline' : 'ghost'}
          size="sm"
          className={labeled ? 'gap-1.5 max-md:min-h-[44px]' : undefined}
          title={`Отключить устройство${target.address ? ` (${target.address})` : ` (Client ID ${target.clientId})`}`}
        >
          <Laptop size={14} />
          {labeled ? (
            <>
              Отключить устройство
              <ChevronDown size={12} aria-hidden />
            </>
          ) : null}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onSelect={() => onDisconnect(target)}>Только отключить</DropdownMenuItem>
        <DropdownMenuSeparator />
        {DEVICE_BLOCK_MINUTES.map((minutes) => (
          <DropdownMenuItem key={minutes} onSelect={() => onDisconnect(target, minutes)}>
            Отключить + блок {minutes} мин
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function ConnectionRowActions({
  row,
  onDisconnectOpenVpn,
  onDisconnectDevice,
}: {
  row: MonitoringConnectionRow
  onDisconnectOpenVpn?: (clientName: string, nodeId?: number | null) => void
  onDisconnectDevice?: (target: DeviceDisconnectTarget, blockMinutes?: number) => void
}) {
  if (row.protocol !== 'openvpn') return null
  const deviceTarget: DeviceDisconnectTarget | null =
    row.clientId && row.profile
      ? {
          profile: row.profile,
          clientId: row.clientId,
          nodeId: row.nodeId,
          clientName: row.clientName,
          address: row.address,
        }
      : null

  if ((!deviceTarget || !onDisconnectDevice) && !onDisconnectOpenVpn) return null

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-8 w-8 p-0"
          aria-label="Действия с подключением"
        >
          <MoreHorizontal size={16} />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {deviceTarget && onDisconnectDevice && (
          <>
            <DropdownMenuItem onSelect={() => onDisconnectDevice(deviceTarget)}>
              <Laptop size={14} /> Отключить устройство
            </DropdownMenuItem>
            {DEVICE_BLOCK_MINUTES.map((minutes) => (
              <DropdownMenuItem
                key={minutes}
                onSelect={() => onDisconnectDevice(deviceTarget, minutes)}
              >
                <Laptop size={14} /> Отключить устройство и заблокировать на {minutes} мин
              </DropdownMenuItem>
            ))}
          </>
        )}
        {deviceTarget && onDisconnectDevice && onDisconnectOpenVpn && <DropdownMenuSeparator />}
        {onDisconnectOpenVpn && (
          <DropdownMenuItem
            className="text-destructive focus:text-destructive"
            onSelect={() => onDisconnectOpenVpn(row.clientName, row.nodeId)}
          >
            <Unplug size={14} /> Отключить все устройства клиента
          </DropdownMenuItem>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function parseTime(value?: string | null): number {
  return parseTimestamp(value)?.getTime() ?? 0
}

/** 0 — сервер не прислал время в секундах. */
function connectedSinceMs(ts?: number): number {
  if (!ts) return 0
  return ts > 1e12 ? ts : ts * 1000
}

// OpenVPN prints connected_since in the VPN server's local time, not UTC.
function parseOpenVpnConnectedSince(value?: string | null): number {
  if (!value) return 0
  const ms = Date.parse(value)
  return Number.isNaN(ms) ? 0 : ms
}

function formatHandshake(value?: string | null) {
  if (!value) return '—'
  return formatDateTime(value)
}

function pushWireGuardStyleRows(
  rows: MonitoringConnectionRow[],
  peers: WireGuardPeer[],
  options: {
    protocol: 'wireguard' | 'amneziawg2'
    keyPrefix: string
    isOnline: (peer: WireGuardPeer) => boolean
    rates?: Map<string, { rxBps: number | null; txBps: number | null }>
  },
) {
  for (const peer of peers) {
    const online = options.isOnline(peer)
    const key = `${options.keyPrefix}-${peer.active_node_id ?? peer.node_id ?? peer.ha?.sync_group_id ?? 'node'}-${peer.interface}-${peer.public_key}`
    const rate = options.rates?.get(key)
    rows.push({
      key,
      protocol: options.protocol,
      clientName: peer.client_name || '—',
      online,
      nodeId: peer.active_node_id ?? peer.node_id,
      nodeName: peer.active_node_name ?? peer.node_name,
      activeNodeName: peer.active_node_name ?? peer.node_name,
      haNodes: peer.ha_nodes,
      ha: peer.ha,
      ownerId: peer.owner_id ?? null,
      ownerName: peer.owner_username ?? null,
      address: getConnectionDisplayAddress(peer, 'endpoint'),
      geoLabel: getConnectionGeoLabel(peer),
      city: peer.city,
      isp: peer.isp,
      viaProxy: peer.via_proxy,
      proxyResolved: peer.proxy_resolved,
      vpnIp: peer.allowed_ips || '—',
      rx: peer.transfer_rx,
      tx: peer.transfer_tx,
      timeLabel: formatHandshake(peer.latest_handshake),
      sortTime: parseTime(peer.latest_handshake),
      // WG/AWG2 have no reliable session start in v1
      durationSec: null,
      rxBps: rate?.rxBps ?? null,
      txBps: rate?.txBps ?? null,
      interfaceName: peer.interface,
    })
  }
}

export function buildMonitoringConnectionRows(
  openvpnClients: OpenVpnClient[],
  wireguardPeers: WireGuardPeer[],
  options: {
    showOpenVpn: boolean
    showWireGuard: boolean
    isWireGuardOnline: (peer: WireGuardPeer) => boolean
    rates?: Map<string, { rxBps: number | null; txBps: number | null }>
    amneziawg2Peers?: WireGuardPeer[]
    showAmneziaWg2?: boolean
    isAwg2Online?: (peer: WireGuardPeer) => boolean
  },
): MonitoringConnectionRow[] {
  const rows: MonitoringConnectionRow[] = []
  const rates = options.rates

  if (options.showOpenVpn) {
    for (const client of openvpnClients) {
      const key = `ovpn-${client.active_node_id ?? client.node_id ?? client.ha?.sync_group_id ?? 'node'}-${client.common_name}-${client.real_address}`
      const rate = rates?.get(key)
      rows.push({
        key,
        protocol: 'openvpn',
        clientName: client.common_name,
        online: true,
        nodeName: client.active_node_name ?? client.node_name,
        activeNodeName: client.active_node_name ?? client.node_name,
        haNodes: client.ha_nodes,
        ha: client.ha,
        ownerId: client.owner_id ?? null,
        ownerName: client.owner_username ?? null,
        address: getConnectionDisplayAddress(client),
        geoLabel: getConnectionGeoLabel(client),
        city: client.city,
        isp: client.isp,
        viaProxy: client.via_proxy,
        proxyResolved: client.proxy_resolved,
        vpnIp: client.virtual_address,
        rx: client.bytes_received,
        tx: client.bytes_sent,
        timeLabel: connectedSinceMs(client.connected_since_ts)
          ? formatDateTime(connectedSinceMs(client.connected_since_ts))
          : client.connected_since,
        sortTime: connectedSinceMs(client.connected_since_ts) || parseOpenVpnConnectedSince(client.connected_since),
        durationSec: sessionDurationSeconds(client.connected_since_ts, client.connected_since),
        rxBps: rate?.rxBps ?? null,
        txBps: rate?.txBps ?? null,
        profile: client.profile ?? null,
        clientId: client.client_id ?? null,
        peerId: client.peer_id ?? null,
        cipher: client.cipher ?? null,
        nodeId: client.active_node_id ?? client.node_id ?? null,
      })
    }
  }

  if (options.showWireGuard) {
    pushWireGuardStyleRows(rows, wireguardPeers, {
      protocol: 'wireguard',
      keyPrefix: 'wg',
      isOnline: options.isWireGuardOnline,
      rates,
    })
  }

  if (options.showAmneziaWg2 && options.amneziawg2Peers) {
    pushWireGuardStyleRows(rows, options.amneziawg2Peers, {
      protocol: 'amneziawg2',
      keyPrefix: 'awg2',
      isOnline: options.isAwg2Online ?? options.isWireGuardOnline,
      rates,
    })
  }

  return rows
}

type AddressBlockProps = {
  address: string
  geoLabel: string | null
  viaProxy?: boolean
  proxyResolved?: boolean
}

function AddressBlock({
  address,
  geoLabel,
  viaProxy,
  proxyResolved,
}: AddressBlockProps) {
  return (
    <div className="min-w-0">
      <div
        className={cn(
          'flex flex-wrap items-center gap-1.5 font-mono leading-snug text-foreground',
          'text-sm',
        )}
      >
        <span>{address}</span>
        {viaProxy && (
          <Badge
            variant="outline"
            className="font-sans font-normal text-[10px] text-muted-foreground"
            title={
              proxyResolved
                ? 'Сессия через прокси-узел; показан домашний IP клиента'
                : 'Сессия через прокси-узел; домашний IP не восстановлен'
            }
          >
            {proxyResolved ? 'через прокси' : 'через прокси · IP не восстановлен'}
          </Badge>
        )}
      </div>
      {geoLabel && (
        <div
          className={cn(
            'mt-1 inline-flex items-start gap-1.5 leading-snug text-foreground/75',
            'text-xs',
          )}
        >
          <MapPin size={13} className="mt-0.5 shrink-0 opacity-80" />
          <span>{geoLabel}</span>
        </div>
      )}
    </div>
  )
}

function trafficHref(row: MonitoringConnectionRow) {
  const params = new URLSearchParams({ tab: 'traffic', client: row.clientName, protocol: row.protocol })
  if (row.nodeId != null) params.set('node', String(row.nodeId))
  return '/monitoring?' + params
}

function NodeCell({ row }: { row: MonitoringConnectionRow }) {
  const nodeLabel = row.activeNodeName || row.nodeName || '—'
  const haTitle =
    row.haNodes && row.haNodes.length
      ? row.haNodes.map((n) => `${n.node_name}${n.online ? '' : ' (офлайн)'}`).join(', ')
      : row.ha
        ? haBadgeTitle(row.ha)
        : undefined

  if (row.ha) {
    return (
      <div className="space-y-1">
        <div className="text-sm">{nodeLabel}</div>
        <Badge variant="outline" className="gap-1 text-xs" title={haTitle}>
          {formatHaBadgeLabel(row.ha)}
        </Badge>
      </div>
    )
  }
  return <NodeScopeBadge nodeName={row.nodeName} />
}

type MonitoringConnectionsListProps = {
  rows: MonitoringConnectionRow[]
  showNodeColumn: boolean
  sortKey?: SortKey
  sortDir?: SortDir
  onSortChange?: (key: SortKey, dir: SortDir) => void
  onDisconnectOpenVpn?: (clientName: string, nodeId?: number | null) => void
  onDisconnectDevice?: (target: DeviceDisconnectTarget, blockMinutes?: number) => void
}

function ConnectionCard({
  row,
  showNodeColumn,
  onDisconnectOpenVpn,
  onDisconnectDevice,
}: {
  row: MonitoringConnectionRow
  showNodeColumn: boolean
  onDisconnectOpenVpn?: (clientName: string, nodeId?: number | null) => void
  onDisconnectDevice?: (target: DeviceDisconnectTarget, blockMinutes?: number) => void
}) {
  return (
    <div
      className={cn(
        'rounded-xl border p-4 sm:p-5',
        row.online ? 'border-border/80 bg-card' : 'border-dashed bg-muted/20 opacity-90',
      )}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1">
          <div className="flex items-center gap-1">
            <Link to={trafficHref(row)} state={{ fromMonitoring: true }}
            className="block break-words text-base font-semibold text-primary [overflow-wrap:anywhere] hover:underline"
          >
            {row.clientName}
          </Link>
            <ConnectionDiagnosis name={row.clientName} nodeId={row.nodeId} protocol={row.protocol} />
          </div>
          <p className="font-mono text-sm text-muted-foreground">{row.vpnIp}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {showNodeColumn && <NodeCell row={row} />}
          <ProtocolBadge protocol={row.protocol} />
          <Badge variant={row.online ? 'success' : 'secondary'} className="text-xs">
            {row.online ? 'Онлайн' : 'Офлайн'}
          </Badge>
        </div>
      </div>

      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <p className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Адрес</p>
          <AddressBlock
            address={row.address}
            geoLabel={row.geoLabel}
            viaProxy={row.viaProxy}
            proxyResolved={row.proxyResolved}
          />
        </div>
        <div>
          <p className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Трафик</p>
          <p className="font-mono text-sm">
            <span className="inline-flex items-center gap-1">
              <ArrowDownToLine size={13} className="text-primary" aria-label={TRAFFIC_DOWN} />
              {formatBytes(row.tx)}
            </span>
            <span className="mx-2 text-muted-foreground">/</span>
            <span className="inline-flex items-center gap-1">
              <ArrowUpFromLine size={13} className="text-amber-500" aria-label={TRAFFIC_UP} />
              {formatBytes(row.rx)}
            </span>
          </p>
          <p className="mt-1 font-mono text-xs text-muted-foreground">
            ↓ {formatBitrate(row.txBps, { pending: row.ratePending })} · ↑{' '}
            {formatBitrate(row.rxBps, { pending: row.ratePending })}
          </p>
        </div>
        <div>
          <p className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">
            {row.protocol === 'openvpn' ? COL_CONNECTED_SINCE : COL_HANDSHAKE}
          </p>
          <p className="inline-flex items-start gap-1.5 text-sm text-muted-foreground">
            <Clock size={14} className="mt-0.5 shrink-0" />
            <span>{row.timeLabel}</span>
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            Длительность: {formatDurationShort(row.durationSec)}
          </p>
        </div>
      </div>
      {row.protocol === 'openvpn' && (onDisconnectDevice || onDisconnectOpenVpn) && (
        <div className="mt-3 flex flex-wrap gap-2">
          {row.clientId && row.profile && onDisconnectDevice && (
            <DeviceDisconnectMenu
              target={{
                profile: row.profile,
                clientId: row.clientId,
                nodeId: row.nodeId,
                clientName: row.clientName,
                address: row.address,
              }}
              onDisconnect={onDisconnectDevice}
              labeled
            />
          )}
          {onDisconnectOpenVpn && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-auto min-h-9 whitespace-normal gap-1.5 text-destructive max-md:min-h-[44px]"
              onClick={() => onDisconnectOpenVpn(row.clientName, row.nodeId)}
            >
              <Unplug size={14} />
              Отключить все устройства клиента
            </Button>
          )}
        </div>
      )}
    </div>
  )
}

function SortHeader({
  label,
  sortKey,
  active,
  dir,
  onSort,
  className,
}: {
  label: string
  sortKey: SortKey
  active: boolean
  dir: SortDir
  onSort: (key: SortKey) => void
  className?: string
}) {
  return (
    <button
      type="button"
      onClick={() => onSort(sortKey)}
      className={cn(
        'inline-flex w-full items-center gap-1 transition-colors hover:text-foreground',
        active ? 'text-foreground' : 'text-muted-foreground',
        className,
      )}
    >
      {label}
      {active && (dir === 'asc' ? <ArrowUp size={12} /> : <ArrowDown size={12} />)}
    </button>
  )
}

export default function MonitoringConnectionsList({
  rows,
  showNodeColumn,
  sortKey: controlledSortKey,
  sortDir: controlledSortDir,
  onSortChange,
  onDisconnectOpenVpn,
  onDisconnectDevice,
}: MonitoringConnectionsListProps) {
  const [localSortKey, setLocalSortKey] = useState<SortKey>('traffic')
  const [localSortDir, setLocalSortDir] = useState<SortDir>('desc')
  const [visible, setVisible] = useState(PAGE_SIZE)

  const sortKey = controlledSortKey ?? localSortKey
  const sortDir = controlledSortDir ?? localSortDir

  const handleSort = (key: SortKey) => {
    let nextDir: SortDir = key === 'client' ? 'asc' : 'desc'
    if (key === sortKey) {
      nextDir = sortDir === 'asc' ? 'desc' : 'asc'
    }
    if (onSortChange) {
      onSortChange(key, nextDir)
    } else {
      setLocalSortKey(key)
      setLocalSortDir(nextDir)
    }
    setVisible(PAGE_SIZE)
  }

  const sortedRows = useMemo(() => {
    const factor = sortDir === 'asc' ? 1 : -1
    return [...rows].sort((a, b) => {
      let cmp = 0
      if (sortKey === 'client') cmp = a.clientName.localeCompare(b.clientName)
      else if (sortKey === 'traffic') cmp = a.rx + a.tx - (b.rx + b.tx)
      else if (sortKey === 'rate') {
        const aRate = (a.rxBps ?? -1) + (a.txBps ?? -1)
        const bRate = (b.rxBps ?? -1) + (b.txBps ?? -1)
        cmp = aRate - bRate
      } else if (sortKey === 'duration') {
        cmp = (a.durationSec ?? -1) - (b.durationSec ?? -1)
      } else cmp = a.sortTime - b.sortTime
      if (cmp === 0) cmp = a.clientName.localeCompare(b.clientName)
      return cmp * factor
    })
  }, [rows, sortKey, sortDir])

  const visibleRows = sortedRows.slice(0, visible)
  const hasMore = visibleRows.length < sortedRows.length
  const ariaSort = (key: SortKey): 'ascending' | 'descending' | undefined =>
    sortKey === key ? (sortDir === 'asc' ? 'ascending' : 'descending') : undefined

  if (rows.length === 0) {
    return (
      <EmptyState
        icon={Clock}
        title="Нет записей"
        description="Измените фильтр или дождитесь подключений клиентов"
        className="py-8"
      />
    )
  }

  return (
    <>
      {!onSortChange && (
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground lg:hidden">
          <span>
            Показано {visibleRows.length} из {sortedRows.length}
          </span>
          <div className="flex flex-wrap gap-1">
            {(['traffic', 'rate', 'duration', 'time', 'client'] as SortKey[]).map((key) => (
              <button
                key={key}
                type="button"
                onClick={() => handleSort(key)}
                className={cn(
                  'inline-flex min-h-[44px] items-center gap-1 rounded-md border px-2 py-1 transition-colors',
                  sortKey === key ? 'border-primary/40 bg-primary/5 text-foreground' : 'hover:text-foreground',
                )}
              >
                {NOC_SORT_LABELS[key]}
                {sortKey === key &&
                  (sortDir === 'asc' ? <ArrowUp size={11} /> : <ArrowDown size={11} />)}
              </button>
            ))}
          </div>
        </div>
      )}

      <ResponsiveDataView
        mobile={visibleRows.map((row) => (
          <ConnectionCard
            key={row.key}
            row={row}
            showNodeColumn={showNodeColumn}
            onDisconnectOpenVpn={onDisconnectOpenVpn}
            onDisconnectDevice={onDisconnectDevice}
          />
        ))}
        desktop={
          <Table
            className="watch-rows w-full min-w-[1080px] table-fixed"
            containerClassName="max-h-[70vh] overflow-auto rounded-xl border"
            caption="Активные VPN-подключения"
          >
            <TableHeader className="sticky top-0 z-10 bg-card">
              <TableRow className="hover:bg-transparent">
                <TableHead className="w-[110px] text-xs uppercase tracking-wide">Протокол</TableHead>

                <TableHead className="w-[145px] xl:w-[165px]" aria-sort={ariaSort('client')}>
                  <SortHeader label={NOC_SORT_LABELS.client} sortKey="client" active={sortKey === 'client'} dir={sortDir} onSort={handleSort} />
                </TableHead>
                <TableHead className="w-[169px]">Адрес / локация</TableHead>
                <TableHead className="w-[111px]">{COL_VPN_IP}</TableHead>
                <TableHead className="w-[120px] text-right" aria-sort={ariaSort('traffic')}>
                  <SortHeader label={NOC_SORT_LABELS.traffic} sortKey="traffic" active={sortKey === 'traffic'} dir={sortDir} onSort={handleSort} className="justify-end" />
                </TableHead>
                <TableHead className="w-[110px] text-right" aria-sort={ariaSort('rate')}>
                  <SortHeader label={NOC_SORT_LABELS.rate} sortKey="rate" active={sortKey === 'rate'} dir={sortDir} onSort={handleSort} className="justify-end" />
                </TableHead>
                <TableHead className="w-[121px]" aria-sort={ariaSort('duration')}>
                  <SortHeader label={NOC_SORT_LABELS.duration} sortKey="duration" active={sortKey === 'duration'} dir={sortDir} onSort={handleSort} />
                </TableHead>
                <TableHead className="w-[120px]" aria-sort={ariaSort('time')}>
                  <SortHeader label="Активность" sortKey="time" active={sortKey === 'time'} dir={sortDir} onSort={handleSort} />
                </TableHead>
                <TableHead className="w-[52px]"><span className="sr-only">Действия</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {visibleRows.map((row) => (
                <TableRow
                  key={row.key}
                  className={cn(
                    'align-top',
                    row.online && row.protocol === 'wireguard' && 'monitoring-row-wg',
                    row.online && row.protocol === 'amneziawg2' && 'monitoring-row-awg2',
                  )}
                >
                  <TableCell>
                    <div className="flex flex-col gap-1.5">
                      <ProtocolBadge protocol={row.protocol} />
                      <Badge variant={row.online ? 'success' : 'secondary'} className="w-fit text-xs">
                        {row.online ? 'Онлайн' : 'Офлайн'}
                      </Badge>
                    </div>
                  </TableCell>

                  <TableCell>
                    <div className="min-w-0 space-y-1">
                      <div className="flex items-center gap-1">
            <Link to={trafficHref(row)} state={{ fromMonitoring: true }}
                        className="block truncate text-sm font-semibold text-primary hover:underline lg:whitespace-normal lg:overflow-visible lg:break-words"
                        title={row.clientName}
                      >
                        {row.clientName}
                      </Link>
            <ConnectionDiagnosis name={row.clientName} nodeId={row.nodeId} protocol={row.protocol} />
          </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {showNodeColumn && <NodeCell row={row}/>}
                        {row.interfaceName && (
                          <span className="font-mono text-xs text-muted-foreground">{row.interfaceName}</span>
                        )}
                        {row.cipher && (
                          <Badge
                            variant={isAeadCipher(row.cipher) ? 'secondary' : 'destructive'}
                            className="w-fit font-mono text-[10px]"
                            title={isAeadCipher(row.cipher) ? row.cipher : `${row.cipher} — не AEAD`}
                          >
                            {row.cipher}
                          </Badge>
                        )}
                      </div>
                      {(row.clientId || row.peerId) && (
                        <p className="font-mono text-[11px] text-muted-foreground">
                          {row.clientId ? `ID клиента ${row.clientId}` : ''}
                          {row.clientId && row.peerId ? ' · ' : ''}
                          {row.peerId ? `пир ${row.peerId}` : ''}
                        </p>
                      )}
                    </div>
                  </TableCell>
                  <TableCell>
                    <AddressBlock
                      address={row.address}
                      geoLabel={row.geoLabel}
                      viaProxy={row.viaProxy}
                      proxyResolved={row.proxyResolved}
                    />
                  </TableCell>
                  <TableCell className="font-mono text-sm">{row.vpnIp}</TableCell>
                  <TableCell className="text-right font-mono text-sm tabular-nums">
                    <div className="flex items-center justify-end gap-1">
                      <ArrowDownToLine size={13} className="text-primary" aria-label={TRAFFIC_DOWN} />
                      {formatBytes(row.tx)}
                    </div>
                    <div className="mt-0.5 flex items-center justify-end gap-1">
                      <ArrowUpFromLine size={13} className="text-amber-500" aria-label={TRAFFIC_UP} />
                      {formatBytes(row.rx)}
                    </div>
                  </TableCell>
                  <TableCell className="text-right font-mono text-sm tabular-nums">
                    <div>↓ {formatBitrate(row.txBps, { pending: row.ratePending })}</div>
                    <div className="mt-0.5">↑ {formatBitrate(row.rxBps, { pending: row.ratePending })}</div>
                  </TableCell>
                  <TableCell className="text-sm tabular-nums">{formatDurationShort(row.durationSec)}</TableCell>
                  <TableCell className="text-sm text-muted-foreground">
                    <span className="inline-flex items-start gap-1.5">
                      <Clock size={14} className="mt-0.5 shrink-0" />
                      <span className="leading-snug">{row.timeLabel}</span>
                    </span>
                  </TableCell>
                  <TableCell>
                    <ConnectionRowActions
                      row={row}
                      onDisconnectOpenVpn={onDisconnectOpenVpn}
                      onDisconnectDevice={onDisconnectDevice}
                    />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        }
        mobileClassName="space-y-3"
      />

      {hasMore && (
        <div className="mt-4 flex items-center justify-center gap-3">
          <span className="text-xs text-muted-foreground">
            Показано {visibleRows.length} из {sortedRows.length}
          </span>
          <Button variant="outline" size="sm" onClick={() => setVisible((v) => v + PAGE_SIZE)}>
            Показать ещё {Math.min(PAGE_SIZE, sortedRows.length - visibleRows.length)}
          </Button>
        </div>
      )}
    </>
  )
}
