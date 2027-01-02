import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Check,
  Copy,
  Globe,
  GitCompare,
  Loader2,
  MoreHorizontal,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Wand2,
} from 'lucide-react'
import {
  ApiError,
  applyNodeSyncGroupSharedDomain,
  createNodeSyncGroup,
  deleteNodeSyncGroup,
  getNodeSyncGroups,
  retryNodeSyncGroupSettings,
  setupNodeSyncGroup,
  updateNodeSyncGroup,
  verifyNodeSyncGroup,
} from '@/api/client'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import ResponsiveDataView from '@/components/shared/ResponsiveDataView'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import DocsLink from '@/components/shared/DocsLink'
import { copyText } from '@/lib/clipboard'
import { formatDateTime } from '@/lib/datetime'
import { DOCS } from '@/lib/docsUrls'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useNotifications } from '@/context/NotificationContext'
import { HA_PRIMARY, HA_PUSH_FULL, HA_REPLICA, nodeStatusRu } from '@/lib/uiLabels'
import { protocolLabel } from '@/lib/vpnTypes'
import HaSyncResultDialog from '@/components/nodes/HaSyncResultDialog'
import HaVerifyResultDialog from '@/components/nodes/HaVerifyResultDialog'
import { effectiveHaWireguardDomain, formatHaSharedDomains } from '@/lib/haBadgeLabel'
import { sameSyncGroups } from '@/lib/nodeHa'
import { sharedDomainError } from './nodeHelpers'
import { cn } from '@/lib/utils'
import { isHaSyncTaskFailed, parseHaSyncTaskResult, type HaSyncResultView } from '@/lib/haSyncSummary'
import { parseHaVerifyResult, type HaVerifyResultView } from '@/lib/haVerifySummary'
import { useBackgroundTaskPoll } from '@/hooks/useBackgroundTaskPoll'
import type { BackgroundTask, HaSyncMode, Node, NodeSyncGroup, NodeSyncVerifyResult, SyncStatus } from '@/types'

type NodeSyncGroupSectionProps = {
  onAddNode?: (resume: () => void) => void
  nodes: Node[]
  initialGroups?: NodeSyncGroup[]
  groupsLoaded?: boolean
  groupsError?: string | null
  onGroupsChanged?: (groups: NodeSyncGroup[]) => void
  onRetryGroups?: () => void | Promise<void>
}

const AUTO_SYNC_POLL_MS = 30_000

/** Target auto-sync scope (roadmap §3). */
const AUTO_SYNC_OPERATIONS = [
  `Создание / удаление VPN-клиентов (копия конфигов ${protocolLabel('wireguard')} + профилей и PKI OpenVPN с основного; shadow VpnConfig в режиме auto)`,
  `Продление сертификата, блокировки (временные/постоянные), разблокировка, лимиты трафика, срок ${protocolLabel('wireguard')}`,
  'Отключение OpenVPN, метаданные клиента (описание, владелец)',
  'Массовая блокировка / продление / разблокировка, импорт CSV',
  'Файлы конфигурации AntiZapret: настройки (списки), редактор, файлы маршрутизации + doall',
  'Настройки setup (PUT antizapret-settings) и применение маршрутизации',
  'CIDR-провайдеры: правки файлов, сборка и развёртывание на реплику',
  'Политика узла по умолчанию (редактирование только на основном узле)',
] as const

function formatTimestamp(value?: string | null): string {
  return formatDateTime(value, undefined, '')
}

type ReadinessBadge = { label: string; variant: 'default' | 'secondary' | 'destructive' | 'outline' }

function verifyBadge(group: NodeSyncGroup): ReadinessBadge {
  if (group.ready === true) return { label: 'Verify: готово', variant: 'default' }
  if (group.ready === false) return { label: 'Verify: расхождения', variant: 'destructive' }
  return { label: 'Verify: не проверено', variant: 'outline' }
}

function replicationBadge(group: NodeSyncGroup): ReadinessBadge {
  if (group.sync_status === 'pending') return { label: 'Репликация…', variant: 'secondary' }
  if (group.awaiting_first_sync) return { label: 'Сначала синхронизируйте', variant: 'outline' }
  if (group.sync_status === 'failed') return { label: 'Репликация: ошибка', variant: 'destructive' }
  if (group.sync_status === 'drift') return { label: 'Репликация: есть расхождения', variant: 'destructive' }
  if (group.sync_status === 'synced') return { label: 'Репликация: OK', variant: 'default' }
  return { label: 'Репликация: —', variant: 'outline' }
}

function SyncGroupStatusBlock({ group, onOpenVerifyReport }: { group: NodeSyncGroup; onOpenVerifyReport: () => void }) {
  const verify = verifyBadge(group)
  const replication = replicationBadge(group)

  return (
    <div>
      <div className="flex flex-wrap gap-1">
        <Badge variant={verify.variant}>{verify.label}</Badge>
        <Badge variant={replication.variant}>{replication.label}</Badge>
      </div>
      {(group.warnings ?? []).map((item) => (
        <p key={item} className="mt-1 text-xs text-amber-600 dark:text-amber-400">
          {item}
        </p>
      ))}
      {formatTimestamp(group.last_sync_at) ? (
        <p className="mt-1 text-xs text-muted-foreground">Синхронизация: {formatTimestamp(group.last_sync_at)}</p>
      ) : null}
      {formatTimestamp(group.last_verify_at) ? (
        <p className="text-xs text-muted-foreground">Проверка: {formatTimestamp(group.last_verify_at)}</p>
      ) : null}
      {group.last_verify_result ? (
        <button type="button" onClick={onOpenVerifyReport} className="mt-1 text-xs text-primary hover:underline">
          Отчёт проверки
        </button>
      ) : null}
      {group.last_sync_error ? <p className="mt-1 text-xs text-destructive">{group.last_sync_error}</p> : null}
    </div>
  )
}

function HaDomainsList({ group, className }: { group: NodeSyncGroup; className?: string }) {
  const ovpn = group.shared_domain.trim()
  const wg = effectiveHaWireguardDomain(group)
  if (ovpn === wg) return <div className={className}>{ovpn}</div>
  return (
    <div className={cn('space-y-0.5', className)}>
      <div>
        <span className="text-xs text-muted-foreground">{protocolLabel('openvpn')}: </span>
        {ovpn}
      </div>
      <div>
        <span className="text-xs text-muted-foreground">{protocolLabel('wireguard')}: </span>
        {wg}
      </div>
    </div>
  )
}

type SyncGroupActionsProps = {
  group: NodeSyncGroup
  actionLoading: number | null
  locked: boolean
  compact?: boolean
  onSetup: () => void
  onDomain: () => void
  onVerify: () => void
  onEdit: () => void
  onDelete: () => void
}

