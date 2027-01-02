import './ConfigCard.css'
import ClientDiagnosis from './ClientDiagnosis'
import { DeviceIcon, deviceName } from './ClientDevice'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  Ban,
  BarChart3,
  Cable,
  ChevronDown,
  Copy,
  Download,
  Link2,
  Loader2,
  MoreHorizontal,
  Network,
  Settings2,
  Shield,
  Trash2,
  Unlock,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { ClientAccessPolicy, UserRole, VpnConfig } from '@/types'
import type { ClientsTrafficPeriod } from '@/lib/clientsTrafficPeriod'
import {
  accessTone,
  certDaysLeft,
  formatAccessExpiryBadge,
  formatBlockStatus,
  formatCertExpiry,
  formatCreatedAt,
  getConfigStatus,
  getDownloadFilename,
  hasAzProfiles,
  hasVpnProfiles,
  pickAzFile,
  pickPrimaryFile,
  pickVpnFile,
  resolveDisplayedTraffic,
  type ProtocolTab,
} from '@/lib/configCardUtils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  DEFAULT_CONFIG_CARD_VIEW_PREFS,
  resolveBadgeAccent,
  resolveButtonAccent,
  type ConfigCardViewPrefs,
} from '@/lib/configCardViewPrefs'
import { formatDate, parseTimestamp } from '@/lib/datetime'
import { formatHaBadgeLabel, haBadgeTitle } from '@/lib/haBadgeLabel'
import { PercentBar } from '@/components/ui/percent-bar'
import { cn } from '@/lib/utils'
import { protocolLabel, protocolModuleLabel } from '@/lib/vpnTypes'
import { useFeatureModules } from '@/context/FeatureModulesContext'

type ActionKey = 'download' | 'block' | 'unblock' | 'delete' | 'portal-copy'
type ProfileFile = VpnConfig['profile_files'][number]

interface ConfigCardProps {
  activeNodeId?: number | null
  config: VpnConfig
  /** Протокол, по которому считаются статус, трафик и подключение. */
  tab: ProtocolTab
  /** Протоколы, файлы которых предлагает «Подключить»; на вкладке «Все» их может быть два (WG и AWG 1.5). */
  fileTabs?: ProtocolTab[]
  policy?: ClientAccessPolicy
  policyUnavailable?: boolean
  openvpnGroup?: string | null
  userRole: UserRole
  filesLoading?: boolean
  loadingAction?: ActionKey | null
  selected?: boolean
  showSelect?: boolean
  /** Строка на всю ширину вместо карточки (вид «Список»). */
  row?: boolean
  /** Подпись периода трафика, когда у клиента нет своего лимита. */
  trafficPeriodLabel?: string
  trafficPeriod?: ClientsTrafficPeriod
  onSelectChange?: (checked: boolean) => void
  onOpenDetails: (page?: 'profile') => void
  onCopyName: () => void
  onCopyPortalLink?: () => void
  onDownload: (path: string, filename: string) => void
  onBlock?: () => void
  onUnblock?: () => void
  onDelete?: () => void
  showTrafficLink?: boolean
  isOnline?: boolean | null
  /** Live VPN IP from monitoring; falls back to config.local_ip. */
  localIp?: string | null
  viewPrefs?: ConfigCardViewPrefs
}

const PROTOCOL_TILE: Record<ProtocolTab, { icon: LucideIcon; className: string }> = {
  openvpn: {
    icon: Cable,
    className: 'border-orange-500/25 bg-orange-500/10 text-orange-700 dark:text-orange-300',
  },
  amneziawg2: {
    icon: Shield,
    className: 'border-blue-500/25 bg-blue-500/10 text-blue-700 dark:text-blue-300',
  },
  amneziawg: {
    icon: Network,
    className: 'border-emerald-500/25 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
  },
  wireguard: {
    icon: Network,
    className: 'border-emerald-500/25 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
  },
}

type FactTone = 'default' | 'warning' | 'danger' | 'success'

function Fact({
  label,
  value,
  tone = 'default',
  hint,
  className,
}: {
  label: string
  value: string
  tone?: FactTone
  hint?: string
  className?: string
}) {
  return (
    <div className={cn('min-w-0', className)}>
      <dt className="truncate text-[11px] text-muted-foreground">{label}</dt>
      <dd
        title={hint ?? value}
        className={cn(
          'mt-0.5 truncate text-[13px] font-medium',
          tone === 'danger' && 'text-destructive',
          tone === 'warning' && 'text-amber-700 dark:text-amber-300',
          tone === 'success' && 'text-success',
        )}
      >
        {value}
      </dd>
    </div>
  )
}

