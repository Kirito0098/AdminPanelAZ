import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Navigate, Link } from 'react-router-dom'
import {
  Activity,
  ArrowDownToLine,
  ChevronDown,
  ChevronRight,
  ClipboardList,
  Copy,
  Download,
  Filter,
  ListOrdered,
  Radio,
  ScrollText,
  Search,
  WifiOff,
  Plug,
  Bell,
} from 'lucide-react'
import {
  ACTION_LOG_LIMIT,
  ApiError,
  downloadActionLogsExport,
  getActionLogs,
  getOpenVpnEvents,
  getOpenVpnSockets,
} from '@/api/client'
import { NodeBadge } from '@/components/NodeSelector'
import AutoRefreshControl from '@/components/noc/AutoRefreshControl'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { copyText } from '@/lib/clipboard'
import { parseContentDispositionFilename } from '@/lib/profileDownloadName'
import { triggerFileDownload } from '@/lib/triggerFileDownload'
import EmptyState from '@/components/ui/EmptyState'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import { DOCS } from '@/lib/docsUrls'
import ResponsiveDataView from '@/components/shared/ResponsiveDataView'
import Spinner from '@/components/ui/Spinner'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useAuth } from '@/context/AuthContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { useNotificationCenter } from '@/context/NotificationCenterContext'
import NotificationsFeed from '@/components/notifications/NotificationsFeed'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { usePageTab } from '@/hooks/usePageTab'
import { formatDateTime } from '@/lib/datetime'
import { actionLogDetailsLabel } from '@/lib/actionLogDetails'
import { actionLogLabel } from '@/lib/actionLogLabels'
import { eventLineCountLabel } from '@/lib/eventLineCount'
import { actionSearchScopeHint, groupConsecutiveActionLogs, type ActionLogGroup } from '@/lib/groupActionLogs'
import { cn } from '@/lib/utils'
import type {
  ActionLogEntry,
  OpenVpnEventProfile,
  OpenVpnSocketStatus,
} from '@/types'

const REFRESH_INTERVAL = 30

const LOG_PAGE_SIZE = 100

type LogLevel = 'all' | 'error' | 'warn' | 'info'

function detectLogLevel(line: string): 'error' | 'warn' | 'info' | null {
  const upper = line.toUpperCase()
  if (/\b(ERROR|ERRO|FATAL|CRITICAL|CRIT)\b/.test(upper)) return 'error'
  if (/\b(WARN|WARNING)\b/.test(upper)) return 'warn'
  if (/\b(INFO)\b/.test(upper)) return 'info'
  return null
}

const levelLineStyles: Record<'error' | 'warn' | 'info', string> = {
  error: 'text-red-400',
  warn: 'text-amber-400',
  info: 'text-sky-400',
}

function downloadText(filename: string, text: string) {
  triggerFileDownload(text, filename)
}

type LogViewerProps = {
  lines: string[]
  emptyTitle: string
  emptyDescription?: string
  profileName?: string
}

