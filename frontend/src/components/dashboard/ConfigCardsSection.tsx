import { deviceName } from './ClientDevice'
import { BulkIcon, Days } from '@/components/shared/RelayOverlays'
import {
  ApiError,
  bulkConfigOp,
  createConfigTag,
  deleteConfig,
  deleteConfigTag,
  getConfigTags,
  getOpenVpnGroup,
  setOpenVpnGroup,
} from '@/api/client'
import ClientActionsDialog from '@/components/dashboard/ClientActionsDialog'
import ConfigCard from '@/components/dashboard/ConfigCard'
import ConfigCardViewSettings from '@/components/dashboard/ConfigCardViewSettings'
import ConfigOwnerSelect from '@/components/dashboard/ConfigOwnerSelect'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import EmptyState from '@/components/ui/EmptyState'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useProgress } from '@/context/ProgressContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import {
  CLIENTS_TRAFFIC_PERIOD_OPTIONS,
  type ClientsTrafficPeriod,
} from '@/lib/clientsTrafficPeriod'
import {
  configMatchesTab,
  getConfigLocalIp,
  getPolicyForConfig,
  isConfigConnected,
  matchesFilter,
  matchesPresenceFilter,
  type ClientConnectionMap,
  type ClientFilter,
  type ClientPresenceFilter,
  type ProtocolTab,
} from '@/lib/configCardUtils'
import { copyText } from '@/lib/clipboard'
import { protocolLabel, protocolModuleLabel } from '@/lib/vpnTypes'
import { configOwnerCandidates } from '@/lib/configOwners'
import { parseBulkActionDays } from '@/lib/bulkConfigOps'
import { bulkRetryIds, describeBulkConfigOpTask } from '@/lib/bulkConfigOpTask'
import {
  copyConfigPortalLink,
  permanentBlockConfig,
  tempBlockConfig,
  unblockConfig,
} from '@/lib/configAccessOps'
import {
  DEFAULT_CONFIG_CARD_VIEW_PREFS,
  gridColsClass,
  loadConfigCardViewPrefs,
  saveConfigCardViewPrefs,
  type ConfigCardViewPrefs,
} from '@/lib/configCardViewPrefs'
import { cn } from '@/lib/utils'
import type {
  ClientPoliciesResponseEntry,
  ConfigTag,
  OpenVpnGroupOption,
  User,
  UserRole,
  VisibleVpnProfilesPolicy,
  VpnConfig,
} from '@/types'
import { ChevronDown, FileKey, LayoutGrid, List, Search, SlidersHorizontal, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'

interface ConfigCardsSectionProps {
  protocol?: string | null
  onProtocolChange?: (protocol: string) => void
  configs: VpnConfig[]
  activeNodeId?: number | null
  activeNodeName?: string
  policies: Record<string, ClientPoliciesResponseEntry>
  policiesError?: string | null
  visibilityPolicy: VisibleVpnProfilesPolicy | null
  userRole: UserRole
  currentUserId?: number
  canManageConfigs: boolean
  ownerCandidates?: User[]
  connectionMap?: ClientConnectionMap | null
  filesLoading?: boolean
  trafficPeriod: ClientsTrafficPeriod
  onTrafficPeriodChange: (period: ClientsTrafficPeriod) => void
  onRefresh: () => Promise<void>
  onDownload: (config: VpnConfig, path: string, filename: string) => Promise<void>
  onNotifySuccess: (msg: string) => void
  onNotifyWarning: (msg: string) => void
  onNotifyError: (msg: string) => void
}

/** Вкладки идут отдельно по модулям: WG и AWG 1.5 управляются раздельно. */
const TAB_ORDER: ProtocolTab[] = ['openvpn', 'amneziawg2', 'amneziawg', 'wireguard']

/** «Все» — вид списка, а не протокол: карточка считает статус по своему протоколу. */
type ListTab = 'all' | ProtocolTab

function tabLabel(tab: ListTab): string {
  return tab === 'all' ? 'Все' : protocolModuleLabel(tab)
}

const TERM_FILTERS: { value: ClientFilter; label: string }[] = [
  { value: 'all', label: 'Любой' },
  { value: 'active', label: 'Активные' },
  { value: 'expiring', label: 'Истекают' },
  { value: 'expired', label: 'Истекшие' },
]

const PRESENCE_FILTERS: { value: ClientPresenceFilter; label: string }[] = [
  { value: 'all', label: 'Любое' },
  { value: 'online', label: 'Онлайн' },
  { value: 'offline', label: 'Офлайн' },
  { value: 'blocked', label: 'Заблокированные' },
]

function FilterGroup<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string
  options: { value: T; label: string }[]
  value: T
  onChange: (value: T) => void
}) {
  return (
    <div role="group" aria-label={label} className="min-w-0">
      <p className="mb-2 text-xs font-medium text-muted-foreground">{label}</p>
      <div className="flex flex-wrap gap-1.5">
        {options.map((option) => (
          <Button
            key={option.value}
            type="button"
            size="sm"
            variant="outline"
            aria-pressed={value === option.value}
            onClick={() => onChange(option.value)}
            className={cn(
              'h-8 text-xs font-medium max-md:h-11',
              value === option.value && 'border-primary/60 bg-primary/10 text-primary hover:bg-primary/15 hover:text-primary',
            )}
          >
            {option.label}
          </Button>
        ))}
      </div>
    </div>
  )
}

type ConfirmAction = 'delete' | 'block' | 'unblock' | null
type BulkAction = 'block_temp' | 'unblock' | 'delete' | 'renew_cert' | 'change_owner' | null
function bulkTarget({ id, client_name, vpn_type, owner_id, created_at, updated_at }: VpnConfig) {
  return { id, client_name, vpn_type, owner_id, created_at, updated_at }
}

interface BulkPlan {
  retryOf?: string
  action: NonNullable<BulkAction>
  nodeId: number
  nodeName: string
  targets: ReturnType<typeof bulkTarget>[]
  skipped: number
}