function accessUntilText(policy: ClientAccessPolicy | undefined): string {
  if (!policy) return '—'
  if (!policy.access_until) return 'Бессрочно'
  const until = parseTimestamp(policy.access_until)
  return until ? formatDate(until, undefined, policy.access_until) : policy.access_until
}

function daysTone(daysLeft: number | null | undefined): FactTone {
  if (daysLeft == null) return 'default'
  return daysLeft <= 0 ? 'danger' : daysLeft <= 30 ? 'warning' : 'default'
}

/** Коротко для колонки: дата, а в последний месяц — сколько осталось. */
function certText(config: VpnConfig): string {
  const daysLeft = certDaysLeft(config)
  const until = parseTimestamp(config.cert_expires_at)
  if (daysLeft == null || !until) return formatCertExpiry(config)
  if (daysLeft <= 0) return 'Истёк'
  return daysLeft <= 30 ? `${daysLeft} дн.` : formatDate(until, undefined, '—')
}

/** Одно состояние вместо двух бейджей: проблема доступа важнее присутствия в сети. */
function StatusMark({
  status,
  isOnline,
  showConnection,
}: {
  status: ReturnType<typeof getConfigStatus>
  isOnline: boolean | null
  showConnection: boolean
}) {
  const problem = status.variant !== 'success'
  const showPresence = showConnection && isOnline !== null
  return (
    <div className="flex shrink-0 flex-col items-end gap-1 text-[11px] font-medium leading-4">
      {problem || !showPresence ? (
        <span
          className={cn(
            'inline-flex items-center gap-1.5',
            status.variant === 'destructive' && 'text-destructive',
            status.variant === 'warning' && 'text-amber-700 dark:text-amber-300',
            status.variant === 'secondary' && 'text-muted-foreground',
            status.variant === 'success' && 'text-success',
          )}
        >
          <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden />
          {status.label}
        </span>
      ) : null}
      {showPresence ? (
        <span
          className={cn('inline-flex items-center gap-1.5', isOnline ? 'text-success' : 'text-muted-foreground')}
        >
          <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden />
          {isOnline ? 'Онлайн' : 'Офлайн'}
        </span>
      ) : null}
    </div>
  )
}

function FooterIcon({ children, loading }: { children: ReactNode; loading?: boolean }) {
  return loading ? <Loader2 size={16} className="animate-spin" /> : children
}

const FOOTER_ICON_CLASS = 'h-9 w-9 text-muted-foreground hover:text-foreground max-md:h-11 max-md:w-11'