function SyncGroupActions({
  group,
  actionLoading,
  locked,
  compact = false,
  onSetup,
  onDomain,
  onVerify,
  onEdit,
  onDelete,
}: SyncGroupActionsProps) {
  const actionBusy = actionLoading === group.id
  const otherBusy = locked && !actionBusy
  const syncBusy = actionBusy || group.sync_status === 'pending' || otherBusy
  const actBusy = actionBusy || otherBusy

  if (compact) {
    return (
      <div className="flex flex-wrap gap-1">
        <Button
          size="sm"
          disabled={syncBusy}
          onClick={onSetup}
          title="Домен → полная копия на реплику → проверка (полный цикл)"
        >
          {actionBusy ? <Loader2 size={14} className="animate-spin" /> : <Wand2 size={14} />}
          Синхронизировать
        </Button>
        <Button variant="outline" size="sm" disabled={actBusy} onClick={onVerify}>
          <ShieldCheck size={14} />
          Проверить
        </Button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="sm" disabled={actBusy}>
              <MoreHorizontal size={14} />
              Ещё
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-48">
            <DropdownMenuItem disabled={syncBusy || group.awaiting_first_sync} onClick={onDomain}>
              <Globe size={14} />
              Домен
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem disabled={actBusy} onClick={onEdit}>
              Изменить
            </DropdownMenuItem>
            <DropdownMenuItem className="text-destructive focus:text-destructive" disabled={actBusy} onClick={onDelete}>
              <Trash2 size={14} />
              Расформировать
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    )
  }

  return (
    <div className="flex flex-wrap justify-end gap-1">
      <Button
        size="sm"
        disabled={syncBusy}
        onClick={onSetup}
        title="Домен → полная копия на реплику → проверка (полный цикл)"
      >
        {actionBusy ? <Loader2 size={14} className="animate-spin" /> : <Wand2 size={14} />}
        Синхронизировать
      </Button>
      <Button
        variant="outline"
        size="sm"
        disabled={syncBusy || group.awaiting_first_sync}
        onClick={onDomain}
        title={
          group.awaiting_first_sync
            ? 'Домен запишет первая полная синхронизация'
            : 'Записать домен группы на все узлы и пересоздать профили'
        }
      >
        <Globe size={14} />
        Домен
      </Button>
      <Button
        variant="outline"
        size="sm"
        disabled={actBusy}
        onClick={onVerify}
        title="Только проверить расхождения между основным узлом и репликой (без изменений)"
      >
        <ShieldCheck size={14} />
        Проверить
      </Button>
      <Button variant="ghost" size="sm" disabled={actBusy} onClick={onEdit}>
        Изменить
      </Button>
      <Button variant="ghost" size="sm" disabled={actBusy} onClick={onDelete}>
        <Trash2 size={14} />
      </Button>
    </div>
  )
}

function SyncGroupCard({
  group,
  actionLoading,
  locked,
  onDns,
  onOpenVerifyReport,
  onSetup,
  onDomain,
  onVerify,
  onEdit,
  onDelete,
}: {
  group: NodeSyncGroup
  actionLoading: number | null
  locked: boolean
  onDns: () => void
  onOpenVerifyReport: () => void
  onSetup: () => void
  onDomain: () => void
  onVerify: () => void
  onEdit: () => void
  onDelete: () => void
}) {
  return (
    <Card className="p-4">
      <div className="font-medium">{group.name}</div>
      {group.sync_mode === 'manual_full' ? (
        <p className="mt-1 text-xs text-muted-foreground">
          После расформирования группы на реплике выполните Клиенты → Синхронизировать.
        </p>
      ) : group.sync_mode === 'auto' ? (
        <p className="mt-1 text-xs text-muted-foreground">
          Авто: правки с основного на реплику (см. режим синхронизации при редактировании).
        </p>
      ) : null}
      <dl className="mt-3 grid grid-cols-1 gap-2 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-xs text-muted-foreground">Домены</dt>
          <dd className="mt-0.5">
            <HaDomainsList group={group} />
            <button
              type="button"
              onClick={onDns}
              className="mt-1 inline-flex items-center gap-1 text-xs text-primary hover:underline"
            >
              <Globe size={12} />
              Настройка DNS
            </button>
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">{HA_PRIMARY}</dt>
          <dd className="mt-0.5">{group.primary_node_name ?? group.primary_node_id}</dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-xs text-muted-foreground">{HA_REPLICA}</dt>
          <dd className="mt-0.5">
            {(group.replica_node_names?.length ? group.replica_node_names : group.replica_node_ids).join(', ')}
          </dd>
        </div>
      </dl>
      <div className="mt-3">
        <SyncGroupStatusBlock group={group} onOpenVerifyReport={onOpenVerifyReport} />
      </div>
      <div className="mt-3">
        <SyncGroupActions
          group={group}
          actionLoading={actionLoading}
          locked={locked}
          compact
          onSetup={onSetup}
          onDomain={onDomain}
          onVerify={onVerify}
          onEdit={onEdit}
          onDelete={onDelete}
        />
      </div>
    </Card>
  )
}

/** Что остаётся после расформирования группы или исключения реплики. */
function DetachedNodeNotes() {
  return (
    <ul className="list-disc space-y-0.5 pl-5">
      <li>
        Удаление и блокировка клиента на одном узле больше не действуют на другом: старый профиль продолжит там
        работать.
      </li>
      <li>Уберите A-запись отделённого узла из DNS, иначе клиенты будут попадать и на него.</li>
    </ul>
  )
}