function planMatches(plan: BulkPlan, configs: VpnConfig[]) {
  const targets = new Map(plan.targets.map((target) => [target.id, target]))
  const names = new Set(plan.targets.map((target) => target.client_name.toLowerCase()))
  let matched = 0
  for (const config of configs) {
    const target = targets.get(config.id)
    if (!target) {
      // Передача владельцу затрагивает все протоколы клиента на этом узле.
      if (plan.action === 'change_owner' && names.has(config.client_name.toLowerCase())) return false
      continue
    }
    if (config.on_active_node === false || target.client_name !== config.client_name ||
        target.vpn_type !== config.vpn_type || target.owner_id !== config.owner_id ||
        target.created_at !== config.created_at || target.updated_at !== config.updated_at) return false
    matched++
  }
  return matched === targets.size
}
type LoadingKey = `${number}-${'download' | 'block' | 'unblock' | 'delete' | 'portal-copy'}` | null

function useVisibleTabs(visibilityPolicy: VisibleVpnProfilesPolicy | null, userRole: UserRole): ProtocolTab[] {
  const { isEnabled } = useFeatureModules()
  // Стабильная ссылка: от списка вкладок зависит фильтрация всех клиентов.
  return useMemo(() => TAB_ORDER.filter((tab) => {
    if (userRole !== 'admin') {
      if (!visibilityPolicy) return false
      if (!visibilityPolicy.protocols.includes(tab)) return false
      if (tab === 'openvpn' && visibilityPolicy.openvpn_groups.length === 0) return false
    }
    if (tab === 'openvpn') return isEnabled('openvpn')
    if (tab === 'amneziawg2') return isEnabled('awg2')
    if (tab === 'amneziawg') return isEnabled('amneziawg')
    return isEnabled('wireguard')
  }), [isEnabled, userRole, visibilityPolicy])
}

const CARDS_STEP = 30

const BULK_VERB: Record<Exclude<BulkAction, null>, string> = {
  block_temp: 'Заблокировать',
  unblock: 'Разблокировать',
  renew_cert: 'Продлить',
  change_owner: 'Сменить владельца',
  delete: 'Удалить',
}

function searchText(config: VpnConfig): string {
  return [config.client_name, config.description, config.owner_username, config.local_ip, deviceName(config)].join('\n').toLowerCase()
}

export default function ConfigCardsSection(props: ConfigCardsSectionProps) {
  // При смене узла закрываем и подтверждения, даже если на новом узле совпали ID.
  return <NodeConfigCards key={props.activeNodeId} {...props} />
}