function LogViewer({ lines, emptyTitle, emptyDescription, profileName }: LogViewerProps) {
  const { success, error: notifyError } = useNotifications()
  const [search, setSearch] = useState('')
  const [levelFilter, setLevelFilter] = useState<LogLevel>('all')
  const [showLineNumbers, setShowLineNumbers] = useState(true)
  const [followTail, setFollowTail] = useState(true)
  const [page, setPage] = useState(0)
  const logEndRef = useRef<HTMLDivElement>(null)
  const logContainerRef = useRef<HTMLDivElement>(null)

  const filteredLines = useMemo(() => {
    const q = search.trim().toLowerCase()
    return lines.filter((line) => {
      const level = detectLogLevel(line)
      if (levelFilter === 'error' && level !== 'error') return false
      if (levelFilter === 'warn' && level !== 'warn') return false
      if (levelFilter === 'info' && level !== 'info') return false
      if (q && !line.toLowerCase().includes(q)) return false
      return true
    })
  }, [lines, search, levelFilter])

  const totalPages = Math.max(1, Math.ceil(filteredLines.length / LOG_PAGE_SIZE))
  const safePage = Math.min(page, totalPages - 1)
  const pageLines = filteredLines.slice(safePage * LOG_PAGE_SIZE, (safePage + 1) * LOG_PAGE_SIZE)
  const lineOffset = safePage * LOG_PAGE_SIZE

  useEffect(() => {
    setPage(0)
  }, [search, levelFilter, lines.length])

  useEffect(() => {
    if (!followTail || filteredLines.length === 0) return
    const lastPage = Math.max(0, Math.ceil(filteredLines.length / LOG_PAGE_SIZE) - 1)
    setPage(lastPage)
    requestAnimationFrame(() => {
      logEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
    })
  }, [followTail, filteredLines])

  const handleCopy = async () => {
    if (filteredLines.length === 0) return
    try {
      const ok = await copyText(filteredLines.join('\n'))
      if (ok) success('Логи скопированы в буфер обмена')
      else notifyError('Не удалось скопировать логи')
    } catch {
      notifyError('Не удалось скопировать логи')
    }
  }

  const handleDownload = () => {
    if (filteredLines.length === 0) return
    const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
    const name = profileName ? `openvpn-${profileName}-${stamp}.log` : `openvpn-events-${stamp}.log`
    downloadText(name, filteredLines.join('\n'))
    success('Файл логов загружен')
  }

  if (lines.length === 0) {
    return (
      <EmptyState
        icon={ScrollText}
        title={emptyTitle}
        description={emptyDescription}
        className="py-10"
      />
    )
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-col gap-3 rounded-lg border bg-card p-3 sm:flex-row sm:flex-wrap sm:items-center">
        <div className="relative w-full flex-1 sm:min-w-[12rem]">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Поиск по строкам..."
            className="w-full pl-9"
          />
        </div>
        <Select value={levelFilter} onValueChange={(v) => setLevelFilter(v as LogLevel)}>
          <SelectTrigger className="w-full sm:w-[10rem]">
            <Filter size={14} className="mr-1 shrink-0 text-muted-foreground" />
            <SelectValue placeholder="Уровень" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Все уровни</SelectItem>
            <SelectItem value="error">ERROR</SelectItem>
            <SelectItem value="warn">WARN</SelectItem>
            <SelectItem value="info">INFO</SelectItem>
          </SelectContent>
        </Select>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant={showLineNumbers ? 'secondary' : 'outline'}
            size="sm"
            onClick={() => setShowLineNumbers((v) => !v)}
            title="Номера строк"
          >
            <ListOrdered size={14} />
            №
          </Button>
          <Button
            type="button"
            variant={followTail ? 'secondary' : 'outline'}
            size="sm"
            onClick={() => setFollowTail((v) => !v)}
            title="Следовать за хвостом лога"
          >
            <ArrowDownToLine size={14} />
            Хвост
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleCopy}
            disabled={filteredLines.length === 0}
            aria-label="Копировать логи"
          >
            <Copy size={14} />
            <span className="hidden sm:inline">Копировать</span>
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleDownload}
            disabled={filteredLines.length === 0}
            aria-label="Скачать логи"
          >
            <Download size={14} />
            <span className="hidden sm:inline">Скачать</span>
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span>
          {filteredLines.length} из {lines.length} строк
          {search || levelFilter !== 'all' ? ' (отфильтровано)' : ''}
        </span>
        {totalPages > 1 && (
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={safePage <= 0}
              onClick={() => setPage((p) => Math.max(0, p - 1))}
            >
              Назад
            </Button>
            <span className="mono tabular-nums">
              {safePage + 1} / {totalPages}
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={safePage >= totalPages - 1}
              onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
            >
              Вперёд
            </Button>
          </div>
        )}
      </div>

      {filteredLines.length === 0 ? (
        <EmptyState
          icon={Filter}
          title="Нет совпадений"
          description="Измените поиск или фильтр уровня логов"
          className="py-8"
        />
      ) : (
        <div
          ref={logContainerRef}
          className="max-h-[28rem] overflow-auto rounded-lg border border-zinc-800 bg-zinc-950 p-3 font-mono text-xs leading-relaxed"
        >
          {pageLines.map((line, idx) => {
            const lineNum = lineOffset + idx + 1
            const level = detectLogLevel(line)
            return (
              <div
                key={`${lineNum}-${line.slice(0, 24)}`}
                className="flex gap-3 hover:bg-zinc-900/60"
              >
                {showLineNumbers && (
                  <span className="w-8 shrink-0 select-none text-right text-zinc-400 tabular-nums">
                    {lineNum}
                  </span>
                )}
                <span
                  className={cn(
                    'min-w-0 flex-1 whitespace-pre-wrap break-all',
                    level ? levelLineStyles[level] : 'text-zinc-300',
                  )}
                >
                  {line}
                </span>
              </div>
            )
          })}
          <div ref={logEndRef} />
        </div>
      )}
    </div>
  )
}

