import { buildApproveRequestPayload } from '@/lib/approveRequestPayload'
import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useParams, useNavigate, useSearchParams, Navigate } from 'react-router-dom'
import {
  Activity,
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CalendarClock,
  Download,
  Filter,
  LayoutGrid,
  Layers,
  PauseCircle,
  Search,
  Table2,
  Ticket,
  UserPlus,
  UserRound,
  Users,
  X,
} from 'lucide-react'
import { ApiError, updateUser } from '@/api/client'
import {
  approveRequest,
  createProvisionedUser,
  createUserFromExisting,
  deleteProvisionedUser,
  downloadBulkNodesReport,
  extendUserAccess,
  getProvisioning,
  resumeUser,
  resetUserTrafficCounter,
  downloadBulkNotifyReport,
  suspendUser,
} from '@/api/users'
import { useAuth } from '@/context/AuthContext'
import AppDialog from '@/components/shared/AppDialog'
import ConfirmDialog, { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import ToolbarButton from '@/components/shared/ToolbarButton'
import MetricCard from '@/components/noc/MetricCard'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import { Button } from '@/components/ui/button'
import { CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { taskResult } from '@/lib/taskResult'
import { isDocumentHidden } from '@/hooks/useIntervalWhenVisible'
import { useBackgroundTaskState, useProgress } from '@/context/ProgressContext'
import { useUsersList } from '@/hooks/useUsersList'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { usePageTab } from '@/hooks/usePageTab'
import { DOCS } from '@/lib/docsUrls'
import { gridColsClass } from '@/lib/configCardViewPrefs'
import { nodeLabelMap, userNodeLabels } from '@/lib/nodeLabels'
import { pluralRu } from '@/lib/plural'
import { provisionTaskOutcome } from '@/lib/provisionTaskOutcome'
import { triggerFileDownload } from '@/lib/triggerFileDownload'
import { cn } from '@/lib/utils'
import {
  loadUsersCardViewPrefs,
  saveUsersCardViewPrefs,
  type UsersCardViewPrefs,
} from '@/lib/usersCardViewPrefs'
import { PAGE_SIZE_OPTIONS, type UsersSortKey, loadUsersViewMode, saveUsersViewMode, type UsersViewMode } from '@/lib/usersListPrefs'
import { REQUEST_PROTOCOLS } from '@/lib/accessRequests'
import type {
  AccessRequestResponse,
  User,
  UserUpdatePayload,
  UserProvisioningCard,
  UserProvisionSummary,
  BulkNodesAction,
} from '@/types'

import AccessCooldownDialog from '@/components/users/AccessCooldownDialog'
import { UsersFilters } from '@/components/users/UsersFilters'
import UsersTable from '@/components/users/UsersTable'
import UsersCardViewSettings from '@/components/users/UsersCardViewSettings'
import CreateUserDialog, {
  type CreateUserPayload,
} from '@/components/users/CreateUserDialog'
import BulkNodesDialog from '@/components/users/BulkNodesDialog'
import BulkUsersActionDialog from '@/components/users/BulkUsersActionDialog'
import BulkUsersNotifyDialog from '@/components/users/BulkUsersNotifyDialog'
import UnlockCodeCreateDialog from '@/components/dashboard/UnlockCodeCreateDialog'
import SuspendUserDialog, { type SuspendUserPayload } from '@/components/users/SuspendUserDialog'
import AccessRequestsDialog from '@/components/users/AccessRequestsDialog'
import PresetsDialog from '@/components/users/PresetsDialog'
import UsersBulkBar from '@/components/users/UsersBulkBar'
import SubscriberCard from '@/components/users/SubscriberCard'
import SubscriberRulesPanel from '@/components/users/SubscriberRulesPanel'
import UserCard from '@/components/users/UserCard'

type SortKey = UsersSortKey

type UsersTab = 'users' | 'portal'

/** Портал грузится отдельным чанком: вкладка нужна не всем, кто открывает абонентов. */
const SubscriptionPage = lazy(() => import('@/pages/SubscriptionPage'))

const SORT_OPTIONS: { value: SortKey; label: string }[] = [
  { value: 'username', label: 'Имя' },
  { value: 'created_at', label: 'Дата создания' },
  { value: 'access_until', label: 'Срок доступа' },
  { value: 'traffic', label: 'Трафик' },
  { value: 'last_seen', label: 'Активность' },
]

type DeletableUser = {
  id: number
  username: string
}

function isUserDeleteNodesOffline(payload: unknown): boolean {
  return (
    Boolean(payload) &&
    typeof payload === 'object' &&
    (payload as { code?: unknown }).code === 'user_delete_nodes_offline'
  )
}

export default function UsersPage() {
  const { userId } = useParams<{ userId: string }>()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const { user: authUser } = useAuth()
  const isAdmin = authUser?.role === 'admin'
  const { isEnabled } = useFeatureModules()
  const { success, warning, error: notifyError } = useNotifications()
  const { trackBackgroundTask } = useProgress()
  const { backgroundTask } = useBackgroundTaskState()
  // Деструктив списка подтверждаем модальным диалогом с последствием.
  const { confirm, dialogProps: confirmProps } = useConfirmDialog()
  const { nodes } = useNode()
  const nodeLabelById = nodeLabelMap(nodes)
  const {
    users,
    setUsers,
    loading,
    loadError,
    reloading,
    reloadUsers,
    filter,
    setFilter,
    search,
    setSearch,
    stale,
    setStale,
    sortKey,
    setSortKey,
    sortDir,
    setSortDir,
    setPage,
    pageSize,
    setPageSize,
    selectedIds,
    setSelectedIds,
    filteredUsers,
    totalPages,
    safePage,
    pagedUsers,
    bulkTargetIds,
    pagedUserIds,
    allPageSelected,
    somePageSelected,
    listMetrics,
  } = useUsersList({ enabled: isAdmin })
  const [createOpen, setCreateOpen] = useState(false)
  const [requestsOpen, setRequestsOpen] = useState(false)
  /** Заявка, которую одобряем через диалог «Создание пользователя». */
  const [approveReq, setApproveReq] = useState<AccessRequestResponse | null>(null)
  const [cooldownOpen, setCooldownOpen] = useState(false)
  const [presetsOpen, setPresetsOpen] = useState(false)
  const [requestsCount, setRequestsCount] = useState(0)
  const [focusRequestId, setFocusRequestId] = useState<number | null>(null)
  /** Уже обработанный deep-link (?requests=1 / ?request=<id>), чтобы не открывать диалог циклично. */
  const consumedRequestsParamRef = useRef<string | null>(null)
  const [bulkDialog, setBulkDialog] = useState<{
    open: boolean
    action: BulkNodesAction
    presetNodeId?: number
  }>({ open: false, action: 'add' })
  const [viewPrefs, setViewPrefs] = useState<UsersCardViewPrefs>(() => loadUsersCardViewPrefs())
  const [viewMode, setViewMode] = useState<UsersViewMode>(() => loadUsersViewMode())
  useEffect(() => {
    saveUsersViewMode(viewMode)
  }, [viewMode])
  const [cardBusyId, setCardBusyId] = useState<number | null>(null)
  const [bulkActionOpen, setBulkActionOpen] = useState(false)
  const [notifyOpen, setNotifyOpen] = useState(false)
  const [notifyTaskId, setNotifyTaskId] = useState<string | null>(null)
  const [unlockDialogUser, setUnlockDialogUser] = useState<User | null>(null)
  // Быстрая приостановка из карточки списка: причина и уведомление спрашиваем в диалоге.
  const [suspendTarget, setSuspendTarget] = useState<User | null>(null)
  // Отказ удалить конфиги из-за offline-серверов: предлагаем передать их администратору.
  const [transferOffer, setTransferOffer] = useState<{ user: DeletableUser; message: string } | null>(
    null,
  )

  const provisioningOn = isEnabled('user_provisioning')

  // «Портал и коды» — прежняя /subscription внутри «Абонентов». Вкладка видна,
  // если включён портал или unlock-коды; при единственной вкладке панель не рисуем.
  const portalTabAvailable = isEnabled('client_portal') || isEnabled('unlock_codes')
  const availableTabs = useMemo<UsersTab[]>(
    () => (portalTabAvailable ? ['users', 'portal'] : ['users']),
    [portalTabAvailable],
  )
  const [tab, setTab] = usePageTab<UsersTab>({ tabs: availableTabs, fallback: 'users' })
  const availableRequestProtocols = useMemo(
    () =>
      REQUEST_PROTOCOLS.filter((p) => p.featureKeys.some((key) => isEnabled(key))),
    [isEnabled],
  )
  const unlockProtocols = availableRequestProtocols.map((p) => p.id) as (
    | 'openvpn'
    | 'wireguard'
    | 'amneziawg2'
  )[]

  /** Диалог заявок отдаёт готовый список после одобрения — без повторного запроса. */
  const handleUsersChanged = useCallback(
    (list?: User[]) => {
      if (list) setUsers(list)
      else void reloadUsers()
    },
    [reloadUsers],
  )

  const approvePayload = useMemo(
    () =>
      approveReq
        ? {
            id: approveReq.id,
            telegramId: approveReq.telegram_id,
            username: approveReq.telegram_username ?? null,
          }
        : null,
    [approveReq],
  )

  const handleApproveRequestViaDialog = async (id: number, data: CreateUserPayload) => {
    try {
      await approveRequest(id, buildApproveRequestPayload(data))
      success('Заявка одобрена — абонент создан')
      setApproveReq(null)
      await reloadUsers()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось одобрить заявку')
    }
  }

  const handleRequestsCount = useCallback((count: number) => {
    setRequestsCount(count)
  }, [])

  // Вход с карточки сервера: /users?bulkAddNode={id}
  useEffect(() => {
    const raw = searchParams.get('bulkAddNode')
    const id = Number.parseInt(raw ?? '', 10)
    if (!Number.isFinite(id) || id <= 0) return
    setBulkDialog({ open: true, action: 'add', presetNodeId: id })
    const next = new URLSearchParams(searchParams)
    next.delete('bulkAddNode')
    setSearchParams(next, { replace: true })
  }, [searchParams, setSearchParams])

  // Колокол: /users?requests=1, карточка в Telegram: /users?request=<id>.
  // Всегда перечитываем заявки — иначе диалог показывает снимок, снятый
  // при монтировании страницы, и пишет «Нет ожидающих заявок».
  useEffect(() => {
    if (!provisioningOn) return
    const rawRequests = searchParams.get('requests')
    const rawRequest = searchParams.get('request')
    if (rawRequests !== '1' && rawRequest == null) {
      consumedRequestsParamRef.current = null
      return
    }
    const key = `${rawRequests ?? ''}|${rawRequest ?? ''}`
    if (consumedRequestsParamRef.current === key) return
    consumedRequestsParamRef.current = key
    setRequestsOpen(true)
    if (rawRequest != null) {
      const parsed = Number.parseInt(rawRequest, 10)
      setFocusRequestId(Number.isFinite(parsed) && parsed > 0 ? parsed : null)
    }
    const next = new URLSearchParams(searchParams)
    next.delete('requests')
    next.delete('request')
    setSearchParams(next, { replace: true })
  }, [provisioningOn, searchParams, setSearchParams])

  const handleBulkStarted = (taskId: string) => {
    success('Массовая операция запущена')
    trackBackgroundTask(taskId, {
      onComplete: (task) => {
        void reloadUsers()
        const message = task.message || 'Массовая операция завершена'
        const failed = taskResult<{ failed_count: number }>(task)?.failed_count ?? 0
        if (failed > 0) warning(message)
        else success(message)
      },
      onError: (_task, message) => {
        void reloadUsers()
        notifyError(message)
      },
    })
  }

  /** Очистка на серверах идёт в фоне: по её итогу список перечитывается. */
  const trackDeleteTask = (taskId: string) => {
    trackBackgroundTask(taskId, {
      // Панель могла перезапуститься во время очистки: следующий опрос спросит ещё раз.
      isTransientPollError: (err) => !(err instanceof ApiError) || err.status === 0 || err.status >= 500,
      onComplete: () => void reloadUsers(),
      onError: (_task, message) => {
        void reloadUsers()
        notifyError(message)
      },
    })
  }

  const handleNotifyStarted = (taskId: string) => {
    setNotifyTaskId(taskId)
    success('Рассылка запущена')
    trackBackgroundTask(taskId, {
      onComplete: (task) => success(task.message || 'Рассылка завершена'),
      onError: (_task, message) => notifyError(message),
    })
  }

  const handleDownloadNotifyReport = async (taskId: string) => {
    try {
      const res = await downloadBulkNotifyReport(taskId)
      triggerFileDownload(await res.blob(), `bulk-notify-${taskId}.json`)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось скачать отчёт')
    }
  }

  const handleDownloadReport = async (taskId: string) => {
    try {
      const res = await downloadBulkNodesReport(taskId)
      const blob = await res.blob()
      triggerFileDownload(blob, `bulk-nodes-${taskId}.json`)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось скачать отчёт')
    }
  }

  const handleCreate = async (data: CreateUserPayload) => {
    try {
      if (data.mode === 'from_existing') {
        const created = await createUserFromExisting({
          username: data.username,
          config_ids: data.config_ids ?? [],
          config_quota: data.config_quota ?? null,
          access_until: data.access_until ?? null,
          panel_login_enabled: data.panel_login_enabled,
          password: data.password ?? null,
          telegram_id: data.telegram_id ?? null,
        })
        setCreateOpen(false)
        success(
          created.assigned_config_ids.length
            ? `«${data.username}» создан, привязано конфигов: ${created.assigned_config_ids.length}`
            : `«${data.username}» создан без конфигов`,
        )
        await reloadUsers()
        void navigate(`/users/${created.user.id}`, { replace: false })
        return
      }
      const created = await createProvisionedUser({
        username: data.username,
        client_base_name: data.client_base_name!,
        node_ids: data.node_ids!,
        protocols: data.protocols!,
        config_count: data.config_count!,
        config_quota: data.config_quota ?? null,
        access_until: data.access_until ?? null,
        panel_login_enabled: data.panel_login_enabled,
        password: data.password ?? null,
        telegram_id: data.telegram_id ?? null,
      })
      setCreateOpen(false)
      success(`Пользователь «${data.username}» создан — применяется план конфигов`)
      await reloadUsers()
      if (created.task_id) {
        trackBackgroundTask(created.task_id, {
          onComplete: (task) => {
            void reloadUsers()
            const outcome = provisionTaskOutcome(task, `План для «${data.username}» применён`)
            if (outcome.ok) success(outcome.message)
            else notifyError(outcome.message)
          },
          onError: (_task, message) => {
            void reloadUsers()
            notifyError(message)
          },
        })
      }
      void navigate(`/users/${created.user.id}`, { replace: false })
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка создания пользователя')
    }
  }

  const closeDetail = useCallback(() => {
    void navigate('/users', { replace: true })
  }, [navigate])

  const cardDirtyRef = useRef(false)
  const requestCloseDetail = () => {
    if (!cardDirtyRef.current) {
      closeDetail()
      return
    }
    confirm({
      title: 'Закрыть карточку?',
      description: 'План конфигов изменён, но не сохранён. Изменения будут потеряны.',
      confirmLabel: 'Закрыть без сохранения',
      destructive: true,
      onConfirm: closeDetail,
    })
  }

  const openDetail = useCallback(
    (id: number) => {
      void navigate(`/users/${id}`)
    },
    [navigate],
  )

  const detailId = useMemo(() => {
    if (!userId) return null
    const id = Number.parseInt(userId, 10)
    return Number.isFinite(id) && id > 0 ? id : null
  }, [userId])

  const performDeleteUser = async (user: DeletableUser, deleteConfigs: boolean) => {
    try {
      const result = await deleteProvisionedUser(user.id, deleteConfigs)
      success(
        deleteConfigs
          ? `Пользователь «${user.username}» удалён`
          : `Пользователь «${user.username}» удалён, конфиги переданы вам`,
      )
      setUsers((prev) => prev.filter((u) => u.id !== user.id))
      if (detailId === user.id) closeDetail()
      if (result.task_id) trackDeleteTask(result.task_id)
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && isUserDeleteNodesOffline(err.payload)) {
        setTransferOffer({ user, message: err.message })
        return
      }
      notifyError(err instanceof ApiError ? err.message : 'Ошибка удаления пользователя')
    }
  }

  const handleDeleteUser = (
    user: DeletableUser,
    opts?: { skipConfirm?: boolean; deleteConfigs?: boolean },
  ) => {
    const deleteConfigs = opts?.deleteConfigs ?? true
    if (opts?.skipConfirm) {
      void performDeleteUser(user, deleteConfigs)
      return
    }
    confirm({
      title: `Удалить пользователя «${user.username}»?`,
      description: (
        <>
          Аккаунт «<strong>{user.username}</strong>» будет удалён без возможности восстановления.
          Конфиги по плану панель удалит на серверах, конфиги вне плана перейдут вам.
        </>
      ),
      confirmLabel: 'Удалить',
      destructive: true,
      onConfirm: () => performDeleteUser(user, deleteConfigs),
    })
  }

  const handleRetryDelete = async (user: User) => {
    setCardBusyId(user.id)
    try {
      const result = await deleteProvisionedUser(user.id)
      success(`Удаление «${user.username}» запущено заново`)
      if (result.task_id) trackDeleteTask(result.task_id)
      await reloadUsers()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось повторить удаление')
    } finally {
      setCardBusyId(null)
    }
  }

  const handleSuspend = async (user: User, data: SuspendUserPayload) => {
    setCardBusyId(user.id)
    try {
      const updated = await suspendUser(user.id, data)
      if (updated.access_cascade_warning) warning(updated.access_cascade_warning)
      else success(`Доступ «${user.username}» приостановлен`)
      await reloadUsers()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось приостановить доступ')
    } finally {
      setCardBusyId(null)
    }
  }

  const handleResume = async (user: User) => {
    setCardBusyId(user.id)
    try {
      const updated = await resumeUser(user.id, { notify_telegram: true })
      if (updated.access_cascade_warning) warning(updated.access_cascade_warning)
      else success(`Доступ «${user.username}» возобновлён`)
      await reloadUsers()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось возобновить доступ')
    } finally {
      setCardBusyId(null)
    }
  }

  const performExtend = async (user: User, days: number) => {
    setCardBusyId(user.id)
    try {
      const updated = await extendUserAccess(user.id, days)
      if (updated?.access_cascade_warning) warning(updated.access_cascade_warning)
      else success(`Доступ «${user.username}» продлён на ${days} дн.`)
      await reloadUsers()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось продлить доступ')
    } finally {
      setCardBusyId(null)
    }
  }

  const handleExtend = (user: User, days: number) => {
    confirm({
      title: `Продлить доступ «${user.username}» на ${days} дн.?`,
      description: `Срок считается от текущей даты или от действующего срока, если он позже. Счётчик трафика обнулится, блок по лимиту снимется, недостающие конфиги панель создаст заново.`,
      confirmLabel: 'Продлить',
      onConfirm: () => performExtend(user, days),
    })
  }

  const performResetTraffic = async (user: User) => {
    setCardBusyId(user.id)
    try {
      await resetUserTrafficCounter(user.id)
      success(`Счётчик трафика «${user.username}» сброшен`)
      await reloadUsers()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сбросить счётчик трафика')
    } finally {
      setCardBusyId(null)
    }
  }

  const handleResetTraffic = (user: User) => {
    confirm({
      title: `Сбросить счётчик трафика «${user.username}»?`,
      description:
        'Счётчик обнулится и блок по лимиту трафика снимется — доступ вернётся, если он был закрыт из-за лимита.',
      confirmLabel: 'Сбросить',
      onConfirm: () => performResetTraffic(user),
    })
  }

  const handleChangeViewPrefs = (next: UsersCardViewPrefs) => {
    setViewPrefs(next)
    saveUsersCardViewPrefs(next)
  }

  const handleSelectOne = (id: number, checked: boolean) => {
    setSelectedIds((prev) =>
      checked ? (prev.includes(id) ? prev : [...prev, id]) : prev.filter((item) => item !== id),
    )
  }

  const handleSortChange = (key: SortKey) => {
    if (key === sortKey) {
      setSortDir(sortDir === 'asc' ? 'desc' : 'asc')
    } else {
      setSortKey(key)
      setSortDir('asc')
    }
  }

  const handleExportCsv = () => {
    const header = [
      'id',
      'username',
      'role',
      'is_active',
      'provision_state',
      'client_base_name',
      'config_count',
      'protocols',
      'nodes',
      'access_until',
      'telegram_id',
      'suspended_at',
      'suspend_reason',
      'traffic_limit_bytes',
      'traffic_limit_blocked',
      'traffic_consumed_bytes',
      'last_seen_at',
      'note',
      'panel_login_enabled',
      'can_create_configs',
      'can_manage_configs',
      'created_at',
    ]
    const esc = (value: unknown) => `"${String(value ?? '').replace(/"/g, '""')}"`
    const protocolsOf = (user: User) => (user.plan_protocols ?? []).join('|')
    const rows = filteredUsers.map((user) =>
      [
        user.id,
        user.username,
        user.role,
        user.is_active,
        user.provision_state ?? '',
        user.client_base_name ?? '',
        user.plan_config_count ?? '',
        protocolsOf(user),
        userNodeLabels(user, nodeLabelById).join('|'),
        user.access_until ?? '',
        user.telegram_id ?? '',
        user.suspended_at ?? '',
        user.suspend_reason ?? '',
        user.traffic_limit_bytes ?? '',
        user.traffic_limit_blocked ?? '',
        user.traffic_consumed_bytes ?? '',
        user.last_seen_at ?? '',
        user.note ?? '',
        user.panel_login_enabled ?? '',
        user.can_create_configs ?? '',
        user.can_manage_configs ?? '',
        user.created_at,
      ]
        .map(esc)
        .join(','),
    )
    const csv = [header.map((h) => `"${h}"`).join(','), ...rows].join('\n')
    triggerFileDownload(csv, `users-${new Date().toISOString().slice(0, 10)}.csv`)
    success(`CSV экспортирован: ${filteredUsers.length} ${pluralRu(filteredUsers.length, ['абонент', 'абонента', 'абонентов'])}` )
  }

  const handleSaveUser = async (
    userId: number,
    data: UserUpdatePayload,
    message?: string,
  ): Promise<boolean> => {
    try {
      const updated = await updateUser(userId, data)
      // PATCH возвращает UserResponse без вычисляемых полей списка — перечитываем список.
      await reloadUsers()
      success(message ?? `Данные «${updated.username}» сохранены`)
      return true
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения пользователя')
      return false
    }
  }

  if (!isAdmin) return <Navigate to="/" replace />

  if (loading) return <Spinner label="Загрузка пользователей…" />

  const requestsWord = pluralRu(requestsCount, ['заявка', 'заявки', 'заявок'])
  const requestsVerb =
    requestsCount % 10 === 1 && requestsCount % 100 !== 11 ? 'ждёт' : 'ждут'
  // Ошибка загрузки при пустом списке: это не «абонентов нет», а «данные не пришли».
  const loadFailed = loadError != null && users.length === 0

  return (
    <div className="space-y-4">
      {tab === 'users' && provisioningOn && requestsCount > 0 && (
        <button
          type="button"
          onClick={() => setRequestsOpen(true)}
          className="flex w-full items-center gap-3 rounded-xl border border-primary/30 bg-primary/5 px-4 py-3 text-left transition-colors hover:bg-primary/10"
        >
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/15 text-primary">
            <Ticket size={16} />
          </span>
          <span className="min-w-0 flex-1 text-sm">
            <b>{requestsCount}</b> {requestsWord} {requestsVerb} решения
            <span className="ml-2 font-medium text-primary">Открыть →</span>
          </span>
        </button>
      )}
      <PageSectionHeader
        card
        icon={Users}
        title="Абоненты"
        docsHref={DOCS.users}
        description={
          <>
            Абоненты VPN: сроки доступа, лимиты трафика и конфиги, привязанные к узлам.
            {provisioningOn
              ? ' Предоставление конфигов включено.'
              : ' Модуль выключен в Настройках → Разделы.'}
          </>
        }
        actions={
          tab === 'users' ? (
            <>
              {provisioningOn && (
                <ToolbarButton
                  variant="outline"
                  className="relative bg-card/80"
                  icon={<Ticket size={16} />}
                  label={requestsCount > 0 ? `Заявки (${requestsCount})` : 'Заявки'}
                  shortLabel="Заявки"
                  onClick={() => setRequestsOpen(true)}
                />
              )}
              {provisioningOn && (
                <ToolbarButton
                  variant="outline"
                  className="bg-card/80"
                  icon={<Layers size={16} />}
                  label="Шаблоны"
                  shortLabel="Шаблоны"
                  onClick={() => setPresetsOpen(true)}
                />
              )}
              {provisioningOn && (
                <ToolbarButton
                  variant="outline"
                  className="bg-card/80"
                  icon={<CalendarClock size={16} />}
                  label="Кулдаун"
                  shortLabel="Кулдаун"
                  onClick={() => setCooldownOpen(true)}
                />
              )}
              <ToolbarButton
                variant="outline"
                className="bg-card/80"
                icon={<Download size={16} />}
                label={`Экспорт CSV (${filteredUsers.length})`}
                shortLabel="CSV"
                onClick={handleExportCsv}
              />
              <ToolbarButton
                size="lg"
                variant="default"
                icon={<UserPlus size={18} />}
                label="Создать пользователя"
                shortLabel="Создать"
                onClick={() => setCreateOpen(true)}
                disabled={!provisioningOn}
              />
            </>
          ) : undefined
        }
      />

      <Tabs value={tab} onValueChange={(next) => setTab(next as UsersTab)} className="space-y-4">
        {availableTabs.length > 1 && (
          <TabsList className="flex h-auto w-full flex-wrap justify-start gap-1">
            <TabsTrigger value="users" className="gap-1.5">
              <Users size={14} />
              Абоненты
            </TabsTrigger>
            <TabsTrigger value="portal" className="gap-1.5">
              <Ticket size={14} />
              Портал и коды
            </TabsTrigger>
          </TabsList>
        )}

        <TabsContent value="users" className="space-y-4">
          {!loadFailed && (
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
              <MetricCard
                label="Всего"
                value={String(listMetrics.total)}
                sub={`${filteredUsers.length} на экране`}
                icon={Users}
                accent="cyan"
              />
              <MetricCard
                label="Активны"
                value={String(listMetrics.active24h)}
                sub="заходили за 24 часа"
                icon={Activity}
                accent="green"
              />
              <MetricCard
                label="С тарифом"
                value={String(listMetrics.withPlan)}
                sub="план конфигов на узлах"
                icon={Ticket}
                accent="green"
              />
              <MetricCard
                label="Срок / истекли"
                value={String(listMetrics.expiringOrExpired)}
                sub="истекают в 7 дней или уже истекли"
                icon={listMetrics.expiringOrExpired > 0 ? AlertTriangle : CalendarClock}
                accent={listMetrics.expiringOrExpired > 0 ? 'amber' : 'default'}
              />
              <MetricCard
                label="На паузе"
                value={String(listMetrics.suspended)}
                sub="приостановленный доступ"
                icon={PauseCircle}
                accent={listMetrics.suspended > 0 ? 'red' : 'default'}
              />
            </div>
          )}

          {loadFailed ? (
            <EmptyState
              icon={AlertTriangle}
              title="Не удалось загрузить абонентов"
              description={loadError ?? 'Сервер не вернул список.'}
              action={
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => void reloadUsers()}
                  disabled={reloading}
                >
                  {reloading ? 'Загружаем…' : 'Повторить'}
                </Button>
              }
              className="rounded-2xl border border-border/80 bg-card py-10 shadow-sm"
            />
          ) : (
            <div className="rounded-2xl border border-border/80 bg-card shadow-sm">
              <div className="h-1 rounded-t-2xl bg-gradient-to-r from-primary/80 via-primary/40 to-transparent" />
              <CardHeader className="border-b border-border/60 bg-muted/15 pb-4">
                <div className="flex flex-col gap-3">
                  <div>
                    <CardTitle className="flex items-center gap-2 text-base">
                      <Users size={18} />
                      Список абонентов
                    </CardTitle>
                    <CardDescription className="mt-1">
                      {filteredUsers.length > 0
                        ? `${users.length} ${pluralRu(users.length, ['пользователь', 'пользователя', 'пользователей'])} · ${filteredUsers.length} на экране`
                        : 'Абоненты не найдены'}
                    </CardDescription>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="relative min-w-[12rem] flex-1 basis-[18rem]">
                      <Search
                        className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                        aria-hidden
                      />
                      <Input
                        value={search}
                        onChange={(e) => setSearch(e.target.value)}
                        placeholder="Поиск по логину, TG, заметке…"
                        className="h-9 bg-background pl-9 pr-9"
                        aria-label="Поиск абонентов"
                      />
                      {search.trim() !== '' ? (
                        <button
                          type="button"
                          className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
                          onClick={() => setSearch('')}
                          title="Очистить поиск"
                        >
                          <X size={14} />
                        </button>
                      ) : null}
                    </div>
                    <div className="flex items-center gap-1">
                      <Select value={sortKey} onValueChange={(next) => setSortKey(next as SortKey)}>
                        <SelectTrigger
                          className="h-9 w-[10.5rem] shrink-0 max-md:min-h-[44px]"
                          aria-label="Сортировка"
                          title="Сортировка"
                        >
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {SORT_OPTIONS.map((option) => (
                            <SelectItem key={option.value} value={option.value}>
                              {option.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      <Button
                        type="button"
                        variant="outline"
                        size="icon"
                        className="size-9 shrink-0"
                        onClick={() => setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))}
                        aria-label={
                          sortDir === 'asc' ? 'Сортировать по убыванию' : 'Сортировать по возрастанию'
                        }
                        title={
                          sortDir === 'asc' ? 'Сортировать по убыванию' : 'Сортировать по возрастанию'
                        }
                      >
                        {sortDir === 'asc' ? <ArrowUp size={16} /> : <ArrowDown size={16} />}
                      </Button>
                    </div>
                    <div className="ml-auto flex items-center gap-1">
                      <Button
                        type="button"
                        variant={viewMode === 'cards' ? 'secondary' : 'ghost'}
                        size="icon"
                        className="size-9"
                        aria-pressed={viewMode === 'cards'}
                        aria-label="Вид карточками"
                        onClick={() => setViewMode('cards')}
                      >
                        <LayoutGrid size={16} />
                      </Button>
                      <Button
                        type="button"
                        variant={viewMode === 'table' ? 'secondary' : 'ghost'}
                        size="icon"
                        className="size-9"
                        aria-pressed={viewMode === 'table'}
                        aria-label="Вид таблицей"
                        onClick={() => setViewMode('table')}
                      >
                        <Table2 size={16} />
                      </Button>
                      {viewMode === 'cards' ? (
                        <UsersCardViewSettings prefs={viewPrefs} onChange={handleChangeViewPrefs} />
                      ) : null}
                    </div>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="space-y-4 p-4 sm:p-5">
                <div className="space-y-3 rounded-xl border border-dashed bg-muted/15 p-3 sm:sticky sm:top-14 sm:z-20 sm:bg-card/95 sm:backdrop-blur">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                        <Filter size={13} />
                        Статус
                      </span>
                      <UsersFilters
                        filter={filter}
                        onFilterChange={setFilter}
                        stale={stale}
                        onStaleChange={setStale}
                      />
                    </div>
                    {provisioningOn && filter !== 'deleting' && pagedUserIds.length > 0 ? (
                      <label className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
                        <Checkbox
                          checked={allPageSelected ? true : somePageSelected ? 'indeterminate' : false}
                          onCheckedChange={(checked) => {
                            const ids = new Set(pagedUserIds)
                            if (checked === true) {
                              setSelectedIds((prev) => {
                                const next = new Set(prev)
                                for (const id of ids) next.add(id)
                                return [...next]
                              })
                            } else {
                              setSelectedIds((prev) => prev.filter((id) => !ids.has(id)))
                            }
                          }}
                          aria-label="Выбрать всех на странице"
                        />
                        Выбрать всех на странице ({pagedUserIds.length})
                      </label>
                    ) : null}
                  </div>
                </div>

                {provisioningOn && filter !== 'deleting' && (
                  <UsersBulkBar
                    selectedCount={selectedIds.length}
                    filteredCount={filteredUsers.length}
                    busy={
                      backgroundTask?.task_type === 'bulk_user_nodes' &&
                      ['queued', 'running'].includes(backgroundTask.status)
                    }
                    task={backgroundTask?.task_type === 'bulk_user_nodes' ? backgroundTask : null}
                    onAction={(action) => setBulkDialog({ open: true, action })}
                    onDownloadReport={(taskId) => void handleDownloadReport(taskId)}
                    onBulkAction={() => setBulkActionOpen(true)}
                    onNotify={() => setNotifyOpen(true)}
                    notifyTaskId={notifyTaskId}
                    onDownloadNotifyReport={(id) => void handleDownloadNotifyReport(id)}
                  />
                )}

                {filteredUsers.length === 0 ? (
                  <EmptyState
                    icon={Users}
                    title={
                      filter === 'deleting' || (!search && filter === 'all' && stale == null)
                        ? 'Пока нет абонентов'
                        : 'Ничего не найдено'
                    }
                    description={
                      filter === 'deleting'
                        ? 'Нет абонентов, ожидающих удаления.'
                        : search || filter !== 'all' || stale != null
                          ? 'Измените фильтр или поисковый запрос'
                          : provisioningOn
                            ? 'Создайте первого абонента — панель сама выпустит конфиги на выбранных серверах.'
                            : 'Включите модуль «Абоненты» в настройках разделов, чтобы управлять абонентами VPN.'
                    }
                    className="py-10"
                    action={
                      provisioningOn && !search && filter === 'all' && stale == null ? (
                        <Button
                          type="button"
                          onClick={() => setCreateOpen(true)}
                          aria-label="Создать первого пользователя"
                        >
                          <UserPlus size={15} />
                          Создать пользователя
                        </Button>
                      ) : null
                    }
                  />
                ) : viewMode === 'table' ? (
                  <UsersTable
                    users={pagedUsers}
                    selectedIds={selectedIds}
                    onSelectChange={handleSelectOne}
                    onOpen={(user) => openDetail(user.id)}
                    onExtend={handleExtend}
                    onResetTraffic={(user) => void handleResetTraffic(user)}
                    onSuspend={(user) => setSuspendTarget(user)}
                    onResume={(user) => void handleResume(user)}
                    onDelete={(user) => void handleDeleteUser(user)}
                    onRetryDelete={(user) => void handleRetryDelete(user)}
                    onCreateKey={isEnabled('unlock_codes') ? (user) => setUnlockDialogUser(user) : undefined}
                    sortKey={sortKey}
                    sortDir={sortDir}
                    onSortChange={handleSortChange}
                    actionBusyId={cardBusyId}
                  />
                ) : (
                  <div className={cn('grid gap-3', gridColsClass(viewPrefs.gridCols))}>
                    {pagedUsers.map((u) => (
                      <SubscriberCard
                        key={u.id}
                        user={u}
                        selected={selectedIds.includes(u.id)}
                        showSelect={provisioningOn}
                        viewPrefs={viewPrefs}
                        actionBusy={cardBusyId === u.id}
                        onSuspend={() => setSuspendTarget(u)}
                        onResume={() => void handleResume(u)}
                        onDelete={() => void handleDeleteUser(u)}
                        onSelectChange={(checked) =>
                          setSelectedIds((prev) =>
                            checked ? [...prev, u.id] : prev.filter((id) => id !== u.id),
                          )
                        }
                        onOpen={() => openDetail(u.id)}
                        onResetTraffic={
                          u.traffic_limit_bytes && u.traffic_limit_bytes > 0
                            ? () => void handleResetTraffic(u)
                            : undefined
                        }
                        onCreateKey={
                          isEnabled('unlock_codes') ? () => setUnlockDialogUser(u) : undefined
                        }
                        onRetryDelete={
                          u.provision_state === 'pending_deletion'
                            ? () => void handleRetryDelete(u)
                            : undefined
                        }
                      />
                    ))}
                  </div>
                )}
                {filteredUsers.length > 0 && (
                  <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                    <div className="flex items-center gap-2">
                      <span>На странице</span>
                      <select
                        value={pageSize}
                        onChange={(e) => setPageSize(Number.parseInt(e.target.value, 10))}
                        className="h-8 max-md:min-h-[44px] rounded-md border border-input bg-background px-2 text-sm"
                        aria-label="Размер страницы"
                      >
                        {PAGE_SIZE_OPTIONS.map((n) => (
                          <option key={n} value={n}>
                            {n}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="flex items-center gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-8 max-md:min-w-[44px]"
                        onClick={() => setPage((p) => Math.max(0, p - 1))}
                        disabled={safePage <= 0}
                      >
                        ‹
                      </Button>
                      <span>
                        {safePage + 1} / {totalPages}
                      </span>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-8 max-md:min-w-[44px]"
                        onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
                        disabled={safePage >= totalPages - 1}
                      >
                        ›
                      </Button>
                    </div>
                  </div>
                )}
              </CardContent>
            </div>
          )}

          {!loadFailed && authUser?.role === 'admin' ? <SubscriberRulesPanel /> : null}
        </TabsContent>

        {portalTabAvailable && (
          <TabsContent value="portal" className="space-y-4">
            <Suspense fallback={<Spinner label="Загрузка портала…" className="py-8" />}>
              <SubscriptionPage embedded />
            </Suspense>
          </TabsContent>
        )}
      </Tabs>

      <AppDialog
        open={detailId != null}
        onOpenChange={(open) => {
          if (!open) requestCloseDetail()
        }}
        title="Профиль абонента"
        description="Доступ, конфиги и учётная запись"
        icon={UserRound}
        size="xl"
        bodyClassName="px-0 py-0"
      >
        {detailId != null ? (
          <UserCardView
            key={detailId}
            userId={detailId}
            onBack={closeDetail}
            onDirtyChange={(dirty) => {
              cardDirtyRef.current = dirty
            }}
            onSave={(id, data, message) => handleSaveUser(id, data, message)}
            onDelete={(user, options) =>
              void handleDeleteUser(user, { skipConfirm: true, deleteConfigs: options?.deleteConfigs })
            }
          />
        ) : null}
      </AppDialog>

      <ConfirmDialogHost dialogProps={confirmProps} />

      <ConfirmDialog
        open={transferOffer !== null}
        onOpenChange={(open) => {
          if (!open) setTransferOffer(null)
        }}
        title="Серверы недоступны"
        description={transferOffer?.message}
        confirmLabel="Передать конфиги мне"
        onConfirm={() => {
          const target = transferOffer?.user
          setTransferOffer(null)
          if (target) void handleDeleteUser(target, { skipConfirm: true, deleteConfigs: false })
        }}
      />

      {createOpen || approveReq !== null ? (
        <CreateUserDialog
          open={createOpen || approveReq !== null}
          onOpenChange={(next) => {
            setCreateOpen(next)
            if (!next) setApproveReq(null)
          }}
          adminUserId={authUser?.id}
          onCreate={handleCreate}
          approveRequest={approvePayload}
          onApproveRequest={handleApproveRequestViaDialog}
        />
      ) : null}

      {provisioningOn && (
        <BulkNodesDialog
          open={bulkDialog.open}
          onOpenChange={(open) => setBulkDialog((prev) => ({ ...prev, open }))}
          presetNodeId={bulkDialog.presetNodeId}
          presetAction={bulkDialog.action}
          selectedUserIds={selectedIds}
          listFilter={{
            state: filter,
            q: search,
            active: filter !== 'all' || search.trim() !== '' || stale != null,
            userIds: filteredUsers.map((u) => u.id),
          }}
          onStarted={handleBulkStarted}
        />
      )}

      {provisioningOn && (
        <BulkUsersActionDialog
          open={bulkActionOpen}
          onOpenChange={setBulkActionOpen}
          userIds={bulkTargetIds}
          explicitSelection={selectedIds.length > 0}
          onDone={() => {
            void reloadUsers()
            setSelectedIds([])
          }}
        />
      )}

      {provisioningOn && (
        <BulkUsersNotifyDialog
          open={notifyOpen}
          onOpenChange={setNotifyOpen}
          users={filteredUsers}
          selectedIds={selectedIds}
          onStarted={handleNotifyStarted}
        />
      )}

      {suspendTarget && (
        <SuspendUserDialog
          open
          onOpenChange={(open) => {
            if (!open) setSuspendTarget(null)
          }}
          username={suspendTarget.username}
          busy={cardBusyId === suspendTarget.id}
          onConfirm={(data) => void handleSuspend(suspendTarget, data)}
        />
      )}


      {unlockDialogUser && (
        <UnlockCodeCreateDialog
          open={unlockDialogUser != null}
          onOpenChange={(open) => {
            if (!open) setUnlockDialogUser(null)
          }}
          availableProtocols={unlockProtocols}
          initialProtocols={unlockProtocols}
          boundUser={{ id: unlockDialogUser.id, username: unlockDialogUser.username }}
          telegramBound={Boolean(unlockDialogUser.telegram_id)}
          targetUserId={unlockDialogUser.id}
          onCreated={() => void reloadUsers()}
        />
      )}

      <AccessCooldownDialog open={cooldownOpen} onOpenChange={setCooldownOpen} />

      {provisioningOn && <PresetsDialog open={presetsOpen} onOpenChange={setPresetsOpen} />}

      {provisioningOn && (
        <AccessRequestsDialog
          open={requestsOpen}
          onOpenChange={(open) => {
            setRequestsOpen(open)
            if (!open) setFocusRequestId(null)
          }}
          focusRequestId={focusRequestId}
          onCountChange={handleRequestsCount}
          onUsersChanged={handleUsersChanged}
          onApproveNewUser={(request) => {
            setRequestsOpen(false)
            setFocusRequestId(null)
            setApproveReq(request)
          }}
        />
      )}
    </div>
  )
}

const PROVISION_POLL_BASE_MS = 1500
const PROVISION_POLL_MAX_MS = 60_000
const PROVISION_POLL_MAX_ATTEMPTS = 40

function nextPollDelayMs(attempt: number): number {
  return Math.min(PROVISION_POLL_BASE_MS * 2 ** attempt, PROVISION_POLL_MAX_MS)
}

/** Карточка абонента внутри диалога (маршрут /users/:id). */
function UserCardView({
  userId,
  onBack,
  onDirtyChange,
  onSave,
  onDelete,
}: {
  userId: number
  onBack: () => void
  onDirtyChange: (dirty: boolean) => void
  onSave: (
    id: number,
    data: Partial<UserUpdatePayload>,
    message?: string,
  ) => boolean | void | Promise<boolean | void>
  onDelete: (user: UserProvisionSummary, options?: { deleteConfigs?: boolean }) => void
}) {
  const [card, setCard] = useState<UserProvisioningCard | null>(null)
  const [loading, setLoading] = useState(true)
  const [pollError, setPollError] = useState<string | null>(null)
  const { error: notifyError } = useNotifications()
  const requestSeqRef = useRef(0)
  const cardRef = useRef<UserProvisioningCard | null>(null)

  useEffect(() => {
    cardRef.current = card
  }, [card])

  const load = useCallback(
    async (opts?: { silent?: boolean }) => {
      const seq = ++requestSeqRef.current
      if (!opts?.silent) {
        setLoading(true)
        setCard(null)
      }
      try {
        const data = await getProvisioning(userId)
        if (seq !== requestSeqRef.current) return
        setCard(data)
        setPollError(null)
      } catch (err) {
        if (seq !== requestSeqRef.current) return
        const message = err instanceof ApiError ? err.message : 'Не удалось загрузить карточку'
        setPollError(message)
        if (!opts?.silent) {
          notifyError(message)
          onBack()
        }
      } finally {
        if (!opts?.silent && seq === requestSeqRef.current) setLoading(false)
      }
    },
    [userId, notifyError, onBack],
  )

  useEffect(() => {
    void load()
    return () => {
      requestSeqRef.current += 1
    }
  }, [load])

  const provisionState = card?.user.provision_state
  const lastTaskStatus = card?.last_task?.status ?? null

  useEffect(() => {
    if (provisionState !== 'pending') return
    // Опрашиваем только пока реально идёт задача: pending без задачи не «применяется».
    if (lastTaskStatus !== 'queued' && lastTaskStatus !== 'running') return
    let cancelled = false
    let timer: number | undefined
    const run = async () => {
      for (let attempt = 0; attempt < PROVISION_POLL_MAX_ATTEMPTS; attempt += 1) {
        await new Promise((resolve) => {
          timer = window.setTimeout(resolve, nextPollDelayMs(attempt))
        })
        if (cancelled) return
        if (isDocumentHidden()) continue
        await load({ silent: true })
        if (cancelled) return
        if (cardRef.current?.user.provision_state !== 'pending') return
      }
    }
    void run()
    return () => {
      cancelled = true
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [provisionState, lastTaskStatus, load])

  if (loading) return <Spinner label="Загрузка карточки…" className="py-16" />
  if (!card) return null

  return (
    <div className="space-y-3">
      {pollError && <p className="text-xs text-destructive">{pollError}</p>}
      <UserCard
        card={card}
        onSave={async (id, data, message) => {
          const ok = await onSave(id, data, message)
          if (ok !== false) await load({ silent: true })
          return ok
        }}
        onDelete={onDelete}
        onRefresh={() => void load({ silent: true })}
        onDirtyChange={onDirtyChange}
      />
    </div>
  )
}