export default function ConfigCard({
  activeNodeId,
  config,
  tab,
  fileTabs,
  policy,
  policyUnavailable = false,
  openvpnGroup = null,
  userRole,
  filesLoading = false,
  loadingAction,
  selected = false,
  showSelect = false,
  row = false,
  trafficPeriodLabel,
  trafficPeriod = '30',
  onSelectChange,
  onOpenDetails,
  onCopyName,
  onCopyPortalLink,
  onDownload,
  onBlock,
  onUnblock,
  onDelete,
  showTrafficLink = false,
  isOnline = null,
  localIp = null,
  viewPrefs = DEFAULT_CONFIG_CARD_VIEW_PREFS,
}: ConfigCardProps) {
  const { isEnabled } = useFeatureModules()
  const { fields } = viewPrefs
  const isAdmin = userRole === 'admin'
  const status =
    policyUnavailable && !policy
      ? { label: 'Не загружено', variant: 'secondary' as const }
      : getConfigStatus(config, policy)
  const tone = accessTone(config, policy)
  const isBlocked = policy?.is_blocked ?? false
  const actionBusy = loadingAction != null
  const tile = PROTOCOL_TILE[tab]
  const TileIcon = tile.icon

  const downloads = (fileTabs ?? [tab]).flatMap((fileTab) => {
    const az = pickAzFile(config, fileTab)
    const vpn = pickVpnFile(config, fileTab)
    const items: { key: string; label: string; hint: string; file: ProfileFile }[] = []
    if (az) items.push({ key: `${fileTab}-az`, label: 'AntiZapret', hint: 'только заблокированные сайты', file: az })
    if (vpn) items.push({ key: `${fileTab}-vpn`, label: 'VPN', hint: 'весь трафик', file: vpn })
    const primary = items.length ? undefined : pickPrimaryFile(config, fileTab)
    if (primary) items.push({ key: `${fileTab}-file`, label: 'Профиль', hint: '', file: primary })
    return items.length ? [{ tab: fileTab, items }] : []
  })
  const downloadCount = downloads.reduce((sum, group) => sum + group.items.length, 0)
  const download = (file: ProfileFile) => onDownload(file.path, getDownloadFilename(config, file))

  const buttonAccent = resolveButtonAccent(viewPrefs)
  const badgeAccent = resolveBadgeAccent(viewPrefs)

  const traffic = resolveDisplayedTraffic(policy, tab === 'openvpn' ? openvpnGroup : null)
  const limitBytes = policy?.traffic_limit_bytes ?? 0
  const limitPercent = limitBytes > 0 ? Math.min((traffic.bytes / limitBytes) * 100, 100) : null
  const trafficLabel = policy?.traffic_limit_human
    ? `Трафик${policy.traffic_limit_period_label ? ` · ${policy.traffic_limit_period_label}` : ''}`
    : `Трафик${trafficPeriodLabel ? ` · ${trafficPeriodLabel}` : ''}`

  const block = formatBlockStatus(policy)
  const showBlock = fields.metaBlock || isBlocked
  const protocolText = fileTabs && fileTabs.length > 1 ? protocolLabel(tab) : protocolModuleLabel(tab)
  const owner = fields.metaOwner && isAdmin ? config.owner_username : null
  const ownerHref =
    isEnabled('user_provisioning') && config.owner_id != null ? `/users/${config.owner_id}` : undefined

  const showBadges =
    Boolean(config.expires_at) ||
    (fields.tags && ((config.tags?.length ?? 0) > 0 || Boolean(config.ha))) ||
    fields.profileBadges ||
    (!isAdmin && Boolean(config.node_label))

  const connectLabel = (
    <>
      {loadingAction === 'download' || (filesLoading && downloadCount === 0) ? (
        <Loader2 size={16} className="animate-spin" />
      ) : (
        <Download size={16} />
      )}
      Подключить
    </>
  )
  const connectClass = cn(
    'h-9 gap-2 px-2.5 text-[13px] font-semibold max-md:h-11',
    buttonAccent
      ? cn('border', buttonAccent.className, buttonAccent.hoverClass)
      : 'text-primary hover:bg-primary/10 hover:text-primary',
  )

  return (
    <article
      aria-label={config.client_name}
      data-client-layout={row ? 'list' : 'grid'}
      data-traffic={fields.metaTraffic ? 'on' : 'off'}
      className={cn(
        'group/card flex min-w-0 flex-col overflow-hidden rounded-xl border bg-card transition-[border-color,box-shadow] duration-200',
        'hover:border-foreground/25 hover:shadow-lg hover:shadow-black/10',
        row && 'xl:flex-row xl:items-center',
        selected && showSelect && 'border-primary/70 bg-primary/5 hover:border-primary',
      )}
    >
      <div className={cn('flex min-w-0 flex-1 flex-col gap-3.5 p-4', row && 'xl:grid xl:grid-cols-[minmax(0,1.7fr)_minmax(0,1.4fr)_minmax(0,1fr)] xl:items-center xl:gap-6 xl:py-3')}>
        <div className="client-card-heading min-w-0">
          <div className="flex items-start gap-3">
            <button
              type="button"
              className={cn('rd-tile', tile.className)}
              title={(deviceName(config) || protocolText) + ' · Профиль устройства'}
              aria-label={'Устройство ' + config.client_name + ' · ' + (deviceName(config) || 'не указано')}
              onClick={() => onOpenDetails('profile')}
            >
              <DeviceIcon config={config} fallback={TileIcon} />
            </button>
            <div className="min-w-0 flex-1">
              <button
                type="button"
                onClick={() => onOpenDetails()}
                title={`Открыть «${config.client_name}»`}
                className="block max-w-full truncate rounded-sm text-left text-[15px] font-semibold leading-5 transition-colors hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {config.client_name}
              </button>
              <p className="truncate text-xs leading-5 text-muted-foreground">
                {config.os && <>{config.os} · </>}{protocolText}
                {isAdmin && <ClientDiagnosis config={config} policy={policy} isOnline={isOnline} localIp={localIp} tab={tab} />}
                {owner ? (
                  <>
                    {' · '}
                    {ownerHref ? (
                      <Link to={ownerHref} title={`Абонент ${owner}`} className="hover:text-foreground hover:underline">
                        {owner}
                      </Link>
                    ) : (
                      owner
                    )}
                  </>
                ) : isAdmin && fields.metaOwner ? (
                  ' · без владельца'
                ) : null}
              </p>
            </div>
            <StatusMark status={status} isOnline={isOnline} showConnection={fields.metaConnection} />
            {showSelect && (
              <Checkbox
                checked={selected}
                onCheckedChange={(checked) => onSelectChange?.(checked === true)}
                aria-label={`Выбрать ${config.client_name}`}
                className="relative shrink-0 after:absolute after:-inset-3"
              />
            )}
          </div>

          {fields.description && config.description && (
            <p className="mt-2 line-clamp-2 text-xs leading-relaxed text-muted-foreground">{config.description}</p>
          )}

          {showBadges && (
            <div className="mt-2.5 flex flex-wrap items-center gap-1.5 empty:hidden">
              {!isAdmin && config.node_label && (
                <Badge variant="outline" className="h-5 max-w-full truncate px-1.5 text-[10px] font-normal">
                  {config.node_label}
                </Badge>
              )}
              {fields.tags &&
                config.tags?.map((tag) => (
                  <Badge key={tag.id} variant="outline" className="h-5 max-w-full px-1.5 text-[10px] font-medium">
                    <span className="truncate" title={tag.name}>{tag.name}</span>
                  </Badge>
                ))}
              {config.expires_at && (
                <Badge variant={tone === 'expired' ? 'destructive' : 'warning'} className="h-5 px-1.5 text-[10px]">
                  {formatAccessExpiryBadge(config.expires_at)}
                </Badge>
              )}
              {fields.tags && config.ha ? (
                <Badge variant="outline" className="h-5 gap-1 px-1.5 text-[10px]" title={haBadgeTitle(config.ha)}>
                  {formatHaBadgeLabel(config.ha)}
                </Badge>
              ) : null}
              {fields.profileBadges &&
                [
                  hasAzProfiles(config, tab) ? 'AntiZapret' : null,
                  hasVpnProfiles(config, tab) ? 'VPN' : null,
                ].map((label) =>
                  label ? (
                    <span
                      key={label}
                      className={cn(
                        'inline-flex h-5 items-center rounded-md border px-1.5 text-[10px] font-medium',
                        badgeAccent?.className ?? 'border-primary/30 text-primary',
                      )}
                      style={badgeAccent?.style}
                    >
                      {label}
                    </span>
                  ) : null,
                )}
            </div>
          )}
        </div>

        <dl className={cn('grid grid-cols-3 gap-x-3 gap-y-3 border-t border-border/60 pt-3.5', row && 'xl:border-0 xl:pt-0')}>
          {fields.metaLocalIp && (
            <Fact label="IP в VPN" value={(localIp || config.local_ip || '').trim() || '—'} />
          )}
          <Fact
            label="Доступ до"
            value={accessUntilText(policy)}
            tone={policy?.access_until ? daysTone(policy.access_days_left) : 'default'}
            hint={
              policy?.access_until && policy.access_days_left != null
                ? `${accessUntilText(policy)} · осталось ${policy.access_days_left} дн.`
                : undefined
            }
          />
          {fields.metaCert && config.vpn_type === 'openvpn' && (
            <Fact
              label="Сертификат"
              value={certText(config)}
              tone={daysTone(certDaysLeft(config))}
              hint={formatCertExpiry(config)}
            />
          )}
          {fields.metaCreated && <Fact label="Создан" value={formatCreatedAt(config.created_at)} />}
          {showBlock && <Fact label="Блокировка" value={block.value} tone={block.tone} hint={policy?.traffic_limit_unblock_label ?? undefined} className="col-span-2" />}
        </dl>

        {fields.metaTraffic && (
          <div className={cn('mt-auto', row && 'xl:mt-0')}>
            <div className="flex items-baseline justify-between gap-3 text-xs">
              <span className="truncate text-muted-foreground" title={trafficLabel}>
                {trafficLabel}
              </span>
              <span
                className="shrink-0 text-muted-foreground"
                title={policy?.traffic_bytes_left_human ? `Осталось ${policy.traffic_bytes_left_human}` : undefined}
              >
                <b className="font-semibold text-foreground">
                  {policy ? (traffic.bytes > 0 && traffic.human) || '0 B' : '—'}
                </b>
                {policy?.traffic_limit_human ? ` / ${policy.traffic_limit_human}` : policy ? ' · без лимита' : ''}
              </span>
            </div>
            {limitPercent != null ? (
              <PercentBar
                value={limitPercent}
                className="mt-2 h-1"
                barClassName={
                  policy?.traffic_limit_exceeded
                    ? 'fill-destructive'
                    : limitPercent > 85
                      ? 'fill-primary'
                      : 'fill-slate-400'
                }
                label={`Использование лимита трафика ${config.client_name}`}
              />
            ) : null}
          </div>
        )}
      </div>

      <div
        className={cn(
          'flex items-center gap-0.5 border-t border-border/60 bg-foreground/[0.015] px-2 py-1.5',
          row && 'xl:border-l xl:border-t-0 xl:bg-transparent xl:py-3',
        )}
      >
        {isEnabled('qr_downloads') && fields.downloadButtons &&
          (downloadCount > 1 ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  className={connectClass}
                  style={buttonAccent?.style}
                  disabled={actionBusy}
                >
                  {connectLabel}
                  <ChevronDown size={14} />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="w-72">
                {downloads.map((group) => (
                  <div key={group.tab}>
                    <DropdownMenuLabel className="text-xs font-medium text-muted-foreground">
                      {protocolModuleLabel(group.tab)}
                    </DropdownMenuLabel>
                    {group.items.map((item) => (
                      <DropdownMenuItem
                        key={item.key}
                        title={getDownloadFilename(config, item.file)}
                        onClick={() => download(item.file)}
                        className="max-md:min-h-[44px]"
                      >
                        <Download />
                        <span className="font-medium">{item.label}</span>
                        <span className="ml-auto truncate text-xs text-muted-foreground">{item.hint}</span>
                      </DropdownMenuItem>
                    ))}
                  </div>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          ) : (
            <Button
              type="button"
              variant="ghost"
              className={connectClass}
              style={buttonAccent?.style}
              disabled={actionBusy || downloadCount === 0}
              title={
                downloadCount === 1
                  ? `Скачать ${getDownloadFilename(config, downloads[0].items[0].file)}`
                  : filesLoading
                    ? 'Файлы загружаются'
                    : 'Файлов подключения нет'
              }
              onClick={() => download(downloads[0].items[0].file)}
            >
              {connectLabel}
            </Button>
          ))}

        <div className="ml-auto flex items-center">
          {fields.trafficLink && showTrafficLink && config.on_active_node !== false && activeNodeId != null && (
            <Button asChild variant="ghost" size="icon" className={FOOTER_ICON_CLASS} title="Статистика трафика">
              <Link
                to={`/monitoring?${new URLSearchParams({
                  tab: 'traffic',
                  client: config.client_name,
                  protocol: tab === 'amneziawg' ? 'wireguard' : tab,
                  node: String(activeNodeId),
                  period: trafficPeriod === 'all' ? 'all' : `${trafficPeriod}d`,
                })}`}
                aria-label={`Статистика трафика ${config.client_name}`}
              >
                <BarChart3 size={16} />
              </Link>
            </Button>
          )}
          {onCopyPortalLink && (
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className={FOOTER_ICON_CLASS}
              title="Копировать ссылку портала"
              aria-label={`Копировать ссылку портала ${config.client_name}`}
              disabled={actionBusy}
              onClick={onCopyPortalLink}
            >
              <FooterIcon loading={loadingAction === 'portal-copy'}>
                <Link2 size={16} />
              </FooterIcon>
            </Button>
          )}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className={FOOTER_ICON_CLASS}
                title="Ещё"
                aria-label={`Действия ${config.client_name}`}
              >
                <FooterIcon
                  loading={loadingAction === 'block' || loadingAction === 'unblock' || loadingAction === 'delete'}
                >
                  <MoreHorizontal size={16} />
                </FooterIcon>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-56 [&>[role=menuitem]]:max-md:min-h-[44px]">
              <DropdownMenuItem onClick={() => onOpenDetails()}>
                <Settings2 /> Все действия
              </DropdownMenuItem>
              <DropdownMenuItem onClick={onCopyName}>
                <Copy /> Копировать имя
              </DropdownMenuItem>
              {fields.dangerActions && (onBlock || onUnblock || onDelete) && (
                <>
                  <DropdownMenuSeparator />
                  {isAdmin && !isBlocked && onBlock && (
                    <DropdownMenuItem disabled={actionBusy} onClick={onBlock}>
                      <Ban /> Заблокировать
                    </DropdownMenuItem>
                  )}
                  {isAdmin && isBlocked && onUnblock && (
                    <DropdownMenuItem disabled={actionBusy} onClick={onUnblock}>
                      <Unlock /> Разблокировать
                    </DropdownMenuItem>
                  )}
                  {onDelete && (
                    <DropdownMenuItem
                      disabled={actionBusy}
                      onClick={onDelete}
                      className="text-destructive focus:bg-destructive/10 focus:text-destructive"
                    >
                      <Trash2 /> Удалить
                    </DropdownMenuItem>
                  )}
                </>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
    </article>
  )
}