function SocketCard({ socket }: { socket: OpenVpnSocketStatus }) {
  return (
    <div className="rounded-lg border p-3">
      <p className="font-medium">{socket.profile}</p>
      <div className="mt-2 space-y-2 text-xs">
        <div>
          <p className="text-muted-foreground">Путь сокета</p>
          <p className="font-mono break-all">{socket.socket_path}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Badge variant={socket.socket_exists ? 'default' : 'destructive'}>
            {socket.socket_exists ? 'Файл есть' : 'Файла нет'}
          </Badge>
          <Badge variant={socket.responsive ? 'default' : 'secondary'}>
            {socket.responsive ? 'Отвечает' : 'Нет ответа'}
          </Badge>
        </div>
      </div>
    </div>
  )
}

type ActionLogCardProps = {
  entry: ActionLogEntry
  nested?: boolean
}

function formatActionDetails(entry: ActionLogEntry): string | null {
  return actionLogDetailsLabel(entry.action, entry.details)
}

function ActionLogCard({ entry, nested = false }: ActionLogCardProps) {
  const detailsText = formatActionDetails(entry)
  return (
    <div className={cn('rounded-lg border p-3', nested && 'ml-4 border-dashed bg-muted/20')}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Badge variant="secondary">{actionLogLabel(entry.action)}</Badge>
        <span className="text-xs text-muted-foreground">
          {formatDateTime(entry.created_at)}
        </span>
      </div>
      <p className="mt-2 text-sm font-medium">{entry.username || '—'}</p>
      {detailsText && (
        <p className="mt-1 break-words text-xs text-muted-foreground">{detailsText}</p>
      )}
    </div>
  )
}

type ActionLogGroupCardProps = {
  group: ActionLogGroup
  expanded: boolean
  onToggle: () => void
}

function ActionLogGroupCard({ group, expanded, onToggle }: ActionLogGroupCardProps) {
  const count = group.entries.length
  if (count === 1) {
    return <ActionLogCard entry={group.entries[0]} />
  }

  const newest = group.entries[0]
  const oldest = group.entries[group.entries.length - 1]
  const detailsText = actionLogDetailsLabel(group.action, group.details)

  return (
    <div className="space-y-2">
      <button
        type="button"
        onClick={onToggle}
        className="w-full rounded-lg border p-3 text-left transition-colors hover:bg-muted/30"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            <Badge variant="secondary">{actionLogLabel(group.action)}</Badge>
            <Badge variant="outline">×{count}</Badge>
          </div>
          <span className="text-xs text-muted-foreground">
            {formatDateTime(newest.created_at)}
          </span>
        </div>
        <p className="mt-2 text-sm font-medium">{group.username || '—'}</p>
        {detailsText ? (
          <p className="mt-1 break-words text-xs text-muted-foreground">{detailsText}</p>
        ) : null}
        <p className="mt-2 text-xs text-muted-foreground">
          {formatDateTime(oldest.created_at)} — {formatDateTime(newest.created_at)}
        </p>
      </button>
      {expanded
        ? group.entries.map((entry) => (
            <ActionLogCard key={entry.id} entry={entry} nested />
          ))
        : null}
    </div>
  )
}

type ActionLogTableRowProps = {
  entry: ActionLogEntry
  nested?: boolean
}

function ActionLogTableRow({ entry, nested = false }: ActionLogTableRowProps) {
  const detailsText = formatActionDetails(entry)
  return (
    <TableRow className={nested ? 'bg-muted/20' : undefined}>
      <TableCell className={cn('text-xs', nested && 'pl-8')}>
        {formatDateTime(entry.created_at)}
      </TableCell>
      <TableCell>{entry.username || '—'}</TableCell>
      <TableCell>
        <Badge variant="secondary">{actionLogLabel(entry.action)}</Badge>
      </TableCell>
      <TableCell className="max-w-xs truncate text-xs text-muted-foreground" title={detailsText ?? undefined}>
        {detailsText}
      </TableCell>
    </TableRow>
  )
}

type ActionLogGroupTableRowsProps = {
  group: ActionLogGroup
  expanded: boolean
  onToggle: () => void
}