function NodeConfigCards({
  activeNodeId,
  activeNodeName,
  protocol,
  onProtocolChange,
  configs,
  policies,
  policiesError = null,
  visibilityPolicy,
  userRole,
  currentUserId,
  canManageConfigs,
  ownerCandidates = [],
  connectionMap = null,
  filesLoading = false,
  trafficPeriod,
  onTrafficPeriodChange,
  onRefresh,
  onDownload,
  onNotifySuccess,
  onNotifyWarning,
  onNotifyError,
}: ConfigCardsSectionProps) {
  const { isEnabled } = useFeatureModules()
  const haReplicaReadonly = useHaReplicaReadonly()
  const { trackBackgroundTask } = useProgress()
  const trafficLinkEnabled = isEnabled('traffic_sync')
  const clientPortalEnabled = isEnabled('client_portal')
  const visibleTabs = useVisibleTabs(visibilityPolicy, userRole)
  const listTabs = useMemo<ListTab[]>(
    () => (visibleTabs.length > 1 ? ['all', ...visibleTabs] : visibleTabs),
    [visibleTabs],
  )
  // Закладка может указывать на скрытый или отключённый протокол.
  const activeTab = listTabs.find((tab) => tab === protocol) ?? listTabs[0] ?? 'openvpn'
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<ClientFilter>('all')
  const [presenceFilter, setPresenceFilter] = useState<ClientPresenceFilter>('all')
  const [profileFirst, setProfileFirst] = useState(false)
  const [selectedConfigId, setSelectedConfigId] = useState<number | null>(null)
  const [selectedTab, setSelectedTab] = useState<ProtocolTab>('openvpn')
  const [confirmAction, setConfirmAction] = useState<ConfirmAction>(null)
  const [confirmTarget, setConfirmTarget] = useState<VpnConfig | null>(null)
  const [blockDays, setBlockDays] = useState('7')
  const [actionBusy, setActionBusy] = useState(false)
  const [loadingAction, setLoadingAction] = useState<LoadingKey>(null)
  const [openvpnGroup, setOpenvpnGroup] = useState('GROUP_UDP\\TCP')
  const [openvpnGroupOptions, setOpenvpnGroupOptions] = useState<OpenVpnGroupOption[]>([])
  const [groupBusy, setGroupBusy] = useState(false)
  const [allTags, setAllTags] = useState<ConfigTag[]>([])
  const [tagFilterIds, setTagFilterIds] = useState<number[]>([])
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const [bulkPlan, setBulkPlan] = useState<BulkPlan | null>(null)
  const [retries, setRetries] = useState<Array<{ plan: BulkPlan; days: string; ownerId: number | null }>>([])
  const dismissRetry = (id: string) => setRetries((prev) => prev.filter(({ plan }) => plan.retryOf !== id))
  const bulkAction = bulkPlan?.action
  const [bulkDays, setBulkDays] = useState('7')
  const [bulkOwnerId, setBulkOwnerId] = useState<number | null>(null)
  const [bulkBusy, setBulkBusy] = useState(false)
  const [newTagName, setNewTagName] = useState('')
  const [tagToDelete, setTagToDelete] = useState<ConfigTag | null>(null)
  const [viewPrefs, setViewPrefs] = useState<ConfigCardViewPrefs>(DEFAULT_CONFIG_CARD_VIEW_PREFS)

  useEffect(() => {
    setViewPrefs(loadConfigCardViewPrefs())
  }, [])

  const handleViewPrefsChange = (next: ConfigCardViewPrefs) => {
    setViewPrefs(next)
    saveConfigCardViewPrefs(next)
  }
  const [tagDeleteBusy, setTagDeleteBusy] = useState(false)

  const isAdmin = userRole === 'admin'
  const openvpnTabEnabled = visibleTabs.includes('openvpn')
  // The dialog follows the refreshed list instead of a snapshot taken at click time.
  const selectedConfig = useMemo(
    () => (selectedConfigId == null ? null : configs.find((c) => c.id === selectedConfigId) ?? null),
    [configs, selectedConfigId],
  )

  useEffect(() => {
    if (!openvpnTabEnabled) return
    void getOpenVpnGroup()
      .then((state) => {
        setOpenvpnGroup(state.group)
        setOpenvpnGroupOptions(state.options)
      })
      .catch(() => {
        /* group selector is optional; ignore load errors */
      })
  }, [openvpnTabEnabled])

  useEffect(() => {
    if (!isAdmin) return
    let cancelled = false
    void getConfigTags()
      .then((tags) => {
        if (!cancelled) setAllTags(tags)
      })
      .catch((err) => {
        if (!cancelled) {
          setAllTags([])
          onNotifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки тегов')
        }
      })
    return () => {
      cancelled = true
    }
  }, [configs, isAdmin, onNotifyError])

  // Один и тот же WireGuard-клиент есть на вкладках WG и AWG 1.5; в «Все» он стоит один раз.
  const primaryTab = useCallback(
    (config: VpnConfig): ProtocolTab | undefined => visibleTabs.find((tab) => configMatchesTab(config, tab)),
    [visibleTabs],
  )

  const filteredByTab = useMemo(() => {
    const q = search.trim().toLowerCase()
    const tagged = new Set(tagFilterIds)
    const base = configs
      .filter((c) => tagged.size === 0 || (c.tags ?? []).some((tag) => tagged.has(tag.id)))
      .filter((c) => !q || searchText(c).includes(q))
      .filter((c) => matchesFilter(c, filter, getPolicyForConfig(c, policies)))
      .sort((a, b) => a.client_name.localeCompare(b.client_name, 'ru'))
    const present = (c: VpnConfig, tab: ProtocolTab) =>
      matchesPresenceFilter(
        c,
        tab,
        presenceFilter,
        getPolicyForConfig(c, policies),
        connectionMap,
        tab === 'openvpn' ? openvpnGroup : null,
      )
    const result = {} as Record<ListTab, VpnConfig[]>
    for (const tab of TAB_ORDER) {
      result[tab] = base.filter((c) => configMatchesTab(c, tab) && present(c, tab))
    }
    result.all = base.filter((c) => {
      const tab = primaryTab(c)
      return tab != null && present(c, tab)
    })
    return result
  }, [configs, search, filter, presenceFilter, policies, tagFilterIds, connectionMap, openvpnGroup, primaryTab])

  const panelFilterCount =
    (filter !== 'all' ? 1 : 0) + (presenceFilter !== 'all' ? 1 : 0) + (tagFilterIds.length > 0 ? 1 : 0)
  const filtersActive =
    search.trim() !== '' || filter !== 'all' || presenceFilter !== 'all' || tagFilterIds.length > 0
  const resetFilters = () => {
    setSearch('')
    setFilter('all')
    setPresenceFilter('all')
    setTagFilterIds([])
  }

  const [visibleCount, setVisibleCount] = useState(CARDS_STEP)
  useEffect(() => {
    setVisibleCount(CARDS_STEP)
  }, [activeTab, search, filter, presenceFilter, tagFilterIds])

  const activeCount = filteredByTab[activeTab]?.length ?? 0

  const copyName = async (name: string) => {
    try {
      if (!(await copyText(name))) throw new Error('copy')
      onNotifySuccess(`Имя «${name}» скопировано`)
    } catch {
      onNotifyError('Не удалось скопировать имя')
    }
  }

  const setCardLoading = (
    configId: number,
    action: 'download' | 'block' | 'unblock' | 'delete' | 'portal-copy' | null,
  ) => {
    setLoadingAction(action ? `${configId}-${action}` : null)
  }

  const copyPortalLink = async (config: VpnConfig) => {
    setCardLoading(config.id, 'portal-copy')
    try {
      const result = await copyConfigPortalLink(config.client_name)
      onNotifySuccess(
        result.copied
          ? 'Ссылка портала скопирована'
          : 'Ссылка портала создана — скопируйте её вручную',
      )
    } catch (err) {
      onNotifyError(err instanceof ApiError ? err.message : 'Ошибка ссылки портала')
    } finally {
      setCardLoading(config.id, null)
    }
  }

  const handleCardDownload = async (config: VpnConfig, path: string, filename: string) => {
    setCardLoading(config.id, 'download')
    try {
      await onDownload(config, path, filename)
    } catch (err) {
      onNotifyError(err instanceof ApiError ? err.message : 'Ошибка скачивания')
    } finally {
      setCardLoading(config.id, null)
    }
  }

  const openConfirm = (action: ConfirmAction, config: VpnConfig) => {
    setConfirmAction(action)
    setConfirmTarget(config)
    if (action === 'block') setBlockDays('7')
  }

  const closeConfirm = () => {
    setConfirmAction(null)
    setConfirmTarget(null)
  }

  const runConfirm = async () => {
    if (!confirmTarget || !confirmAction) return
    setActionBusy(true)
    setCardLoading(confirmTarget.id, confirmAction)
    try {
      const name = confirmTarget.client_name

      if (confirmAction === 'delete') {
        await deleteConfig(confirmTarget.id)
        onNotifySuccess(`${targetProtocol} клиента «${name}» удалён`)
        if (selectedConfigId === confirmTarget.id) setSelectedConfigId(null)
        closeConfirm()
        await onRefresh()
        return
      }

      if (confirmAction === 'unblock') {
        await unblockConfig(confirmTarget)
        onNotifySuccess(`${targetProtocol} клиента «${name}»: блокировка снята`)
        closeConfirm()
        await onRefresh()
        return
      }

      if (confirmAction === 'block') {
        const days = Number.parseInt(blockDays, 10)
        if (!Number.isFinite(days) || days < 1 || days > 3650) {
          onNotifyError('Срок блокировки: от 1 до 3650 дней')
          return
        }
        if (days >= 3650) {
          await permanentBlockConfig(confirmTarget)
          onNotifySuccess(`${targetProtocol} клиента «${name}» заблокирован, пока вы не снимете блокировку`)
        } else {
          await tempBlockConfig(confirmTarget, days)
          onNotifySuccess(`${targetProtocol} клиента «${name}» заблокирован на ${days} дн.`)
        }
        closeConfirm()
        await onRefresh()
      }
    } catch (err) {
      onNotifyError(err instanceof ApiError ? err.message : 'Ошибка выполнения действия')
    } finally {
      setActionBusy(false)
      setCardLoading(confirmTarget?.id ?? 0, null)
    }
  }

  const getCardLoading = (
    configId: number,
  ): 'download' | 'block' | 'unblock' | 'delete' | 'portal-copy' | null => {
    if (!loadingAction?.startsWith(`${configId}-`)) return null
    return loadingAction.split('-').slice(1).join('-') as
      | 'download'
      | 'block'
      | 'unblock'
      | 'delete'
      | 'portal-copy'
  }

  const handleOpenVpnGroupChange = async (group: string) => {
    if (group === openvpnGroup || groupBusy) return
    setGroupBusy(true)
    try {
      const state = await setOpenVpnGroup(group)
      setOpenvpnGroup(state.group)
      setOpenvpnGroupOptions(state.options)
      await onRefresh()
      onNotifySuccess('Группа OpenVPN обновлена')
    } catch (err) {
      onNotifyError(err instanceof ApiError ? err.message : 'Ошибка смены группы OpenVPN')
    } finally {
      setGroupBusy(false)
    }
  }

  const toggleTagFilter = (tagId: number) => {
    setTagFilterIds((prev) =>
      prev.includes(tagId) ? prev.filter((id) => id !== tagId) : [...prev, tagId],
    )
  }

  const handleCreateTag = async () => {
    const name = newTagName.trim()
    if (!name) return
    try {
      const tag = await createConfigTag({ name })
      setAllTags((prev) => [...prev, tag].sort((a, b) => a.name.localeCompare(b.name, 'ru')))
      setNewTagName('')
      onNotifySuccess(`Тег «${name}» создан`)
    } catch (err) {
      onNotifyError(err instanceof ApiError ? err.message : 'Ошибка создания тега')
    }
  }

  const handleDeleteTag = async () => {
    if (!tagToDelete) return
    const deletedName = tagToDelete.name
    setTagDeleteBusy(true)
    try {
      await deleteConfigTag(tagToDelete.id)
      setAllTags((prev) => prev.filter((t) => t.id !== tagToDelete.id))
      setTagFilterIds((prev) => prev.filter((id) => id !== tagToDelete.id))
      setTagToDelete(null)
      await onRefresh()
      onNotifySuccess(`Тег «${deletedName}» удалён`)
    } catch (err) {
      onNotifyError(err instanceof ApiError ? err.message : 'Ошибка удаления тега')
    } finally {
      setTagDeleteBusy(false)
    }
  }

  const toggleSelected = (configId: number, checked: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (checked) next.add(configId)
      else next.delete(configId)
      return next
    })
  }

  const selectAllVisible = () => {
    const visible = filteredByTab[activeTab] ?? []
    setSelectedIds(new Set(visible.map((c) => c.id)))
  }

  const clearSelection = () => setSelectedIds(new Set())

  const openBulkAction = (action: Exclude<BulkAction, null>) => {
    if (!activeNodeId || haReplicaReadonly || !isAdmin) return
    const targets = action === 'renew_cert' ? certificateTargets : selectedConfigs
    setBulkPlan({
      action,
      nodeId: activeNodeId,
      nodeName: activeNodeName || `№${activeNodeId}`,
      targets: targets.map(bulkTarget),
      skipped: selectedConfigs.length - targets.length,
    })
    if (action === 'renew_cert' || action === 'block_temp') {
      setBulkDays(action === 'renew_cert' ? '365' : '7')
    }
    if (action === 'change_owner' && bulkOwnerId == null) {
      const firstOwner = configOwnerCandidates(ownerCandidates)[0]
      if (firstOwner) setBulkOwnerId(firstOwner.id)
    }
  }

  // Выбранные клиенты, которых синхронизация уже убрала из списка, в действие не попадают.
  const selectedConfigs = useMemo(() => configs.filter((c) => selectedIds.has(c.id)), [configs, selectedIds])
  const certificateTargets = selectedConfigs.filter((c) => c.vpn_type === 'openvpn')
  const bulkTargets = bulkPlan?.targets ?? []
  const skippedCount = bulkPlan?.skipped ?? 0
  const stalePlan = bulkPlan && (!isAdmin || haReplicaReadonly || bulkPlan.nodeId !== activeNodeId ||
    !planMatches(bulkPlan, configs))
  const visibleIds = new Set(filteredByTab[activeTab].slice(0, visibleCount).map((c) => c.id))
  const hiddenTargets = bulkTargets.filter((c) => !visibleIds.has(c.id)).length
  const hiddenSelected = selectedConfigs.filter((c) => !visibleIds.has(c.id)).length

  const runBulkAction = async () => {
    if (!bulkPlan || !bulkAction || stalePlan || bulkBusy) return
    if (!bulkTargets.length) {
      onNotifyError('Отметьте клиентов галочками')
      return
    }
    if (bulkAction === 'change_owner' && !configOwnerCandidates(ownerCandidates).some((o) => o.id === bulkOwnerId)) {
      onNotifyError('Выберите нового владельца')
      return
    }
    const days = parseBulkActionDays(bulkDays)
    if ((bulkAction === 'block_temp' || bulkAction === 'renew_cert') && days == null) {
      onNotifyError(
        bulkAction === 'renew_cert'
          ? 'Срок сертификата: от 1 до 3650 дней'
          : 'Срок блокировки: от 1 до 3650 дней',
      )
      return
    }
    setBulkBusy(true)
    try {
      const resp = await bulkConfigOp({
        operation: bulkAction,
        expected: { node_id: bulkPlan.nodeId, targets: bulkTargets },
        config_ids: bulkTargets.map((c) => c.id),
        tag_ids: [],
        block_days: bulkAction === 'block_temp' ? days ?? undefined : undefined,
        renew_cert_days: bulkAction === 'renew_cert' ? days ?? undefined : undefined,
        owner_id: bulkAction === 'change_owner' ? bulkOwnerId ?? undefined : undefined,
      })
      setBulkPlan(null)
      if (bulkPlan.retryOf) dismissRetry(bulkPlan.retryOf)
      else clearSelection()
      trackBackgroundTask(resp.task_id, {
        onComplete: (task) => {
          const ids = bulkRetryIds(task, { ...bulkPlan, taskId: resp.task_id })
          if (!ids) {
            onNotifyWarning(`${bulkPlan.nodeName}: результат неполный или не совпадает с выбором. Проверьте профили на узле перед повтором.`)
            void onRefresh()
            return
          }
          if (ids.size) {
            const targets = bulkTargets.filter((target) => ids.has(target.id))
            setRetries((prev) => [...prev, {
              plan: { ...bulkPlan, targets, skipped: 0, retryOf: resp.task_id },
              days: bulkDays,
              ownerId: bulkOwnerId,
            }])
          }
          const notice = describeBulkConfigOpTask(task)
          if (notice.type === 'success') onNotifySuccess(notice.message)
          else if (notice.type === 'warning') onNotifyWarning(notice.message)
          else onNotifyError(notice.message)
          void onRefresh()
        },
        onError: (task, message) => {
          onNotifyError(`${bulkPlan.nodeName}: ${task?.error || message}. Проверьте состояние профилей перед повтором.`)
          void onRefresh()
        },
      })
      onNotifySuccess('Массовая операция запущена')
    } catch (err) {
      setBulkPlan(null)
      if (bulkPlan.retryOf) dismissRetry(bulkPlan.retryOf)
      else clearSelection()
      const refused = err instanceof ApiError && err.status >= 400 && err.status < 500 && err.status !== 408
      onNotifyError(refused ? err.message : 'Неизвестно, запущена ли операция. Проверьте задачи и профили перед повтором.')
      void onRefresh()
    } finally {
      setBulkBusy(false)
    }
  }

  const selectedCount = selectedConfigs.length

  const foundElsewhere = (tab: ListTab) => {
    if (tab === 'all') return ''
    const other = visibleTabs.filter((t) => t !== tab && filteredByTab[t].length > 0)
    return other.length
      ? `Найдено на других вкладках: ${other.map((t) => `${tabLabel(t)} (${filteredByTab[t].length})`).join(', ')}`
      : ''
  }

  const targetProtocol = confirmTarget ? protocolLabel(confirmTarget.vpn_type) : ''
  const otherProtocols = confirmTarget
    ? [
        ...new Set(
          configs
            .filter(
              (c) =>
                c.vpn_type !== confirmTarget.vpn_type &&
                c.client_name.toLowerCase() === confirmTarget.client_name.toLowerCase(),
            )
            .map((c) => protocolLabel(c.vpn_type)),
        ),
      ]
    : []
  const otherProtocolsNote = otherProtocols.length
    ? ` Остальное у этого клиента не изменится: ${otherProtocols.join(', ')}.`
    : ''

  const bulkButtons: { action: Exclude<BulkAction, null>; label: string }[] = [
    { action: 'block_temp', label: 'Заблокировать' },
    { action: 'unblock', label: 'Разблокировать' },
    ...(certificateTargets.length > 0
      ? [{ action: 'renew_cert' as const, label: 'Продлить сертификат' }]
      : []),
    ...(ownerCandidates.length > 0 ? [{ action: 'change_owner' as const, label: 'Сменить владельца' }] : []),
    { action: 'delete', label: 'Удалить' },
  ]

  const listView = viewPrefs.gridCols === '1'
  const trafficPeriodLabel = CLIENTS_TRAFFIC_PERIOD_OPTIONS.find((o) => o.value === trafficPeriod)?.label

  return (
    <>
      {isAdmin && retries.map(({ plan, days, ownerId }) => (
        <div key={plan.retryOf} role="status" className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border p-3 text-sm">
          <span className="min-w-0 break-words">
            {plan.nodeName} · {BULK_VERB[plan.action]} · доступно для повтора: {plan.targets.length}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={haReplicaReadonly || bulkBusy}
            data-bulk-retry={plan.retryOf}
            onClick={() => {
              setBulkDays(days)
              setBulkOwnerId(ownerId)
              setBulkPlan(plan)
            }}
          >
            Повторить неудачные
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => dismissRetry(plan.retryOf!)}>
            Закрыть
          </Button>
        </div>
      ))}
      <Tabs value={activeTab} onValueChange={onProtocolChange}>
        <TabsList className="flex h-auto w-full justify-start gap-6 overflow-x-auto rounded-none border-b bg-transparent p-0 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {listTabs.map((tab) => (
            <TabsTrigger
              key={tab}
              value={tab}
              className="group/tab -mb-px shrink-0 gap-2 rounded-none border-b-2 border-transparent px-0 pb-3 pt-2 text-[13px] hover:text-foreground focus-visible:ring-inset focus-visible:ring-offset-0 data-[state=active]:border-primary data-[state=active]:bg-transparent data-[state=active]:text-primary data-[state=active]:shadow-none"
            >
              {tabLabel(tab)}
              <span className="rounded-md bg-muted px-1.5 py-0.5 text-[11px] leading-none text-muted-foreground group-data-[state=active]/tab:bg-primary/10 group-data-[state=active]/tab:text-primary">
                {filteredByTab[tab].length}
              </span>
            </TabsTrigger>
          ))}
        </TabsList>

        <div className="mt-4 flex flex-wrap items-center gap-2">
          <div className="relative min-w-0 flex-1 basis-full sm:max-w-md sm:basis-60">
            <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Имя, описание, владелец, IP, устройство или ОС"
              aria-label="Поиск клиентов"
              className="h-10 bg-card pl-9 pr-9 max-md:h-11"
            />
            {search && (
              <button
                type="button"
                aria-label="Очистить поиск"
                className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-foreground max-md:before:absolute max-md:before:-inset-3"
                onClick={() => setSearch('')}
                title="Очистить поиск"
              >
                <X size={14} />
              </button>
            )}
          </div>
          {isAdmin && (
            <Button
              type="button"
              variant="outline"
              className={cn('h-10 gap-2 bg-card max-md:h-11', panelFilterCount > 0 && 'border-primary/60 text-primary')}
              aria-expanded={filtersOpen}
              aria-controls="client-filters"
              onClick={() => setFiltersOpen((open) => !open)}
            >
              <SlidersHorizontal size={16} />
              Фильтры
              {panelFilterCount > 0 ? (
                <span className="rounded-md bg-primary/15 px-1.5 text-xs">{panelFilterCount}</span>
              ) : null}
            </Button>
          )}
          <div className="ml-auto flex items-center gap-2">
            <Select
              value={trafficPeriod}
              onValueChange={(value) => onTrafficPeriodChange(value as ClientsTrafficPeriod)}
            >
              <SelectTrigger
                className="h-10 w-auto gap-2 bg-card text-[13px] max-md:h-11"
                aria-label="Период отображения трафика"
                title="Период трафика на карточках. У клиентов с лимитом действует период лимита."
              >
                <span className="hidden text-muted-foreground lg:inline">Трафик за</span>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {CLIENTS_TRAFFIC_PERIOD_OPTIONS.map((option) => (
                  <SelectItem key={option.value} value={option.value}>
                    {option.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <ConfigCardViewSettings prefs={viewPrefs} onChange={handleViewPrefsChange} />
            <div className="hidden h-10 items-center rounded-md border bg-card p-0.5 md:flex" role="group" aria-label="Вид списка">
              {(
                [
                  [false, 'Карточки', LayoutGrid],
                  [true, 'Список', List],
                ] as const
              ).map(([asList, label, Icon]) => (
                <Button
                  key={label}
                  type="button"
                  variant="ghost"
                  size="icon"
                  className={cn('h-[34px] w-[34px] text-muted-foreground', listView === asList && 'bg-muted text-foreground')}
                  title={label}
                  aria-label={label}
                  aria-pressed={listView === asList}
                  onClick={() => {
                    if (listView !== asList) handleViewPrefsChange({ ...viewPrefs, gridCols: asList ? '1' : 'auto' })
                  }}
                >
                  <Icon size={16} />
                </Button>
              ))}
            </div>
          </div>
        </div>

        {activeTab === 'openvpn' && openvpnTabEnabled && openvpnGroupOptions.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-1.5" role="group" aria-label="Транспорт OpenVPN">
            <span className="mr-1 text-xs text-muted-foreground">Транспорт</span>
            {openvpnGroupOptions.map((option) => (
              <Button
                key={option.key}
                type="button"
                size="sm"
                variant="ghost"
                aria-pressed={openvpnGroup === option.key}
                className={cn(
                  'h-8 px-2.5 text-xs text-muted-foreground max-md:h-11',
                  openvpnGroup === option.key && 'bg-muted text-foreground',
                )}
                disabled={groupBusy}
                onClick={() => void handleOpenVpnGroupChange(option.key)}
              >
                {option.label}
              </Button>
            ))}
          </div>
        )}

        {isAdmin && filtersOpen && (
          <div
            id="client-filters"
            className="mt-3 grid gap-x-10 gap-y-5 rounded-xl border bg-card p-4 md:grid-cols-2 xl:grid-cols-[auto_auto_minmax(0,1fr)]"
          >
            <FilterGroup label="Срок доступа" options={TERM_FILTERS} value={filter} onChange={setFilter} />
            <FilterGroup label="Состояние" options={PRESENCE_FILTERS} value={presenceFilter} onChange={setPresenceFilter} />
            <div role="group" aria-label="Теги" className="min-w-0 md:col-span-2 xl:col-span-1">
              <p className="mb-2 text-xs font-medium text-muted-foreground">Теги</p>
              <div className="flex flex-wrap items-center gap-1.5">
                {allTags.map((tag) => {
                  const active = tagFilterIds.includes(tag.id)
                  return (
                    <span
                      key={tag.id}
                      className={cn(
                        'inline-flex h-8 items-stretch overflow-hidden rounded-md border text-xs max-md:h-11',
                        active ? 'border-primary/60 bg-primary/10 text-primary' : 'border-input',
                      )}
                    >
                      <button
                        type="button"
                        className="px-2.5 font-medium transition-colors hover:bg-foreground/5 max-md:min-w-[44px]"
                        aria-pressed={active}
                        onClick={() => toggleTagFilter(tag.id)}
                      >
                        {tag.name}
                        {tag.config_count != null && tag.config_count > 0 ? (
                          <span className="ml-1 opacity-70">{tag.config_count}</span>
                        ) : null}
                      </button>
                      <button
                        type="button"
                        title={`Удалить тег «${tag.name}»`}
                        aria-label={`Удалить тег «${tag.name}»`}
                        disabled={haReplicaReadonly || tagDeleteBusy}
                        className="border-l border-inherit px-2 text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive disabled:opacity-50 max-md:min-w-[44px]"
                        onClick={() => setTagToDelete(tag)}
                      >
                        <X size={12} />
                      </button>
                    </span>
                  )
                })}
                <form
                  className="flex items-center gap-1.5"
                  onSubmit={(e) => {
                    e.preventDefault()
                    void handleCreateTag()
                  }}
                >
                  <Input
                    value={newTagName}
                    onChange={(e) => setNewTagName(e.target.value)}
                    placeholder="Новый тег"
                    aria-label="Новый тег"
                    className="h-8 w-28 text-xs max-md:h-11"
                  />
                  <Button type="submit" size="sm" variant="outline" className="h-8 text-xs max-md:h-11" disabled={!newTagName.trim()}>
                    Добавить
                  </Button>
                </form>
              </div>
            </div>
          </div>
        )}

        {filtersActive && activeCount > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
            <span role="status">Найдено: {activeCount}</span>
            {isAdmin && selectedCount === 0 && (
              <Button type="button" variant="link" className="h-8 p-0 text-xs max-md:h-11" onClick={selectAllVisible}>
                Выбрать всех по фильтру
              </Button>
            )}
            <Button type="button" variant="link" className="h-8 p-0 text-xs max-md:h-11" onClick={resetFilters}>
              Сбросить фильтры
            </Button>
          </div>
        )}

            {listTabs.map((tab) => (
              <TabsContent key={tab} value={tab} className="mt-4">
                {filteredByTab[tab].length === 0 ? (
                  <EmptyState
                    icon={FileKey}
                    title={filtersActive ? 'Ничего не найдено' : 'Нет клиентов'}
                    description={
                      filtersActive
                        ? foundElsewhere(tab) || `Для «${tabLabel(tab)}» с такими фильтрами никого нет`
                        : `Для ${tabLabel(tab)} клиентов пока нет`
                    }
                    action={
                      filtersActive ? (
                        <Button type="button" size="sm" variant="outline" onClick={resetFilters}>
                          Сбросить фильтры
                        </Button>
                      ) : undefined
                    }
                    className="py-10"
                  />
                ) : (
                  <div className={cn('grid items-stretch gap-3', gridColsClass(viewPrefs.gridCols))}>
                    {filteredByTab[tab].slice(0, visibleCount).map((config) => {
                      const cardTab = tab === 'all' ? (primaryTab(config) ?? 'openvpn') : tab
                      const cardGroup = cardTab === 'openvpn' ? openvpnGroup : null
                      return (
                      <ConfigCard
                        activeNodeId={activeNodeId}
                        key={`${tab}-${config.id}`}
                        config={config}
                        tab={cardTab}
                        fileTabs={tab === 'all' ? visibleTabs.filter((t) => configMatchesTab(config, t)) : undefined}
                        row={listView}
                        trafficPeriodLabel={trafficPeriodLabel}
                        trafficPeriod={trafficPeriod}
                        policy={config.on_active_node === false ? undefined : getPolicyForConfig(config, policies)}
                        policyUnavailable={Boolean(policiesError)}
                        openvpnGroup={cardGroup}
                        userRole={userRole}
                        filesLoading={filesLoading}
                        loadingAction={getCardLoading(config.id)}
                        selected={selectedIds.has(config.id)}
                        showSelect={isAdmin}
                        onSelectChange={(checked) => toggleSelected(config.id, checked)}
                        onOpenDetails={(page) => {
                          setProfileFirst(page === 'profile')
                          setSelectedTab(cardTab)
                          setSelectedConfigId(config.id)
                        }}
                        onCopyName={() => void copyName(config.client_name)}
                        onCopyPortalLink={
                          clientPortalEnabled &&
                          config.on_active_node !== false &&
                          (isAdmin || (currentUserId != null && config.owner_id === currentUserId))
                            ? () => void copyPortalLink(config)
                            : undefined
                        }
                        onDownload={(path, filename) => void handleCardDownload(config, path, filename)}
                        onBlock={isAdmin && !haReplicaReadonly ? () => openConfirm('block', config) : undefined}
                        onUnblock={isAdmin && !haReplicaReadonly ? () => openConfirm('unblock', config) : undefined}
                        onDelete={
                          !haReplicaReadonly &&
                          config.on_active_node !== false &&
                          (isAdmin ||
                            (userRole === 'user' &&
                              currentUserId != null &&
                              config.owner_id === currentUserId &&
                              canManageConfigs))
                            ? () => openConfirm('delete', config)
                            : undefined
                        }
                        showTrafficLink={trafficLinkEnabled}
                        isOnline={isConfigConnected(
                          config.client_name,
                          cardTab,
                          connectionMap,
                          cardGroup,
                        )}
                        localIp={getConfigLocalIp(config.client_name, connectionMap, config.local_ip)}
                        viewPrefs={viewPrefs}
                      />
                      )
                    })}
                  </div>
                )}
                {filteredByTab[tab].length > visibleCount && (
                  <div className="mt-4 flex justify-center">
                    <Button type="button" variant="outline" onClick={() => setVisibleCount((n) => n + CARDS_STEP)}>
                      Показать ещё ({filteredByTab[tab].length - visibleCount})
                    </Button>
                  </div>
                )}
              </TabsContent>
            ))}
      </Tabs>

      {isAdmin && selectedCount > 0 && (
        <div
          role="region"
          aria-label="Действия с выбранными клиентами"
          className="sticky bottom-4 z-30 mx-auto mt-4 flex w-fit max-w-full flex-wrap items-center gap-1.5 rounded-xl border bg-popover p-2 pl-4 shadow-xl shadow-black/25 animate-in fade-in-0 slide-in-from-bottom-2 max-sm:w-full"
        >
          <span className="mr-2 text-[13px] font-medium" role="status">
            Выбрано <b>{selectedCount}</b>
            {hiddenSelected > 0 ? ` · сейчас не видно: ${hiddenSelected}` : ''}
          </span>
          <Button type="button" size="sm" variant="ghost" className="text-xs max-md:h-11" onClick={selectAllVisible}>
            Выбрать все ({activeCount})
          </Button>
          <div className="hidden items-center gap-1.5 border-l pl-1.5 xl:flex">
            {bulkButtons.map(({ action, label }) => (
              <Button
                key={action}
                type="button"
                size="sm"
                variant="ghost"
                className={cn('text-xs', action === 'delete' && 'text-destructive hover:bg-destructive/10 hover:text-destructive')}
                disabled={haReplicaReadonly}
                data-bulk={action}
                onClick={() => openBulkAction(action)}
              >
                <BulkIcon action={action} /> {label}
              </Button>
            ))}
          </div>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button type="button" size="sm" className="gap-1.5 text-xs max-md:h-11 xl:hidden" disabled={haReplicaReadonly}>
                Действия
                <ChevronDown size={14} />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-56">
              {bulkButtons.map(({ action, label }) => (
                <DropdownMenuItem
                  key={action}
                  className={cn('max-md:min-h-[44px]', action === 'delete' && 'text-destructive focus:text-destructive')}
                  data-bulk={action}
                  onClick={() => openBulkAction(action)}
                >
                  <BulkIcon action={action} /> {label}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
          <Button
            type="button"
            size="icon"
            variant="ghost"
            className="h-9 w-9 text-muted-foreground max-md:h-11 max-md:w-11"
            aria-label="Снять выбор"
            title="Снять выбор"
            onClick={clearSelection}
          >
            <X size={16} />
          </Button>
        </div>
      )}

      <ClientActionsDialog
        profileFirst={profileFirst}
        config={selectedConfig}
        tab={selectedTab}
        policy={
          selectedConfig && selectedConfig.on_active_node !== false
            ? getPolicyForConfig(selectedConfig, policies)
            : undefined
        }
        allConfigs={
          selectedConfig ? configs.filter((config) => config.node_label === selectedConfig.node_label) : configs
        }
        userRole={userRole}
        currentUserId={currentUserId}
        canManageConfigs={canManageConfigs}
        ownerCandidates={ownerCandidates}
        allTags={allTags}
        open={!!selectedConfig}
        onOpenChange={(open) => !open && setSelectedConfigId(null)}
        onRefresh={onRefresh}
        onDownload={onDownload}
        onNotifySuccess={onNotifySuccess}
        onNotifyError={onNotifyError}
      />

      <ConfirmDialog
        open={confirmAction === 'delete'}
        onOpenChange={(open) => {
          if (!open && !actionBusy) closeConfirm()
        }}
        title={`Удалить ${targetProtocol} у «${confirmTarget?.client_name ?? ''}»?`}
        description={
          <>
            Подключение по {targetProtocol} перестанет работать.{otherProtocolsNote}
          </>
        }
        alert={{
          variant: 'danger',
          title: 'Необратимое действие',
          children: `Файлы и ключи ${targetProtocol} этого клиента будут удалены с узла.`,
        }}
        confirmLabel="Удалить"
        destructive
        loading={actionBusy}
        onConfirm={runConfirm}
      />

      <ConfirmDialog
        open={confirmAction === 'unblock'}
        onOpenChange={(open) => {
          if (!open && !actionBusy) closeConfirm()
        }}
        title={`Снять блокировку ${targetProtocol} у «${confirmTarget?.client_name ?? ''}»?`}
        description="Клиент снова сможет подключаться."

        confirmLabel="Разблокировать"
        loading={actionBusy}
        onConfirm={runConfirm}
      />

      <ConfirmDialog
        open={confirmAction === 'block'}
        onOpenChange={(open) => {
          if (!open && !actionBusy) closeConfirm()
        }}
        title={`Заблокировать ${targetProtocol} у «${confirmTarget?.client_name ?? ''}»`}
        description={
          <>
            Укажите срок. 3650 дней — пока вы сами не снимете блокировку.{otherProtocolsNote}
          </>
        }
        confirmLabel="Заблокировать"
        destructive
        loading={actionBusy}
        onConfirm={runConfirm}
      >
        <div className="space-y-2">
          <Label htmlFor="blockDays">Срок (дни, 1–3650)</Label>
          <Input
            id="blockDays"
            type="number"
            min={1}
            max={3650}
            value={blockDays}
            onChange={(e) => setBlockDays(e.target.value)}
            autoFocus
          />
          <Days value={blockDays} set={setBlockDays} />
        </div>
      </ConfirmDialog>

      <ConfirmDialog
        open={tagToDelete != null}
        onOpenChange={(open) => {
          if (!open && !tagDeleteBusy) setTagToDelete(null)
        }}
        title="Удалить тег?"
        description={
          <>
            Тег «{tagToDelete?.name}» будет удалён без возможности восстановления.
            {tagToDelete?.config_count != null && tagToDelete.config_count > 0
              ? ` Он будет снят с ${tagToDelete.config_count} клиентов.`
              : ''}
          </>
        }
        confirmLabel="Удалить"
        destructive
        loading={tagDeleteBusy}
        onConfirm={() => void handleDeleteTag()}
      />

      <ConfirmDialog
        open={bulkAction != null}
        onOpenChange={(open) => {
          if (!open && !bulkBusy) setBulkPlan(null)
        }}
        title={
          bulkAction === 'delete'
            ? 'Массовое удаление'
            : bulkAction === 'renew_cert'
              ? 'Массовое продление сертификатов'
              : bulkAction === 'change_owner'
                ? 'Массовая смена владельца'
              : bulkAction === 'block_temp'
                ? 'Массовая блокировка'
                : 'Массовая разблокировка'
        }
        description={
          <>
            Узел: <strong className="break-all">{bulkPlan?.nodeName}</strong>. Профилей: {bulkTargets.length}
            {hiddenTargets > 0 ? `, из них сейчас не видно на экране: ${hiddenTargets}` : ''}.{' '}
            {skippedCount > 0 && `Сертификаты есть только у OpenVPN. Пропущено подключений других протоколов — ${skippedCount}. `}
            Операция выполняется в фоне.
            {bulkAction === 'change_owner' && bulkOwnerId
              ? ` Новый владелец: ${ownerCandidates.find((user) => user.id === bulkOwnerId)?.username ?? '—'}.`
              : ''}
          </>
        }
        alert={
          bulkAction === 'delete'
            ? {
                variant: 'danger',
                title: 'Необратимое действие',
                children: 'Файлы и ключи этих подключений будут удалены с узла.',
              }
            : undefined
        }
        confirmLabel={`${bulkAction ? BULK_VERB[bulkAction] : ''}: ${bulkTargets.length}`}
        confirmHidden={!bulkTargets.length || !!stalePlan}
        destructive={bulkAction === 'delete'}
        loading={bulkBusy}
        onConfirm={() => void runBulkAction()}
      >
        {stalePlan && (
          <p role="alert" className="text-sm text-destructive">
            Проверьте выбор заново: данные или права изменились.
            {bulkAction === 'change_owner' && ' Для смены владельца отметьте все протоколы каждого клиента на узле.'}
          </p>
        )}
        <ul className="rx-targets max-h-40 space-y-0.5 overflow-y-auto rounded-lg border bg-muted/20 p-2 text-xs">
          {bulkTargets.map((c) => (
            <li key={c.id}>
              <span>{c.client_name}</span><small>{protocolLabel(c.vpn_type)}</small>
            </li>
          ))}
        </ul>
        {(bulkAction === 'block_temp' || bulkAction === 'renew_cert') && (
          <div className="space-y-2">
            <Label htmlFor="bulkDays">
              {bulkAction === 'renew_cert' ? 'Срок сертификата (дни)' : 'Срок блокировки (дни)'}
            </Label>
            <Input
              id="bulkDays"
              type="number"
              min={1}
              max={3650}
              value={bulkDays}
              onChange={(e) => setBulkDays(e.target.value)}
            />
            <Days value={bulkDays} set={setBulkDays} renew={bulkAction === 'renew_cert'} />
          </div>
        )}
        {bulkAction === 'change_owner' && ownerCandidates.length > 0 && (
          <ConfigOwnerSelect
            id="bulkOwner"
            users={ownerCandidates}
            value={bulkOwnerId}
            onChange={setBulkOwnerId}
            label="Новый владелец"
            description="Будет назначен клиентам из списка обработки."
          />
        )}
      </ConfirmDialog>
    </>
  )
}