function AutoSyncModeDescription() {
  const [expanded, setExpanded] = useState(false)

  if (!expanded) {
    return (
      <p className="text-xs text-muted-foreground">
        Правки на основном узле автоматически реплицируются на реплику (клиенты, конфиги, маршрутизация, CIDR).{' '}
        <button
          type="button"
          className="text-primary underline-offset-2 hover:underline"
          onClick={() => setExpanded(true)}
        >
          Подробнее
        </button>
      </p>
    )
  }

  return (
    <SettingsAlert variant="info" className="p-3">
      <p className="font-medium">Авто: операции на основном узле автоматически реплицируются на реплику.</p>
      <ul className="mt-2 list-disc space-y-0.5 pl-5 text-sm">
        {AUTO_SYNC_OPERATIONS.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
      <p className="mt-2 text-xs text-muted-foreground">
        Не синхронизируются: warper-include-ips.txt (локально на узле; это AZ-WARP, не флаги ANTIZAPRET_WARP / VPN_WARP
        из «Конфиг AntiZapret» — они синхронизируются).
        {HA_PUSH_FULL} — первичное выравнивание и восстановление после рассинхрона.
      </p>
      <button
        type="button"
        className="mt-2 text-xs text-primary underline-offset-2 hover:underline"
        onClick={() => setExpanded(false)}
      >
        Свернуть
      </button>
    </SettingsAlert>
  )
}

export default function NodeSyncGroupSection({
  nodes,
  onAddNode,
  initialGroups,
  groupsLoaded = false,
  groupsError,
  onGroupsChanged,
  onRetryGroups,
}: NodeSyncGroupSectionProps) {
  const { success, error: notifyError, warning: notifyWarning } = useNotifications()
  const { task, polling, startPoll } = useBackgroundTaskPoll()
  const [groups, setGroups] = useState<NodeSyncGroup[]>(() => initialGroups ?? [])
  const groupsRef = useRef<NodeSyncGroup[]>(initialGroups ?? [])
  useEffect(() => {
    groupsRef.current = groups
  }, [groups])
  const [loading, setLoading] = useState(() => !(groupsLoaded && initialGroups !== undefined))
  const [refreshing, setRefreshing] = useState(false)
  const [step, setStep] = useState(0)

  const [dialogOpen, setDialogOpen] = useState(false)
  const [editing, setEditing] = useState<NodeSyncGroup | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [verifyDialogView, setVerifyDialogView] = useState<HaVerifyResultView | null>(null)
  const [verifyDialogOpen, setVerifyDialogOpen] = useState(false)
  const [verifyDialogGroup, setVerifyDialogGroup] = useState<NodeSyncGroup | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<NodeSyncGroup | null>(null)
  const [setupTarget, setSetupTarget] = useState<NodeSyncGroup | null>(null)
  const [domainApplyTarget, setDomainApplyTarget] = useState<NodeSyncGroup | null>(null)
  const [setupStage, setSetupStage] = useState<string | null>(null)
  const [dnsTarget, setDnsTarget] = useState<NodeSyncGroup | null>(null)
  const [copiedHost, setCopiedHost] = useState<string | null>(null)
  const [actionLoading, setActionLoading] = useState<number | null>(null)
  const [syncResult, setSyncResult] = useState<HaSyncResultView | null>(null)
  const [syncResultOpen, setSyncResultOpen] = useState(false)

  const [name, setName] = useState('')
  const [sharedDomain, setSharedDomain] = useState('')
  const [sharedDomainWireguard, setSharedDomainWireguard] = useState('')
  const [primaryId, setPrimaryId] = useState<string>('')
  const [replicaIds, setReplicaIds] = useState<number[]>([])
  const [syncMode, setSyncMode] = useState<HaSyncMode>('manual_full')
  const [autoSetup, setAutoSetup] = useState(true)

  const onlineNodes = useMemo(
    () => nodes.filter((n) => n.status === 'online' && (n.node_kind || 'vpn') !== 'proxy'),
    [nodes],
  )
  const editingPrimaryNode = editing ? (nodes.find((node) => node.id === editing.primary_node_id) ?? null) : null
  const available = (node: Node, group: NodeSyncGroup | null) =>
    !groups.some((g) => g.id !== group?.id && (g.primary_node_id === node.id || g.replica_node_ids.includes(node.id)))
  const free = onlineNodes.filter((n) => available(n, null))
  const firstFree = free[0]?.id
  useEffect(() => {
    if (dialogOpen && !editing && !primaryId && firstFree) setPrimaryId(String(firstFree))
  }, [dialogOpen, editing, primaryId, firstFree])
  const primaryOptions = useMemo(() => {
    const list = [...onlineNodes]
    if (
      editingPrimaryNode &&
      String(editingPrimaryNode.id) === primaryId &&
      !list.some((node) => node.id === editingPrimaryNode.id)
    ) {
      list.unshift(editingPrimaryNode)
    }
    return list
  }, [editingPrimaryNode, onlineNodes, primaryId])
  const replicaOptions = useMemo(() => {
    const list = onlineNodes.filter((node) => String(node.id) !== primaryId)
    if (!editing) return list
    for (const id of editing.replica_node_ids) {
      if (!replicaIds.includes(id) || list.some((node) => node.id === id)) continue
      const current = nodes.find((node) => node.id === id)
      if (current) list.push(current)
    }
    return list
  }, [editing, nodes, onlineNodes, primaryId, replicaIds])
  const nodeOptionLabel = (node: Node) =>
    node.status === 'online' ? node.name : `${node.name} (${nodeStatusRu(node.status)})`
  const actionsLocked = actionLoading !== null || polling || groups.some((group) => group.sync_status === 'pending')
  const openvpnDomainError = sharedDomainError(sharedDomain, editing?.shared_domain)
  const wireguardDomainError = sharedDomainWireguard.trim()
    ? sharedDomainError(sharedDomainWireguard, editing ? effectiveHaWireguardDomain(editing) : null)
    : null
  const domainInvalid = Boolean(openvpnDomainError || wireguardDomainError)
  const prevSyncStatusRef = useRef<Map<number, SyncStatus>>(new Map())
  const notifiedReplicationRef = useRef<Set<string>>(new Set())
  const resumedTaskIdsRef = useRef<Set<string>>(new Set())
  const seededFromContextRef = useRef(false)

  const clearGroupReplicationNotices = (groupId: number) => {
    for (const key of notifiedReplicationRef.current) {
      if (key.startsWith(`warn:${groupId}:`) || key.startsWith(`failed:${groupId}:`)) {
        notifiedReplicationRef.current.delete(key)
      }
    }
  }

  const reportReplicationIssues = useCallback(
    (nextGroups: NodeSyncGroup[]) => {
      for (const group of nextGroups) {
        if (group.sync_mode !== 'auto') continue

        for (const item of group.warnings ?? []) {
          const key = `warn:${group.id}:${item}`
          if (notifiedReplicationRef.current.has(key)) continue
          notifyWarning(`«${group.name}»: ${item}`)
          notifiedReplicationRef.current.add(key)
        }

        const prevStatus = prevSyncStatusRef.current.get(group.id)
        const hasProblem = group.sync_status === 'failed' || group.sync_status === 'drift'
        const becameFailed = hasProblem && prevStatus !== undefined && prevStatus !== group.sync_status
        const errorText = group.last_sync_error?.trim()

        if (becameFailed && errorText) {
          const key = `failed:${group.id}:${errorText}`
          if (!notifiedReplicationRef.current.has(key)) {
            notifyWarning(`Репликация «${group.name}»: ${errorText}`)
            notifiedReplicationRef.current.add(key)
          }
        }

        if (group.sync_status === 'synced') {
          clearGroupReplicationNotices(group.id)
        }

        prevSyncStatusRef.current.set(group.id, group.sync_status)
      }
    },
    [notifyWarning],
  )

  const fetchGroups = useCallback(async () => getNodeSyncGroups(), [])

  const applyGroups = useCallback(
    (nextGroups: NodeSyncGroup[]) => {
      reportReplicationIssues(nextGroups)
      setGroups(nextGroups)
      onGroupsChanged?.(nextGroups)
    },
    [onGroupsChanged, reportReplicationIssues],
  )

  const load = useCallback(async () => {
    setRefreshing(true)
    try {
      applyGroups(await fetchGroups())
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки групп синхронизации')
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [applyGroups, fetchGroups, notifyError])

  const retryGroups = useCallback(async () => {
    if (!onRetryGroups) {
      await load()
      return
    }
    setRefreshing(true)
    try {
      await onRetryGroups()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки групп синхронизации')
    } finally {
      setRefreshing(false)
    }
  }, [load, notifyError, onRetryGroups])

  const pollAutoGroups = useCallback(async () => {
    try {
      const nextGroups = await fetchGroups()
      if (sameSyncGroups(groupsRef.current, nextGroups)) return
      applyGroups(nextGroups)
    } catch {
      // Background poll: errors surface on next manual refresh.
    }
  }, [applyGroups, fetchGroups])

  useEffect(() => {
    if (groupsError) {
      setLoading(false)
      return
    }
    if (nodes.length < 2) {
      setLoading(false)
      seededFromContextRef.current = false
      return
    }

    if (groupsLoaded && initialGroups !== undefined) {
      seededFromContextRef.current = true
      reportReplicationIssues(initialGroups)
      setGroups(initialGroups)
      setLoading(false)
      return
    }

    if (seededFromContextRef.current || !groupsLoaded) return

    seededFromContextRef.current = true
    void load()
  }, [groupsError, groupsLoaded, initialGroups, load, nodes.length, reportReplicationIssues])

  useIntervalWhenVisible(
    () => {
      void pollAutoGroups()
    },
    AUTO_SYNC_POLL_MS,
    {
      enabled: nodes.length >= 2,
      onBecomeVisible: () => {
        void pollAutoGroups()
      },
    },
  )

  const openCreate = () => {
    setEditing(null)
    setName('')
    setSharedDomain('')
    setSharedDomainWireguard('')
    setPrimaryId(free[0] ? String(free[0].id) : '')
    setReplicaIds([])
    setSyncMode('manual_full')
    setAutoSetup(true)
    setStep(0)
    setDialogOpen(true)
  }

  const openEdit = (group: NodeSyncGroup) => {
    setEditing(group)
    setName(group.name)
    setSharedDomain(group.shared_domain)
    setSharedDomainWireguard((group.shared_domain_wireguard ?? '').trim())
    setPrimaryId(String(group.primary_node_id))
    setReplicaIds(group.replica_node_ids)
    setSyncMode(group.sync_mode || 'manual_full')
    setAutoSetup(true)
    setStep(0)
    setDialogOpen(true)
  }

  const toggleReplica = (nodeId: number) => {
    if (String(nodeId) === primaryId) return
    setReplicaIds((prev) => (prev.includes(nodeId) ? prev.filter((id) => id !== nodeId) : [...prev, nodeId]))
  }

  const handlePrimaryChange = (value: string) => {
    setPrimaryId(value)
    setReplicaIds((prev) => prev.filter((id) => String(id) !== value))
  }

  const showVerifyResult = useCallback((group: NodeSyncGroup, result: NodeSyncVerifyResult) => {
    setVerifyDialogGroup(group)
    setVerifyDialogView(parseHaVerifyResult(result, group.name, group.sync_mode))
    setVerifyDialogOpen(true)
  }, [])

  const patchGroupVerify = useCallback((groupId: number, result: NodeSyncVerifyResult) => {
    setGroups((prev) =>
      prev.map((group) =>
        group.id === groupId
          ? {
              ...group,
              ready: result.ready,
              last_verify_result: result,
              last_verify_at: new Date().toISOString(),
            }
          : group,
      ),
    )
  }, [])

  const showSyncResult = useCallback((task: BackgroundTask, verifyReady?: boolean | null) => {
    const result = parseHaSyncTaskResult(task)
    if (!result) return

    const withVerify =
      verifyReady === false && result.variant !== 'error'
        ? {
            ...result,
            variant: 'warning' as const,
            description: result.description
              ? `${result.description}. Проверка нашла расхождения — см. «Проверить».`
              : 'Проверка нашла расхождения — см. «Проверить».',
          }
        : result

    setSyncResult(withVerify)
    setSyncResultOpen(true)
  }, [])

  useEffect(() => {
    if (loading || polling || actionLoading !== null) return
    for (const group of groups) {
      const taskId = group.last_sync_task_id
      if (group.sync_status !== 'pending' || !taskId) continue
      if (resumedTaskIdsRef.current.has(taskId)) continue
      resumedTaskIdsRef.current.add(taskId)
      setSetupStage(`Возобновление синхронизации «${group.name}»…`)
      startPoll(taskId, {
        onComplete: (task) => {
          void load()
          showSyncResult(task)
          setSetupStage(null)
        },
        onError: () => {
          void load()
          setSetupStage(null)
        },
      })
      break
    }
  }, [actionLoading, groups, loading, load, polling, showSyncResult, startPoll])

  /** Wrap the callback-based background poll in a promise so steps can be chained. */
  const pollToCompletion = useCallback(
    (taskId: string) =>
      new Promise<BackgroundTask>((resolve, reject) => {
        startPoll(taskId, {
          onComplete: (task) => resolve(task),
          onError: (_task, message) => reject(new Error(message || 'Задача завершилась с ошибкой')),
        })
      }),
    [startPoll],
  )

  /**
   * One-click HA setup via a single backend task: shared domain → full push → verify.
   * Running it server-side (instead of chaining requests here) means the bring-up
   * survives the admin closing the browser and shows one honest progress bar.
   */
  const runHaSetup = useCallback(
    async (group: NodeSyncGroup) => {
      if (actionsLocked) {
        notifyWarning('Дождитесь завершения текущей операции с HA-группой')
        return
      }
      setActionLoading(group.id)
      setSetupStage(`Синхронизация «${group.name}»: домен → копия на реплику → OpenVPN → проверка…`)
      try {
        const accepted = await setupNodeSyncGroup(group.id)
        const task = await pollToCompletion(accepted.task_id)

        const fresh = await fetchGroups()
        applyGroups(fresh)
        const updated = fresh.find((g) => g.id === group.id)
        if (updated?.last_verify_result && updated.ready === false) {
          showVerifyResult(group, updated.last_verify_result)
        }
        showSyncResult(task, updated?.ready)
        if (isHaSyncTaskFailed(task)) {
          notifyError(`${task.message || 'Синхронизация завершилась с ошибками'} — см. отчёт`)
        } else if (updated?.ready) {
          success('HA-группа синхронизирована и готова к DNS-переключению')
        } else {
          notifyWarning('Синхронизация завершена с расхождениями — см. отчёт')
        }
      } catch (err) {
        notifyError(err instanceof Error && err.message ? err.message : 'Ошибка синхронизации HA-группы')
        await load()
      } finally {
        setSetupStage(null)
        setActionLoading(null)
      }
    },
    [
      actionsLocked,
      applyGroups,
      fetchGroups,
      load,
      notifyError,
      notifyWarning,
      pollToCompletion,
      showSyncResult,
      showVerifyResult,
      success,
    ],
  )

  /** Non-destructive: re-apply the shared domain to all members (used after edits). */
  const runDomainApply = useCallback(
    async (group: NodeSyncGroup) => {
      if (actionsLocked) {
        notifyWarning('Дождитесь завершения текущей операции с HA-группой')
        return
      }
      setActionLoading(group.id)
      setSetupStage(`Применение домена ${formatHaSharedDomains(group)} на узлах (doall.sh + client.sh 7 + OpenVPN)…`)
      try {
        const accepted = await applyNodeSyncGroupSharedDomain(group.id)
        const task = await pollToCompletion(accepted.task_id)
        showSyncResult(task)
        if (isHaSyncTaskFailed(task)) {
          notifyError(`${task.message || 'Применение домена завершилось с ошибками'} — см. отчёт`)
        } else {
          success(`Домен ${formatHaSharedDomains(group)} применён на узлах`)
        }
      } catch (err) {
        notifyError(err instanceof Error && err.message ? err.message : 'Ошибка применения домена')
      } finally {
        setSetupStage(null)
        setActionLoading(null)
        await load()
      }
    },
    [actionsLocked, load, notifyError, notifyWarning, pollToCompletion, showSyncResult, success],
  )

  const handleRetrySettings = async (group: NodeSyncGroup) => {
    if (actionsLocked) {
      notifyWarning('Дождитесь завершения текущей операции с HA-группой')
      return
    }
    setVerifyDialogOpen(false)
    setActionLoading(group.id)
    setSetupStage(`Повтор настроек на репликах «${group.name}»…`)
    try {
      const accepted = await retryNodeSyncGroupSettings(group.id)
      await pollToCompletion(accepted.task_id)
      const fresh = await fetchGroups()
      applyGroups(fresh)
      const updated = fresh.find((item) => item.id === group.id)
      if (updated?.ready) {
        success('Настройки применены на репликах, расхождений нет')
      } else if (updated?.last_verify_result) {
        showVerifyResult(updated, updated.last_verify_result)
      }
    } catch (err) {
      notifyError(err instanceof Error && err.message ? err.message : 'Не удалось повторить настройки')
      await load()
    } finally {
      setSetupStage(null)
      setActionLoading(null)
    }
  }

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    if (domainInvalid) return
    const primary = Number(primaryId)
    const replicas = replicaIds.filter((id) => id !== primary)
    if (!name.trim() || !sharedDomain.trim() || !primary || replicas.length === 0) {
      notifyError('Заполните имя, домен OpenVPN, основной узел и хотя бы одну реплику')
      return
    }
    setSubmitting(true)
    try {
      const wireguardTrimmed = sharedDomainWireguard.trim()
      const payload = {
        name: name.trim(),
        shared_domain: sharedDomain.trim(),
        shared_domain_wireguard: wireguardTrimmed,
        primary_node_id: primary,
        replica_node_ids: replicas,
        sync_mode: syncMode,
      }
      const payloadWireguardDomain = wireguardTrimmed || payload.shared_domain
      const sortedIds = (ids: number[]) => [...ids].sort((a, b) => a - b)
      const membersChanged =
        editing != null &&
        (editing.primary_node_id !== payload.primary_node_id ||
          JSON.stringify(sortedIds(editing.replica_node_ids)) !== JSON.stringify(sortedIds(payload.replica_node_ids)))
      const domainChanged =
        editing != null &&
        (editing.shared_domain.trim() !== payload.shared_domain ||
          effectiveHaWireguardDomain(editing) !== payloadWireguardDomain)

      let savedGroup: NodeSyncGroup
      if (editing) {
        savedGroup = await updateNodeSyncGroup(editing.id, payload)
        success('Группа синхронизации обновлена')
      } else {
        savedGroup = await createNodeSyncGroup(payload)
        success('Группа синхронизации создана')
      }
      setDialogOpen(false)
      await load()

      // On create with the setup toggle on → run the whole chain (domain + full push + verify).
      // On edit we stay non-destructive: only re-apply the domain when it changed (hosts live in
      // each member's setup); a full replica overwrite stays an explicit "Синхронизировать" click.
      if (!editing) {
        if (autoSetup) setSetupTarget(savedGroup)
      } else if (membersChanged) {
        setSetupTarget(savedGroup)
      } else if (domainChanged && !savedGroup.awaiting_first_sync) {
        await runDomainApply(savedGroup)
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения группы синхронизации')
    } finally {
      setSubmitting(false)
    }
  }

  const handleVerify = async (group: NodeSyncGroup) => {
    if (actionsLocked) {
      notifyWarning('Дождитесь завершения текущей операции с HA-группой')
      return
    }
    setActionLoading(group.id)
    const previousVerifyAt = group.last_verify_at ?? null
    try {
      const result = await verifyNodeSyncGroup(group.id)
      patchGroupVerify(group.id, result)
      showVerifyResult(group, result)
      if (result.ready) {
        success('Проверка: готово к DNS-переключению')
      } else {
        notifyWarning('Проверка нашла расхождения')
      }
      await load()
    } catch (err) {
      // Проверка синхронная и могла завершиться на сервере, пока браузер терял связь.
      try {
        const freshGroups = await fetchGroups()
        applyGroups(freshGroups)
        const fresh = freshGroups.find((item) => item.id === group.id)
        const result = fresh?.last_verify_result
        if (fresh && result && (fresh.last_verify_at ?? null) !== previousVerifyAt) {
          showVerifyResult(fresh, result)
          notifyWarning('Соединение прервалось, но проверка завершилась на сервере — отчёт открыт')
          return
        }
      } catch {
        // Не удалось перечитать группы — покажем исходную ошибку.
      }
      notifyError(err instanceof ApiError ? err.message : 'Сверка не выполнена')
    } finally {
      setActionLoading(null)
    }
  }

  const openStoredVerifyResult = useCallback(
    (group: NodeSyncGroup) => {
      if (!group.last_verify_result) return
      showVerifyResult(group, group.last_verify_result)
    },
    [showVerifyResult],
  )

  const handleRunDomainApply = async () => {
    if (!domainApplyTarget) return
    const group = domainApplyTarget
    setDomainApplyTarget(null)
    await runDomainApply(group)
  }

  const handleRunSetup = async () => {
    if (!setupTarget) return
    const group = setupTarget
    setSetupTarget(null)
    await runHaSetup(group)
  }

  const copyHost = useCallback(
    async (host: string) => {
      try {
        if (!(await copyText(host))) throw new Error('copy')
        setCopiedHost(host)
        window.setTimeout(() => setCopiedHost((cur) => (cur === host ? null : cur)), 1500)
      } catch {
        notifyError(`Не удалось скопировать. Адрес: ${host}`)
      }
    },
    [notifyError],
  )

  const handleDelete = async () => {
    if (!deleteTarget) return
    if (actionsLocked) {
      notifyWarning('Дождитесь завершения текущей операции с HA-группой')
      return
    }
    setActionLoading(deleteTarget.id)
    try {
      await deleteNodeSyncGroup(deleteTarget.id)
      success('Группа синхронизации расформирована: узлы независимы, конфиги на серверах сохранены')
      setDeleteTarget(null)
      await load()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка удаления')
    } finally {
      setActionLoading(null)
    }
  }

  if (nodes.length < 2) return null

  return (
    <>
      <Card className="fl-ha min-w-0 overflow-hidden rounded-xl shadow-none">
        <CardHeader className="flex flex-wrap flex-row items-start justify-between gap-3 space-y-0 p-4">
          <div className="min-w-0 flex-auto">
            <CardTitle className="flex items-center gap-2 text-base">
              <GitCompare size={18} />
              HA-группы
            </CardTitle>
            <CardDescription>Общий домен, синхронизация и проверка резервных узлов.</CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            <DocsLink href={DOCS.nodeSync} variant="button" label="HA / Node Sync" />
            <Button variant="outline" size="sm" onClick={() => void load()} disabled={refreshing}>
              {refreshing ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
              Обновить
            </Button>
            <Button size="sm" onClick={openCreate} disabled={!!groupsError || loading}>
              <Plus size={14} />
              Создать группу
            </Button>
          </div>
        </CardHeader>
        <CardContent className="min-w-0 space-y-4 p-4 pt-0">
          {groupsError ? (
            <div className="space-y-2">
              <SettingsAlert variant="danger" title="Не удалось загрузить группы синхронизации">
                {groupsError}
              </SettingsAlert>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void retryGroups()}
                disabled={refreshing}
              >
                {refreshing ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
                Повторить
              </Button>
            </div>
          ) : null}
          <InlineProgressBar
            active={polling || setupStage !== null}
            label={setupStage || task?.progress_stage || task?.message || 'Синхронизация HA…'}
            value={task?.progress_percent}
          />
          {loading ? (
            <Spinner label="Загрузка групп синхронизации..." className="py-6" />
          ) : groups.length === 0 ? (
            groupsError ? null : (
              <SettingsAlert variant="info" className="py-3">
                Нет групп. Создайте HA-группу для отказоустойчивости на одном домене — мастер проведёт первичную
                синхронизацию.
              </SettingsAlert>
            )
          ) : (
            <ResponsiveDataView
              mobile={groups.map((group) => (
                <SyncGroupCard
                  key={group.id}
                  group={group}
                  actionLoading={actionLoading}
                  locked={actionsLocked}
                  onDns={() => setDnsTarget(group)}
                  onOpenVerifyReport={() => openStoredVerifyResult(group)}
                  onSetup={() => setSetupTarget(group)}
                  onDomain={() => setDomainApplyTarget(group)}
                  onVerify={() => void handleVerify(group)}
                  onEdit={() => openEdit(group)}
                  onDelete={() => setDeleteTarget(group)}
                />
              ))}
              desktop={
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Группа</TableHead>
                      <TableHead>Домены</TableHead>
                      <TableHead>{HA_PRIMARY}</TableHead>
                      <TableHead>{HA_REPLICA}</TableHead>
                      <TableHead>Статус</TableHead>
                      <TableHead className="text-right">Действия</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {groups.map((group) => (
                      <TableRow key={group.id}>
                        <TableCell className="font-medium">
                          {group.name}
                          {group.sync_mode === 'auto' ? (
                            <p className="mt-0.5 text-[11px] font-normal text-muted-foreground">авто</p>
                          ) : group.sync_mode === 'manual_full' ? (
                            <p className="mt-0.5 text-[11px] font-normal text-muted-foreground">вручную</p>
                          ) : null}
                        </TableCell>
                        <TableCell>
                          <HaDomainsList group={group} className="text-sm" />
                          <button
                            type="button"
                            onClick={() => setDnsTarget(group)}
                            className="mt-1 inline-flex items-center gap-1 text-xs text-primary hover:underline"
                          >
                            <Globe size={12} />
                            Настройка DNS
                          </button>
                        </TableCell>
                        <TableCell>{group.primary_node_name ?? group.primary_node_id}</TableCell>
                        <TableCell>
                          {(group.replica_node_names?.length ? group.replica_node_names : group.replica_node_ids).join(
                            ', ',
                          )}
                        </TableCell>
                        <TableCell>
                          <SyncGroupStatusBlock
                            group={group}
                            onOpenVerifyReport={() => openStoredVerifyResult(group)}
                          />
                        </TableCell>
                        <TableCell className="text-right">
                          <SyncGroupActions
                            group={group}
                            actionLoading={actionLoading}
                            locked={actionsLocked}
                            onSetup={() => setSetupTarget(group)}
                            onDomain={() => setDomainApplyTarget(group)}
                            onVerify={() => void handleVerify(group)}
                            onEdit={() => openEdit(group)}
                            onDelete={() => setDeleteTarget(group)}
                          />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              }
              mobileClassName="space-y-3"
              desktopClassName="overflow-x-auto rounded-md border"
            />
          )}
        </CardContent>
      </Card>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="nx-ha flex max-h-[min(90dvh,40rem)] w-full flex-col gap-0 overflow-hidden p-0 sm:max-w-lg">
          <form
            onSubmit={(e) => {
              e.preventDefault()
              if (step === 0) {
                if (name.trim() && sharedDomain.trim() && !domainInvalid) setStep(1)
                return
              }
              if (step === 1) {
                if (primaryId && replicaIds.length) setStep(2)
                return
              }
              void handleSubmit(e)
            }}
            className="flex min-h-0 flex-1 flex-col"
          >
            <DialogHeader className="shrink-0 space-y-1 px-6 pt-6">
              <DialogTitle>{editing ? 'Изменить группу синхронизации' : 'Создать HA-группу'}</DialogTitle>
              <DialogDescription>
                Используйте узлы с одинаковой версией AntiZapret. DNS настраивается отдельно.
              </DialogDescription>
            </DialogHeader>
            <div className="nx-steps">
              {['Домены', 'Узлы', 'Проверка'].map((t, i) => (
                <span key={t} data-current={step === i} data-done={step > i}>
                  {i + 1} · {t}
                </span>
              ))}
            </div>
            <div key={step} className="nx-content min-h-0 flex-1 overflow-y-auto px-6 py-4">
              {step === 0 && (
                <>
                  <div className="grid gap-3">
                    <div className="grid gap-1.5">
                      <Label htmlFor="sync-name">Название группы</Label>
                      <Input
                        id="sync-name"
                        value={name}
                        onChange={(e) => setName(e.target.value)}
                        placeholder="EU-HA"
                        required
                      />
                    </div>
                    <div className="grid gap-1.5">
                      <Label htmlFor="sync-domain">Домен OpenVPN</Label>
                      <Input
                        id="sync-domain"
                        value={sharedDomain}
                        onChange={(e) => setSharedDomain(e.target.value)}
                        placeholder="ovpn.example.com"
                        required
                      />
                      <p className="text-xs text-muted-foreground">
                        Пишется в <code className="text-[0.7rem]">OPENVPN_HOST</code> на всех узлах группы.
                      </p>
                      {openvpnDomainError ? (
                        <p className="text-xs text-destructive" role="alert">
                          {openvpnDomainError}
                        </p>
                      ) : null}
                    </div>
                    <div className="grid gap-1.5">
                      <Label htmlFor="sync-domain-wg">Домен {protocolLabel('wireguard')}</Label>
                      <Input
                        id="sync-domain-wg"
                        value={sharedDomainWireguard}
                        onChange={(e) => setSharedDomainWireguard(e.target.value)}
                        placeholder={sharedDomain.trim() || 'awg.example.com'}
                      />
                      <p className="text-xs text-muted-foreground">
                        Пишется в <code className="text-[0.7rem]">WIREGUARD_HOST</code>. Пусто — тот же, что OpenVPN
                        (как один общий домен).
                      </p>
                      {wireguardDomainError ? (
                        <p className="text-xs text-destructive" role="alert">
                          {wireguardDomainError}
                        </p>
                      ) : null}
                    </div>
                  </div>
                </>
              )}
              {step === 1 && (
                <div className="grid gap-3">
                  <div className="nx-path">
                    <div>
                      <small>Основной</small>
                      <b>{nodes.find((n) => String(n.id) === primaryId)?.name || 'Не выбран'}</b>
                    </div>
                    <span>→</span>
                    <div>
                      <small>Резерв</small>
                      <b>
                        {nodes
                          .filter((n) => replicaIds.includes(n.id))
                          .map((n) => n.name)
                          .join(', ') || 'Выберите узел'}
                      </b>
                    </div>
                  </div>
                  {!editing && free.length < 2 && (
                    <div className="nx-missing">
                      <p>
                        Для новой группы нужны два свободных VPN-узла в сети. Доступно — {free.length}. Узлы других
                        групп скрыты.
                      </p>
                      {onAddNode && (
                        <button
                          type="button"
                          onClick={() => {
                            setDialogOpen(false)
                            onAddNode(() => setDialogOpen(true))
                          }}
                        >
                          Добавить VPN-узел →
                        </button>
                      )}
                    </div>
                  )}
                  <div className="grid gap-1.5">
                    <Label>{HA_PRIMARY}</Label>
                    <Select value={primaryId} onValueChange={handlePrimaryChange}>
                      <SelectTrigger aria-label="Основной узел">
                        <SelectValue placeholder="Основной узел" />
                      </SelectTrigger>
                      <SelectContent>
                        {primaryOptions
                          .filter((n) => available(n, editing))
                          .map((node) => (
                            <SelectItem key={node.id} value={String(node.id)}>
                              {nodeOptionLabel(node)}
                            </SelectItem>
                          ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="grid gap-1.5">
                    <Label>Резервные узлы · минимум один</Label>
                    <div className="flex flex-wrap gap-2">
                      {replicaOptions
                        .filter((n) => available(n, editing))
                        .map((node) => (
                          <Button
                            key={node.id}
                            type="button"
                            size="sm"
                            variant={replicaIds.includes(node.id) ? 'default' : 'outline'}
                            aria-pressed={replicaIds.includes(node.id)}
                            onClick={() => toggleReplica(node.id)}
                          >
                            {nodeOptionLabel(node)}
                          </Button>
                        ))}
                    </div>
                  </div>
                  {editing &&
                  !editing.awaiting_first_sync &&
                  [editing.primary_node_id, ...editing.replica_node_ids].some(
                    (id) => String(id) !== primaryId && !replicaIds.includes(id),
                  ) ? (
                    <SettingsAlert variant="warning" title="Узел выйдет из группы, ключи останутся общими">
                      <DetachedNodeNotes />
                    </SettingsAlert>
                  ) : null}
                  <div className="grid gap-1.5">
                    <Label>Режим синхронизации</Label>
                    <Select value={syncMode} onValueChange={(value) => setSyncMode(value as HaSyncMode)}>
                      <SelectTrigger aria-label="Режим синхронизации">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="manual_full">Вручную</SelectItem>
                        <SelectItem value="auto">Автоматически</SelectItem>
                      </SelectContent>
                    </Select>
                    {syncMode === 'manual_full' ? (
                      <p className="text-xs text-muted-foreground">
                        Изменения на реплике только по кнопке «Синхронизировать».
                      </p>
                    ) : syncMode === 'auto' ? (
                      <AutoSyncModeDescription key={String(dialogOpen)} />
                    ) : null}
                  </div>
                  {!editing ? (
                    <div className="space-y-2 rounded-md border p-3">
                      <div className="flex items-center justify-between gap-3">
                        <Label htmlFor="auto-setup" className="cursor-pointer">
                          Сразу настроить группу
                        </Label>
                        <Switch id="auto-setup" checked={autoSetup} onCheckedChange={setAutoSetup} />
                      </div>
                      {autoSetup ? (
                        <p className="text-xs text-muted-foreground">
                          После создания панель покажет, что будет заменено на реплике, и спросит подтверждение.
                        </p>
                      ) : (
                        <p className="text-xs text-muted-foreground">
                          После создания диск реплики не меняется — настройте группу кнопкой «Синхронизировать».
                        </p>
                      )}
                    </div>
                  ) : null}
                </div>
              )}
              {step === 2 && (
                <div className="nx-summary">
                  <b>{name}</b>
                  <p>OpenVPN · {sharedDomain}</p>
                  <p>WireGuard · {sharedDomainWireguard.trim() || sharedDomain}</p>
                  <p>Основной узел · {nodes.find((n) => String(n.id) === primaryId)?.name}</p>
                  <p>
                    Резерв ·{' '}
                    {nodes
                      .filter((n) => replicaIds.includes(n.id))
                      .map((n) => n.name)
                      .join(', ')}
                  </p>
                  <p>Синхронизация · {syncMode === 'auto' ? 'автоматически' : 'вручную'}</p>
                  {!editing && autoSetup && <p>Перед копированием на резервный узел потребуется подтверждение.</p>}
                </div>
              )}
            </div>
            <DialogFooter className="shrink-0 border-t px-6 py-4">
              {step > 0 && (
                <Button type="button" variant="outline" onClick={() => setStep(step - 1)} disabled={submitting}>
                  Назад
                </Button>
              )}
              <Button type="button" variant="outline" onClick={() => setDialogOpen(false)}>
                Отмена
              </Button>
              <Button
                type="submit"
                disabled={
                  submitting ||
                  domainInvalid ||
                  !name.trim() ||
                  !sharedDomain.trim() ||
                  (step > 0 && (!primaryId || !replicaIds.length))
                }
              >
                {submitting ? <Loader2 size={14} className="animate-spin" /> : null}
                {step < 2 ? 'Далее' : editing ? 'Сохранить' : 'Создать'}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={Boolean(setupTarget)}
        title="Синхронизировать HA-группу"
        icon={Wand2}
        description="Выполним за один шаг всё, что нужно для отказоустойчивости группы: домен, полная копия на реплику и проверка."
        alert={{
          variant: 'danger',
          title: 'Состояние реплики будет перезаписано',
          children: (() => {
            const replicasWithClients = (setupTarget?.members ?? []).filter(
              (m) => m.role === 'replica' && m.client_count > 0,
            )
            return (
              <>
                <ol className="list-decimal space-y-0.5 pl-5">
                  {setupTarget?.awaiting_first_sync ? (
                    <li>Копия нынешнего состояния реплики сохраняется на сервере панели.</li>
                  ) : null}
                  <li>
                    Запись доменов в OPENVPN_HOST / WIREGUARD_HOST на всех узлах (можно разные, как в AntiZapret
                    setup.sh).
                  </li>
                  <li>
                    На реплике VPN/crypto удаляются и заменяются копией с основного (PKI, сертификаты, .ovpn, WireGuard)
                    — без перевыпуска сертификатов.
                  </li>
                  <li>Перезапуск всех служб OpenVPN (openvpn-server@*) на реплике.</li>
                  <li>Проверка готовности к DNS-переключению.</li>
                </ol>
                {replicasWithClients.length > 0 ? (
                  <p className="mt-2 font-medium">
                    Текущие клиенты на реплике будут заменены клиентами основного узла:{' '}
                    {replicasWithClients.map((m) => `${m.node_name ?? m.node_id} — ${m.client_count}`).join(', ')}.
                  </p>
                ) : null}
              </>
            )
          })(),
        }}
        confirmLabel="Синхронизировать"
        destructive
        onConfirm={() => void handleRunSetup()}
        onOpenChange={(open) => {
          if (!open && actionLoading === null) setSetupTarget(null)
        }}
        loading={actionLoading !== null}
      />

      <Dialog open={Boolean(dnsTarget)} onOpenChange={(open) => !open && setDnsTarget(null)}>
        <DialogContent className="nx-dns">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Globe size={18} />
              Настройка DNS
            </DialogTitle>
            <DialogDescription>
              Создайте у DNS-провайдера записи для этих доменов на IP всех узлов группы и включите health-check для
              переключения, чтобы при падении одного узла трафик уходил на другой.
            </DialogDescription>
          </DialogHeader>
          <div className="nx-records space-y-3 py-2">
            <strong>{dnsTarget && formatHaSharedDomains(dnsTarget)}</strong>
            <div className="space-y-2">
              {(dnsTarget?.members ?? []).map((member) => (
                <div key={member.node_id} className="nx-record">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <Badge variant={member.role === 'primary' ? 'default' : 'secondary'}>
                        {member.role === 'primary' ? HA_PRIMARY.toLowerCase() : HA_REPLICA.toLowerCase()}
                      </Badge>
                      <span className="truncate text-sm font-medium">{member.node_name ?? member.node_id}</span>
                      <span className={member.online ? 'text-xs text-emerald-600' : 'text-xs text-muted-foreground'}>
                        {member.online ? nodeStatusRu('online') : nodeStatusRu('offline')}
                      </span>
                    </div>
                    <code className="text-xs text-muted-foreground">{member.host ?? '—'}</code>
                  </div>
                  {member.host ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => void copyHost(member.host as string)}
                    >
                      {copiedHost === member.host ? <Check size={14} /> : <Copy size={14} />}
                      {copiedHost === member.host ? 'Скопировано' : 'Копировать'}
                    </Button>
                  ) : null}
                </div>
              ))}
            </div>
            {dnsTarget && dnsTarget.shared_domain.trim() !== effectiveHaWireguardDomain(dnsTarget) ? (
              <SettingsAlert variant="info" title="Два домена — две серии A-записей">
                <p className="mb-1">
                  OpenVPN: <code>{dnsTarget.shared_domain}</code>
                </p>
                <p className="mb-1">
                  {protocolLabel('wireguard')}: <code>{effectiveHaWireguardDomain(dnsTarget)}</code>
                </p>
                На <strong>каждый</strong> домен создайте A-запись на каждый IP выше. Для автоматического переключения
                используйте DNS с проверкой доступности (failover).
              </SettingsAlert>
            ) : (
              <SettingsAlert variant="info" title="Несколько A-записей — так и нужно">
                На один домен <code>{dnsTarget?.shared_domain}</code> создайте A-запись на <strong>каждый</strong> IP
                выше — это нормально и рекомендуется для HA. Для автоматического переключения используйте DNS с
                проверкой доступности (failover), а не простой round-robin. IP узла — адрес подключения в панели (host).
                DuckDNS на одно имя обычно держит только один IP; для HA удобнее свой домен или DNS с health-check.
              </SettingsAlert>
            )}
          </div>
          <DialogFooter>
            <Button type="button" onClick={() => setDnsTarget(null)}>
              Закрыть
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <HaSyncResultDialog open={syncResultOpen} onOpenChange={setSyncResultOpen} result={syncResult} />

      <HaVerifyResultDialog
        open={verifyDialogOpen}
        onOpenChange={setVerifyDialogOpen}
        result={verifyDialogView}
        onRetrySettings={() => {
          if (verifyDialogGroup) void handleRetrySettings(verifyDialogGroup)
        }}
      />

      <ConfirmDialog
        open={Boolean(domainApplyTarget)}
        title="Применить домен группы"
        description={`Записать ${domainApplyTarget ? formatHaSharedDomains(domainApplyTarget) : 'домен'} в настройки всех узлов группы «${domainApplyTarget?.name ?? ''}»?`}
        alert={{
          variant: 'warning',
          title: 'Клиенты OpenVPN переподключатся',
          children: (
            <ol className="list-decimal space-y-0.5 pl-5">
              <li>«Адреса подключения» на каждом узле заменяются доменом группы.</li>
              <li>Полное обновление AntiZapret и пересоздание профилей клиентов.</li>
              <li>Перезапуск служб OpenVPN на каждом узле.</li>
              <li>Проверка расхождений между узлами.</li>
            </ol>
          ),
        }}
        confirmLabel="Применить домен"
        onConfirm={() => void handleRunDomainApply()}
        onOpenChange={(open) => {
          if (!open && actionLoading === null) setDomainApplyTarget(null)
        }}
        loading={actionLoading !== null}
      />

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="Расформировать группу синхронизации"
        description={`Расформировать группу «${deleteTarget?.name ?? ''}»? Узлы станут независимыми, файлы на каждом сервере сохранятся.`}
        alert={
          deleteTarget?.awaiting_first_sync
            ? undefined
            : {
                variant: 'warning',
                title: 'Ключи клиентов на узлах останутся общими',
                children: <DetachedNodeNotes />,
              }
        }
        confirmLabel="Расформировать"
        destructive
        onConfirm={() => void handleDelete()}
        onOpenChange={(open) => {
          if (!open && actionLoading === null) setDeleteTarget(null)
        }}
        loading={actionLoading !== null}
      />
    </>
  )
}