function ActionLogGroupTableRows({ group, expanded, onToggle }: ActionLogGroupTableRowsProps) {
  const count = group.entries.length
  if (count === 1) {
    return <ActionLogTableRow entry={group.entries[0]} />
  }

  const newest = group.entries[0]
  const oldest = group.entries[group.entries.length - 1]
  const detailsText = actionLogDetailsLabel(group.action, group.details)

  return (
    <Fragment>
      <TableRow
        className="cursor-pointer hover:bg-muted/30"
        onClick={onToggle}
        aria-expanded={expanded}
      >
        <TableCell className="text-xs">
          <div className="flex items-center gap-2">
            {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            <div>
              <p>{formatDateTime(newest.created_at)}</p>
              <p className="text-[11px] text-muted-foreground">
                {formatDateTime(oldest.created_at)} — {formatDateTime(newest.created_at)}
              </p>
            </div>
            <Badge variant="outline" className="shrink-0">
              ×{count}
            </Badge>
          </div>
        </TableCell>
        <TableCell>{group.username || '—'}</TableCell>
        <TableCell>
          <Badge variant="secondary">{actionLogLabel(group.action)}</Badge>
        </TableCell>
        <TableCell className="max-w-xs truncate text-xs text-muted-foreground" title={detailsText ?? undefined}>
          {detailsText}
        </TableCell>
      </TableRow>
      {expanded
        ? group.entries.map((entry) => <ActionLogTableRow key={entry.id} entry={entry} nested />)
        : null}
    </Fragment>
  )
}

type LogTab = 'openvpn-events' | 'actions' | 'openvpn-sockets' | 'notifications'

type LogsPageProps = {
  /**
   * Внутри «Наблюдения»: без своего заголовка и отступов страницы, вкладки живут
   * в `?log=`, права проверяет MonitoringPage.
   */
  embedded?: boolean
}

export default function LogsPage({ embedded = false }: LogsPageProps) {
  const { user } = useAuth()
  const { isEnabled } = useFeatureModules()
  const logsDashboardEnabled = isEnabled('logs_dashboard')
  const actionLogsEnabled = isEnabled('action_logs')
  const { activeNode, loading: nodeLoading } = useNode()
  const { success, error: notifyError } = useNotifications()
  const { startGlobal, doneGlobal } = useProgress()
  const [actions, setActions] = useState<ActionLogEntry[]>([])
  const [events, setEvents] = useState<OpenVpnEventProfile[]>([])
  const [openVpnSockets, setOpenVpnSockets] = useState<OpenVpnSocketStatus[]>([])
  const [socketsTimestamp, setSocketsTimestamp] = useState<string | null>(null)
  const [eventsTimestamp, setEventsTimestamp] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [refreshSeq, setRefreshSeq] = useState(0)
  const [selectedProfile, setSelectedProfile] = useState<string>('all')
  const [actionSearch, setActionSearch] = useState('')
  const [expandedActionGroups, setExpandedActionGroups] = useState<Set<string>>(() => new Set())
  const [exportingActions, setExportingActions] = useState(false)
  const actionsLoadedRef = useRef(false)

  const showEventsTab = logsDashboardEnabled
  const showActionTab = user?.role === 'admin' && actionLogsEnabled
  const showSocketsTab = user?.role === 'admin' && logsDashboardEnabled
  const showNotificationsTab = user?.role === 'admin'
  const { counts: notificationCounts } = useNotificationCenter()

  const availableLogTabs = useMemo<LogTab[]>(() => {
    const tabs: LogTab[] = []
    if (showEventsTab) tabs.push('openvpn-events')
    if (showActionTab) tabs.push('actions')
    if (showSocketsTab) tabs.push('openvpn-sockets')
    if (showNotificationsTab) tabs.push('notifications')
    return tabs
  }, [showEventsTab, showActionTab, showSocketsTab, showNotificationsTab])

  const [activeTab, setActiveTab] = usePageTab<LogTab>({
    tabs: availableLogTabs,
    param: embedded ? 'log' : 'tab',
    fallback: showEventsTab ? 'openvpn-events' : 'actions',
  })
  const activeTabRef = useRef<LogTab>(activeTab)
  activeTabRef.current = activeTab

  const activeNodeId = activeNode?.id ?? null
  // Ответы запросов, начатых для прежнего активного узла, к новому не применяются.
  const requests = useLatestRequest(activeNodeId)
  const prevNodeIdRef = useRef<number | null | undefined>(undefined)

  const load = useCallback(
    async (manual = false, initial = false, tabOverride?: string) => {
      const isCurrent = requests.begin()
      if (initial) {
        setLoading(true)
        startGlobal()
      } else if (manual) {
        setRefreshing(true)
      }
      const tab = tabOverride ?? activeTabRef.current
      // Auto-refresh only hits the active tab; manual/initial still avoids unused heavy probes.
      const fetchEvents =
        logsDashboardEnabled && (initial || manual || tab === 'openvpn-events')
      const fetchSockets =
        user?.role === 'admin' &&
        logsDashboardEnabled &&
        (initial || manual || tab === 'openvpn-sockets')
      try {
        const evtPromise = fetchEvents ? getOpenVpnEvents() : Promise.resolve(undefined)
        const socketsPromise = fetchSockets ? getOpenVpnSockets() : Promise.resolve(undefined)
        const [evt, sockets] = await Promise.all([evtPromise, socketsPromise])
        if (!isCurrent()) return
        if (evt !== undefined) {
          setEvents(evt.profiles)
          setEventsTimestamp(evt.timestamp)
        }
        if (sockets !== undefined) {
          setOpenVpnSockets(sockets.sockets)
          setSocketsTimestamp(sockets.timestamp)
        }
        setLoadError(null)
        if (
          user?.role === 'admin' &&
          actionLogsEnabled &&
          (manual || tab === 'actions' || (!actionsLoadedRef.current && (initial || !logsDashboardEnabled)))
        ) {
          const actionData = await getActionLogs()
          if (!isCurrent()) return
          setActions(actionData)
          actionsLoadedRef.current = true
        }
        setRefreshSeq((n) => n + 1)
        if (manual) success('Логи обновлены')
      } catch (err) {
        if (!isCurrent()) return
        const message = err instanceof ApiError ? err.message : 'Ошибка загрузки логов'
        setLoadError(message)
        notifyError(message)
      } finally {
        // Ответ устаревшего запроса не должен гасить состояние живой загрузки.
        if (isCurrent()) {
          setLoading(false)
          setRefreshing(false)
        }
        // Счётчик прогресса парный к startGlobal выше: снимать его нужно всегда.
        if (initial) doneGlobal()
      }
    },
    [user?.role, notifyError, success, startGlobal, doneGlobal, logsDashboardEnabled, actionLogsEnabled, requests],
  )

  useEffect(() => {
    // Node switch: clear the previous node's rows so they are never shown as the new node's
    // logs, then reload for the tab the user is viewing. Tab deep-links are handled by the
    // activeTab effect below, which soft-loads the newly opened tab.
    if (nodeLoading) return
    const nextNodeId = activeNode?.id ?? null
    if (prevNodeIdRef.current !== undefined && prevNodeIdRef.current !== nextNodeId) {
      setEvents([])
      setActions([])
      setOpenVpnSockets([])
      setSocketsTimestamp(null)
      setEventsTimestamp(null)
      setSelectedProfile('all')
      setExpandedActionGroups(new Set())
      setLoadError(null)
      actionsLoadedRef.current = false
    }
    prevNodeIdRef.current = nextNodeId
    load(false, true, activeTabRef.current)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- remount on node switch only
  }, [nodeLoading, activeNode?.id])

  const skipTabFetchRef = useRef(true)
  useEffect(() => {
    // Soft-load when switching tabs so content appears without waiting for the next tick.
    if (skipTabFetchRef.current) {
      skipTabFetchRef.current = false
      return
    }
    if (activeTab === 'notifications') return
    void load(false, false, activeTab)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only on explicit tab switches
  }, [activeTab])

  const nodeOffline = activeNode?.status === 'offline'
  const nodeUnknown = activeNode?.status === 'unknown'

  const activeEvents = useMemo(() => events.filter((p) => p.exists), [events])

  const selectedEventProfile = useMemo(() => {
    if (selectedProfile === 'all') return null
    return activeEvents.find((p) => p.profile === selectedProfile) ?? null
  }, [activeEvents, selectedProfile])

  const eventLines = useMemo(() => {
    if (selectedEventProfile) return selectedEventProfile.recent_lines
    return activeEvents.flatMap((p) => p.recent_lines)
  }, [activeEvents, selectedEventProfile])

  useEffect(() => {
    if (selectedProfile === 'all') return
    if (!activeEvents.some((p) => p.profile === selectedProfile)) {
      setSelectedProfile('all')
    }
  }, [activeEvents, selectedProfile])

  const filteredActions = useMemo(() => {
    const q = actionSearch.trim().toLowerCase()
    if (!q) return actions
    return actions.filter(
      (a) =>
        (a.username ?? '').toLowerCase().includes(q) ||
        a.action.toLowerCase().includes(q) ||
        actionLogLabel(a.action).toLowerCase().includes(q) ||
        (a.details ?? '').toLowerCase().includes(q) ||
        (actionLogDetailsLabel(a.action, a.details) ?? '').toLowerCase().includes(q),
    )
  }, [actions, actionSearch])

  const groupedActions = useMemo(
    () => groupConsecutiveActionLogs(filteredActions),
    [filteredActions],
  )

  const toggleActionGroup = useCallback((groupId: string) => {
    setExpandedActionGroups((prev) => {
      const next = new Set(prev)
      if (next.has(groupId)) next.delete(groupId)
      else next.add(groupId)
      return next
    })
  }, [])

  const handleRefresh = () => load(true)

  const autoRefreshControl = (
    <AutoRefreshControl
      enabled={autoRefresh}
      onToggle={() => setAutoRefresh((v) => !v)}
      intervalSec={REFRESH_INTERVAL}
      refreshing={refreshing}
      onManualRefresh={handleRefresh}
      onAutoRefresh={() => void load(false, false)}
      onBecomeVisible={() => void load(false, false)}
      resetKey={refreshSeq}
    />
  )

  const handleExportActions = async () => {
    setExportingActions(true)
    try {
      const res = await downloadActionLogsExport()
      const blob = await res.blob()
      const filename =
        parseContentDispositionFilename(res.headers.get('Content-Disposition')) ??
        `action-logs-${new Date().toISOString().slice(0, 10)}.csv`
      triggerFileDownload(blob, filename)
      success('Журнал действий экспортирован')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка экспорта журнала')
    } finally {
      setExportingActions(false)
    }
  }

  if (!embedded && user?.role !== 'admin') {
    return <Navigate to="/" replace />
  }

  if (availableLogTabs.length === 0) {
    return (
      <EmptyState
        icon={ScrollText}
        title="Журналы недоступны"
        description="Модули журналов отключены в настройках панели."
        className="py-8"
      />
    )
  }

  if (loading && events.length === 0 && actions.length === 0) {
    return <Spinner label="Загрузка логов..." className={embedded ? 'py-8' : 'py-16'} />
  }

  return (
    <div className={embedded ? 'space-y-4' : 'space-y-6'}>
      {!embedded &&
        (activeTab === 'notifications' ? (
          <PageSectionHeader
            icon={Bell}
            title="Уведомления"
            description={
              <>
                События панели по всем узлам: заявки, безопасность, серверы и сеть, задачи. Колокол в
                шапке показывает последние уведомления, непрочитанные — выше.
              </>
            }
          />
        ) : (
          <>
            <PageSectionHeader
              icon={ScrollText}
              title="Журналы"
              docsHref={DOCS.logs}
              titleAddon={<NodeBadge name={activeNode?.name} status={activeNode?.status} />}
              description="События OpenVPN и действия администраторов"
              actions={autoRefreshControl}
            />

            <SettingsAlert variant="info" title="Данные активного узла">
              Логи собираются с <strong>{activeNode?.name ?? 'активного узла'}</strong>
              {activeNode?.is_local ? ' (локальный controller)' : ' (удалённый node agent)'}.
              Переключите узел в шапке или на странице «Узлы», чтобы смотреть другой сервер.
            </SettingsAlert>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-lg border border-border/70 bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
              <Link
                to="/monitoring"
                className="inline-flex items-center gap-1.5 font-medium text-primary underline-offset-4 hover:underline"
              >
                <Activity size={13} aria-hidden />
                Живые подключения — в NOC-мониторинге
              </Link>
              <Link
                to="/settings/config_delivery"
                className="inline-flex items-center gap-1.5 font-medium text-primary underline-offset-4 hover:underline"
              >
                <Download size={13} aria-hidden />
                Выдача профилей — в настройках
              </Link>
            </div>
          </>
        ))}

      {activeTab !== 'notifications' && (
        <>
          {nodeOffline && (
            <SettingsAlert variant="warning" title="Узел офлайн">
              Активный узел недоступен. Логи событий могут быть устаревшими или отсутствовать.
              Проверьте связь с node agent и повторите обновление.
            </SettingsAlert>
          )}

          {nodeUnknown && !nodeOffline && (
            <SettingsAlert variant="warning" title="Статус узла неизвестен">
              Связь с узлом не подтверждена. Запустите проверку здоровья на странице «Узлы».
            </SettingsAlert>
          )}

          {embedded && <div className="flex flex-wrap items-center justify-end gap-2">{autoRefreshControl}</div>}

          <InlineProgressBar active={refreshing} label="Обновление логов..." />
        </>
      )}

      {loadError && events.length === 0 && activeTab !== 'notifications' ? (
        <Card>
          <CardContent>
            <EmptyState
              icon={WifiOff}
              title="Логи недоступны"
              description={loadError}
              action={
                <Button onClick={handleRefresh} disabled={refreshing}>
                  Обновить
                </Button>
              }
            />
          </CardContent>
        </Card>
      ) : (
        <Tabs value={activeTab} onValueChange={(value) => setActiveTab(value as LogTab)}>
          <TabsList className="flex h-auto w-full flex-wrap justify-start gap-1">
            {showEventsTab && (
            <TabsTrigger value="openvpn-events" className="gap-1.5">
              <Radio size={14} />
              OpenVPN события
              {events.length > 0 && (
                <Badge variant="secondary" className="h-4 px-1 text-[10px]">
                  {events.length}
                </Badge>
              )}
            </TabsTrigger>
            )}
            {showActionTab && (
              <TabsTrigger value="actions" className="gap-1.5">
                <ClipboardList size={14} />
                Действия
                {actions.length > 0 && (
                  <Badge variant="secondary" className="h-4 px-1 text-[10px]">
                    {actions.length}
                  </Badge>
                )}
              </TabsTrigger>
            )}
            {showSocketsTab && (
              <TabsTrigger value="openvpn-sockets" className="gap-1.5">
                <Plug size={14} />
                OpenVPN сокеты
              </TabsTrigger>
            )}
            {showNotificationsTab && (
              <TabsTrigger value="notifications" className="gap-1.5">
                <Bell size={14} />
                Уведомления
                {notificationCounts.unread > 0 && (
                  <Badge variant="destructive" className="h-4 px-1 text-[10px]">
                    {notificationCounts.unread > 99 ? '99+' : notificationCounts.unread}
                  </Badge>
                )}
              </TabsTrigger>
            )}
          </TabsList>

          <TabsContent value="openvpn-events" className="space-y-4">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">События management interface</CardTitle>
                <CardDescription>
                  Хвост логов из Unix-сокетов OpenVPN на активном узле
                  {eventsTimestamp && <> · обновлено {formatDateTime(eventsTimestamp)}</>}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                {activeEvents.length === 0 ? (
                  <EmptyState
                    icon={Radio}
                    title="Нет активных профилей OpenVPN"
                    description={
                      nodeOffline
                        ? 'Узел офлайн — события management interface недоступны'
                        : 'Профили появятся, когда запущены сервисы OpenVPN с management socket'
                    }
                    className="py-10"
                  />
                ) : (
                  <>
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
                      <Select value={selectedProfile} onValueChange={setSelectedProfile}>
                        <SelectTrigger className="w-full sm:w-[16rem]">
                          <SelectValue placeholder="Профиль" />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="all">Все профили</SelectItem>
                          {activeEvents.map((p) => (
                            <SelectItem key={p.profile} value={p.profile}>
                              {p.profile}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      {selectedEventProfile && (
                        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                          <Badge variant="default">
                            {eventLineCountLabel(selectedEventProfile.line_count, selectedEventProfile.recent_lines.length)}
                          </Badge>
                          <span>{selectedEventProfile.source_name}</span>
                        </div>
                      )}
                    </div>

                    {selectedProfile === 'all' ? (
                      <div className="space-y-4">
                        {activeEvents.map((profile) => (
                          <div key={profile.profile} className="rounded-lg border p-4">
                            <div className="mb-3 flex flex-wrap items-center gap-2">
                              <span className="font-medium">{profile.profile}</span>
                              <Badge variant="default">
                                {eventLineCountLabel(profile.line_count, profile.recent_lines.length)}
                              </Badge>
                              <span className="text-xs text-muted-foreground">{profile.source_name}</span>
                            </div>
                            <LogViewer
                              lines={profile.recent_lines}
                              emptyTitle="Нет событий"
                              emptyDescription="Сокет доступен, но новых строк пока нет"
                              profileName={profile.profile}
                            />
                          </div>
                        ))}
                      </div>
                    ) : selectedEventProfile ? (
                      <LogViewer
                        lines={eventLines}
                        emptyTitle="Нет событий"
                        emptyDescription="Сокет доступен, но новых строк пока нет"
                        profileName={selectedEventProfile.profile}
                      />
                    ) : null}
                  </>
                )}
              </CardContent>
            </Card>
          </TabsContent>

          {user?.role === 'admin' && (
            <TabsContent value="actions" className="space-y-4">
              <Card>
                <CardHeader>
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                    <div>
                      <CardTitle className="flex items-center gap-2 text-base">
                        <ClipboardList size={16} />
                        Журнал действий
                      </CardTitle>
                      <CardDescription>Последние операции администраторов панели</CardDescription>
                    </div>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="shrink-0"
                      onClick={() => void handleExportActions()}
                      disabled={exportingActions}
                    >
                      <Download size={14} />
                      {exportingActions ? 'Экспорт…' : 'Экспорт CSV'}
                    </Button>
                  </div>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="relative max-w-md">
                    <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" />
                    <Input
                      value={actionSearch}
                      onChange={(e) => setActionSearch(e.target.value)}
                      placeholder="Поиск по пользователю, действию, деталям..."
                      className="pl-9"
                    />
                  </div>

                  {actionSearch.trim() && actionSearchScopeHint(actions.length, ACTION_LOG_LIMIT) && (
                    <p className="text-xs text-muted-foreground">
                      {actionSearchScopeHint(actions.length, ACTION_LOG_LIMIT)}
                    </p>
                  )}

                  {actions.length === 0 ? (
                    <EmptyState
                      icon={ClipboardList}
                      title="Журнал пуст"
                      description="Действия администраторов появятся здесь после первых операций в панели"
                      className="py-10"
                    />
                  ) : filteredActions.length === 0 ? (
                    <EmptyState
                      icon={Search}
                      title="Нет совпадений"
                      description="Измените поисковый запрос"
                      className="py-8"
                    />
                  ) : (
                    <ResponsiveDataView
                      mobile={groupedActions.map((group) => (
                        <ActionLogGroupCard
                          key={group.id}
                          group={group}
                          expanded={expandedActionGroups.has(group.id)}
                          onToggle={() => toggleActionGroup(group.id)}
                        />
                      ))}
                      desktop={
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <TableHead>Время</TableHead>
                              <TableHead>Пользователь</TableHead>
                              <TableHead>Действие</TableHead>
                              <TableHead>Детали</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {groupedActions.map((group) => (
                              <ActionLogGroupTableRows
                                key={group.id}
                                group={group}
                                expanded={expandedActionGroups.has(group.id)}
                                onToggle={() => toggleActionGroup(group.id)}
                              />
                            ))}
                          </TableBody>
                        </Table>
                      }
                      mobileClassName="space-y-2"
                      desktopClassName="overflow-x-auto"
                    />
                  )}
                </CardContent>
              </Card>
            </TabsContent>
          )}

          {showSocketsTab && (
            <TabsContent value="openvpn-sockets" className="space-y-4">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <Plug size={16} />
                    OpenVPN management sockets
                  </CardTitle>
                  <CardDescription>
                    Диагностика Unix-сокетов для событий OpenVPN на активном узле
                    {socketsTimestamp && (
                      <> · обновлено {formatDateTime(socketsTimestamp)}</>
                    )}
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {openVpnSockets.length === 0 ? (
                    <EmptyState
                      icon={Plug}
                      title="Нет данных о сокетах"
                      description="Проверьте связь с узлом и обновите страницу"
                      className="py-10"
                    />
                  ) : (
                    <ResponsiveDataView
                      mobile={openVpnSockets.map((socket) => (
                        <SocketCard key={socket.profile} socket={socket} />
                      ))}
                      desktop={
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <TableHead>Профиль</TableHead>
                              <TableHead>Путь сокета</TableHead>
                              <TableHead>Файл</TableHead>
                              <TableHead>Ответ</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {openVpnSockets.map((socket) => (
                              <TableRow key={socket.profile}>
                                <TableCell className="font-medium">{socket.profile}</TableCell>
                                <TableCell className="max-w-xs truncate font-mono text-xs">
                                  {socket.socket_path}
                                </TableCell>
                                <TableCell>
                                  <Badge variant={socket.socket_exists ? 'default' : 'destructive'}>
                                    {socket.socket_exists ? 'Есть' : 'Нет'}
                                  </Badge>
                                </TableCell>
                                <TableCell>
                                  <Badge variant={socket.responsive ? 'default' : 'secondary'}>
                                    {socket.responsive ? 'Отвечает' : 'Нет ответа'}
                                  </Badge>
                                </TableCell>
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      }
                      mobileClassName="space-y-2"
                      desktopClassName="overflow-x-auto rounded-md border"
                    />
                  )}
                </CardContent>
              </Card>
            </TabsContent>
          )}

          {showNotificationsTab && (
            <TabsContent value="notifications" className="space-y-4">
              <NotificationsFeed />
            </TabsContent>
          )}
        </Tabs>
      )}
    </div>
  )
}
