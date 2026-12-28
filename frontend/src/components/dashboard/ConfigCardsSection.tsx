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
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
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
import { pluralRu } from '@/lib/plural'
import { configOwnerCandidates } from '@/lib/configOwners'
import { parseBulkActionDays } from '@/lib/bulkConfigOps'
import { describeBulkConfigOpTask } from '@/lib/bulkConfigOpTask'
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
import { FileKey, Filter, Search, Shield, Tag, Wifi, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'

interface ConfigCardsSectionProps {
  configs: VpnConfig[]
  activeNodeId?: number | null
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

function tabLabel(tab: ProtocolTab): string {
  return protocolModuleLabel(tab)
}

type ConfirmAction = 'delete' | 'block' | 'unblock' | null
type BulkAction = 'block_temp' | 'unblock' | 'delete' | 'renew_cert' | 'change_owner' | null
type LoadingKey = `${number}-${'download' | 'block' | 'unblock' | 'delete' | 'portal-copy'}` | null

function useVisibleTabs(visibilityPolicy: VisibleVpnProfilesPolicy | null, userRole: UserRole): ProtocolTab[] {
  const { isEnabled } = useFeatureModules()
  return TAB_ORDER.filter((tab) => {
    if (userRole !== 'admin') {
      if (!visibilityPolicy) return false
      if (!visibilityPolicy.protocols.includes(tab)) return false
      if (tab === 'openvpn' && visibilityPolicy.openvpn_groups.length === 0) return false
    }
    if (tab === 'openvpn') return isEnabled('openvpn')
    if (tab === 'amneziawg2') return isEnabled('awg2')
    if (tab === 'amneziawg') return isEnabled('amneziawg')
    return isEnabled('wireguard')
  })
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
  return [config.client_name, config.description, config.owner_username, config.local_ip].join('\n').toLowerCase()
}

export default function ConfigCardsSection({
  configs,
  activeNodeId = null,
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
  const [activeTab, setActiveTab] = useState<ProtocolTab>(visibleTabs[0] ?? 'openvpn')
  useEffect(() => {
    if (!visibleTabs.includes(activeTab) && visibleTabs.length > 0) {
      setActiveTab(visibleTabs[0])
    }
  }, [activeTab, visibleTabs])
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<ClientFilter>('all')
  const [presenceFilter, setPresenceFilter] = useState<ClientPresenceFilter>('all')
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
  const [bulkAction, setBulkAction] = useState<BulkAction>(null)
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
    setTagFilterIds([])
    setSelectedIds(new Set())
    setAllTags([])
  }, [activeNodeId])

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
  }, [activeNodeId, configs, isAdmin, onNotifyError])

  const matchesTagFilter = (config: VpnConfig) => {
    if (!tagFilterIds.length) return true
    const configTagIds = new Set((config.tags ?? []).map((t) => t.id))
    return tagFilterIds.some((id) => configTagIds.has(id))
  }

  const filteredByTab = useMemo(() => {
    const q = search.trim().toLowerCase()
    return TAB_ORDER.reduce(
      (acc, tab) => {
        acc[tab] = configs
          .filter((c) => configMatchesTab(c, tab))
          .filter((c) => matchesTagFilter(c))
          .filter((c) => !q || searchText(c).includes(q))
          .filter((c) => matchesFilter(c, filter, getPolicyForConfig(c, policies)))
          .filter((c) =>
            matchesPresenceFilter(
              c,
              tab,
              presenceFilter,
              getPolicyForConfig(c, policies),
              connectionMap,
              tab === 'openvpn' ? openvpnGroup : null,
            ),
          )
          .sort((a, b) => a.client_name.localeCompare(b.client_name, 'ru'))
        return acc
      },
      {} as Record<ProtocolTab, VpnConfig[]>,
    )
  }, [configs, search, filter, presenceFilter, policies, tagFilterIds, connectionMap, openvpnGroup])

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
  }, [activeTab, search, filter, presenceFilter, tagFilterIds, activeNodeId])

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
    setBulkAction(action)
    if (action === 'change_owner' && bulkOwnerId == null) {
      const firstOwner = configOwnerCandidates(ownerCandidates)[0]
      if (firstOwner) setBulkOwnerId(firstOwner.id)
    }
  }

  // Выбранные клиенты, которых синхронизация уже убрала из списка, в действие не попадают.
  const bulkTargets = useMemo(() => configs.filter((c) => selectedIds.has(c.id)), [configs, selectedIds])
  const visibleIds = new Set((filteredByTab[activeTab] ?? []).map((c) => c.id))
  const hiddenTargets = bulkTargets.filter((c) => !visibleIds.has(c.id)).length

  const runBulkAction = async () => {
    if (!bulkAction) return
    if (!bulkTargets.length) {
      onNotifyError('Отметьте клиентов галочками')
      return
    }
    if (bulkAction === 'change_owner' && !bulkOwnerId) {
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
        config_ids: bulkTargets.map((c) => c.id),
        tag_ids: [],
        block_days: bulkAction === 'block_temp' ? days ?? undefined : undefined,
        renew_cert_days: bulkAction === 'renew_cert' ? days ?? undefined : undefined,
        owner_id: bulkAction === 'change_owner' ? bulkOwnerId ?? undefined : undefined,
      })
      setBulkAction(null)
      clearSelection()
      trackBackgroundTask(resp.task_id, {
        onComplete: (task) => {
          const notice = describeBulkConfigOpTask(task)
          if (notice.type === 'success') onNotifySuccess(notice.message)
          else if (notice.type === 'warning') onNotifyWarning(notice.message)
          else onNotifyError(notice.message)
          void onRefresh()
        },
        onError: (task, message) => {
          onNotifyError(task?.error || task?.message || message)
          void onRefresh()
        },
      })
      onNotifySuccess('Массовая операция запущена')
    } catch (err) {
      onNotifyError(err instanceof ApiError ? err.message : 'Ошибка массовой операции')
    } finally {
      setBulkBusy(false)
    }
  }

  const selectedCount = bulkTargets.length

  const foundElsewhere = (tab: ProtocolTab) => {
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

  return (
    <>
      <div className="overflow-hidden rounded-2xl border border-border/80 bg-card shadow-sm">
        <div className="h-1 bg-gradient-to-r from-primary/80 via-primary/40 to-transparent" />
        <CardHeader className="border-b border-border/60 bg-muted/15 pb-4">
          <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
            <div>
              <CardTitle className="flex items-center gap-2 text-base">
                <Shield size={18} />
                {isAdmin ? 'Список клиентов' : 'Список конфигов'}
              </CardTitle>
              <CardDescription className="mt-1">
                {activeCount > 0
                  ? `${configs.length} ${pluralRu(configs.length, ['конфиг', 'конфига', 'конфигов'])} · ${activeCount} в текущей вкладке`
                  : 'Клиенты не найдены'}
              </CardDescription>
            </div>
            <div className="flex w-full flex-wrap items-center gap-2 lg:max-w-2xl lg:flex-nowrap">
              <div className="flex shrink-0 items-center gap-1.5">
                <span className="hidden text-xs text-muted-foreground sm:inline">Трафик за</span>
                <Select
                  value={trafficPeriod}
                  onValueChange={(value) => onTrafficPeriodChange(value as ClientsTrafficPeriod)}
                >
                  <SelectTrigger
                    className="h-10 w-[7.75rem] text-xs"
                    aria-label="Период отображения трафика"
                    title="Период отображения трафика на карточках"
                  >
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
              </div>
              <div className="relative min-w-0 flex-1">
                <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" />
                <Input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Имя, описание, владелец, IP"
                  aria-label="Поиск клиентов"
                  className="h-10 bg-background pl-9 pr-9"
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
              <ConfigCardViewSettings prefs={viewPrefs} onChange={handleViewPrefsChange} />
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4 p-4 sm:p-5">
          <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as ProtocolTab)}>
            <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
              <TabsList className="h-auto w-full min-w-0 flex-wrap justify-start gap-1 bg-muted/50 p-1 sm:w-auto">
                {visibleTabs.map((tab) => (
                  <TabsTrigger
                    key={tab}
                    value={tab}
                    className="gap-1.5 data-[state=active]:shadow-sm"
                  >
                    {tabLabel(tab)}
                    <Badge variant="secondary" className="h-5 px-1.5 text-[10px]">
                      {filteredByTab[tab].length}
                    </Badge>
                  </TabsTrigger>
                ))}
              </TabsList>

              {activeTab === 'openvpn' && openvpnTabEnabled && openvpnGroupOptions.length > 0 && (
                <div className="-mx-1 flex gap-1 overflow-x-auto rounded-xl border bg-muted/30 p-1 snap-x snap-mandatory [-ms-overflow-style:none] [scrollbar-width:none] sm:mx-0 sm:flex-wrap sm:overflow-visible [&::-webkit-scrollbar]:hidden">
                  {openvpnGroupOptions.map((option) => (
                    <Button
                      key={option.key}
                      type="button"
                      size="sm"
                      variant={openvpnGroup === option.key ? 'default' : 'ghost'}
                      className="h-8 shrink-0 snap-start px-2.5 text-xs sm:shrink"
                      disabled={groupBusy}
                      onClick={() => void handleOpenVpnGroupChange(option.key)}
                    >
                      {option.label}
                    </Button>
                  ))}
                </div>
              )}
            </div>

            {isAdmin && (
              <div className="space-y-3 rounded-xl border border-dashed bg-muted/15 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                    <Filter size={13} />
                    Срок
                  </span>
                  {(
                    [
                      ['all', 'Все'],
                      ['active', 'Активные'],
                      ['expiring', 'Истекают'],
                      ['expired', 'Истекшие'],
                    ] as const
                  ).map(([key, label]) => (
                    <Button
                      key={key}
                      type="button"
                      size="sm"
                      variant={filter === key ? 'default' : 'outline'}
                      aria-pressed={filter === key}
                      onClick={() => setFilter(key)}
                      className="h-7 text-xs"
                    >
                      {label}
                    </Button>
                  ))}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                    <Wifi size={13} />
                    Состояние
                  </span>
                  {(
                    [
                      ['all', 'Все'],
                      ['online', 'Онлайн'],
                      ['offline', 'Офлайн'],
                      ['blocked', 'Заблокированные'],
                    ] as const
                  ).map(([key, label]) => (
                    <Button
                      key={key}
                      type="button"
                      size="sm"
                      variant={presenceFilter === key ? 'default' : 'outline'}
                      aria-pressed={presenceFilter === key}
                      onClick={() => setPresenceFilter(key)}
                      className="h-7 text-xs"
                    >
                      {label}
                    </Button>
                  ))}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                    <Tag size={13} />
                    Теги
                  </span>
                  {allTags.map((tag) => {
                    const active = tagFilterIds.includes(tag.id)
                    return (
                      <span
                        key={tag.id}
                        className={cn(
                          'inline-flex h-7 items-stretch overflow-hidden rounded-md border text-xs max-md:h-11',
                          active
                            ? 'border-primary bg-primary text-primary-foreground'
                            : 'border-input bg-background',
                        )}
                      >
                        <button
                          type="button"
                          className={cn('px-2 transition-colors max-md:min-w-[44px]', !active && 'hover:bg-muted')}
                          aria-pressed={active}
                          onClick={() => toggleTagFilter(tag.id)}
                        >
                          {tag.name}
                          {tag.config_count != null && tag.config_count > 0 ? (
                            <span className={cn('ml-1 opacity-70', active && 'opacity-90')}>
                              {tag.config_count}
                            </span>
                          ) : null}
                        </button>
                        <button
                          type="button"
                          title={`Удалить тег «${tag.name}»`}
                          disabled={haReplicaReadonly || tagDeleteBusy}
                          className={cn(
                            'border-l px-1.5 transition-colors disabled:opacity-50 max-md:min-w-[44px]',
                            active
                              ? 'border-primary-foreground/25 hover:bg-primary-foreground/10'
                              : 'border-input hover:bg-destructive/10 hover:text-destructive',
                          )}
                          onClick={() => setTagToDelete(tag)}
                        >
                          <X size={12} />
                        </button>
                      </span>
                    )
                  })}
                  <div className="flex items-center gap-1">
                    <Input
                      value={newTagName}
                      onChange={(e) => setNewTagName(e.target.value)}
                      placeholder="Новый тег"
                      className="h-7 w-28 text-xs max-md:min-h-[44px]"
                    />
                    <Button type="button" size="sm" variant="outline" className="h-7 text-xs" onClick={() => void handleCreateTag()}>
                      +
                    </Button>
                  </div>
                </div>
                {(selectedCount > 0 || filtersActive) && (
                  <div className="grid grid-cols-2 gap-2 rounded-xl border bg-background/80 p-2.5 md:flex md:flex-wrap md:items-center">
                    <span className="col-span-2 text-xs text-muted-foreground md:col-span-1 md:shrink-0">
                      Выбрано: {selectedCount}
                      {hiddenTargets > 0 ? ` · сейчас не видно: ${hiddenTargets}` : ''}
                    </span>
                    <Button type="button" size="sm" variant="outline" className="h-7 w-full text-xs md:w-auto" onClick={selectAllVisible}>
                      Выбрать всех по фильтру ({activeCount})
                    </Button>
                    <Button type="button" size="sm" variant="outline" className="h-7 w-full text-xs md:w-auto" disabled={selectedCount === 0} onClick={clearSelection}>
                      Снять выбор
                    </Button>
                    {filtersActive && activeCount > 0 && (
                      <Button type="button" size="sm" variant="outline" className="h-7 w-full text-xs md:w-auto" onClick={resetFilters}>
                        Сбросить фильтры
                      </Button>
                    )}
                    <Button type="button" size="sm" variant="outline" className="h-7 w-full text-xs md:w-auto" disabled={haReplicaReadonly || selectedCount === 0} onClick={() => openBulkAction('block_temp')}>
                      Заблокировать
                    </Button>
                    <Button type="button" size="sm" variant="outline" className="h-7 w-full text-xs md:w-auto" disabled={haReplicaReadonly || selectedCount === 0} onClick={() => openBulkAction('unblock')}>
                      Разблокировать
                    </Button>
                    <Button type="button" size="sm" variant="outline" className="h-7 w-full text-xs md:w-auto" disabled={haReplicaReadonly || selectedCount === 0} onClick={() => openBulkAction('renew_cert')}>
                      Продлить сертификат
                    </Button>
                    {ownerCandidates.length > 0 && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="h-7 w-full text-xs md:w-auto"
                        disabled={haReplicaReadonly || selectedCount === 0}
                        onClick={() => openBulkAction('change_owner')}
                      >
                        Сменить владельца
                      </Button>
                    )}
                    <Button type="button" size="sm" variant="destructive" className="col-span-2 h-7 w-full text-xs md:col-span-1 md:w-auto" disabled={haReplicaReadonly || selectedCount === 0} onClick={() => openBulkAction('delete')}>
                      Удалить
                    </Button>
                  </div>
                )}
              </div>
            )}

            {visibleTabs.map((tab) => (
              <TabsContent key={tab} value={tab} className="mt-2">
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
                    {filteredByTab[tab].slice(0, visibleCount).map((config) => (
                      <ConfigCard
                        key={`${tab}-${config.id}`}
                        config={config}
                        tab={tab}
                        policy={config.on_active_node === false ? undefined : getPolicyForConfig(config, policies)}
                        policyUnavailable={Boolean(policiesError)}
                        openvpnGroup={tab === 'openvpn' ? openvpnGroup : null}
                        userRole={userRole}
                        filesLoading={filesLoading}
                        loadingAction={getCardLoading(config.id)}
                        selected={selectedIds.has(config.id)}
                        showSelect={isAdmin}
                        onSelectChange={(checked) => toggleSelected(config.id, checked)}
                        onOpenDetails={() => {
                          setSelectedTab(tab)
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
                          tab,
                          connectionMap,
                          tab === 'openvpn' ? openvpnGroup : null,
                        )}
                        localIp={getConfigLocalIp(config.client_name, connectionMap, config.local_ip)}
                        viewPrefs={viewPrefs}
                      />
                    ))}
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
        </CardContent>
      </div>

      <ClientActionsDialog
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
          if (!open && !bulkBusy) setBulkAction(null)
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
                : 'Массовая операция'
        }
        description={
          <>
            Клиентов: {bulkTargets.length}
            {hiddenTargets > 0 ? `, из них сейчас не видно на экране: ${hiddenTargets}` : ''}.{' '}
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
        destructive={bulkAction === 'delete'}
        loading={bulkBusy}
        onConfirm={() => void runBulkAction()}
      >
        <ul className="max-h-40 space-y-0.5 overflow-y-auto rounded-lg border bg-muted/20 p-2 text-xs">
          {bulkTargets.map((c) => (
            <li key={c.id}>
              <span className="font-mono">{c.client_name}</span> · {protocolLabel(c.vpn_type)}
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
