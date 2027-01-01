import { parseWarpSubnet, warpSubnetOverlap } from './utils'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Cloud,
  FileKey,
  Gauge,
  Network,
  Play,
  RefreshCw,
  Server,
  Shield,
  ShieldCheck,
  Square,
  RotateCw,
  Wrench,
  Zap,
  ArrowUpCircle,
} from 'lucide-react'
import {
  forgetWarperOvpnCredentials,
  getWarperMode,
  getWarperSettingsOptions,
  getWarperSingboxStatus,
  getWarperSubnets,
  postWarperRestartKresd,
  postWarperResync,
  postWarperSingbox,
  setWarperAutopatch,
  setWarperFullVpn,
  setWarperLogLevel,
  setWarperModeHy2,
  setWarperModeOpenVpn,
  setWarperModeSlave,
  setWarperModeSlaveLink,
  setWarperModeVless,
  setWarperModeWarp,
  setWarperModeWg,
  setWarperMtu,
  setWarperSubnet,
} from '@/api/client'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { runLatest } from '@/lib/latestRequest'
import type { WarperHealthResponse, WarperOvpnConfig, WarperSingboxStatusResponse, WarperWarpKeyItem } from '@/types'
import { cn } from '@/lib/utils'
import WarperSection from './WarperSection'
import DnsTransport from './DnsTransport'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import WarperUpdatesSection from './WarperUpdatesSection'
import {
  DEFAULT_FAKE_SUBNET,
  extractProxyLink,
  formatOutboundMode,
  isWarperDisabled,
  normalizeOutboundMode,
  OUTBOUND_MODE_OPTIONS,
  saveSwitch,
  WARP_KEY_SOURCES,
  type WarperOutboundMode,
  type WarperWarpKeySource,
} from './utils'

const LOG_LEVELS = ['debug', 'info', 'warn', 'error'] as const

const SUBNET_LABELS: Record<string, string> = {
  antizapret: 'Клиенты AntiZapret',
  fullvpn: 'Клиенты full VPN',
  all: 'Все клиенты',
  route_mode: 'Режим IP-маршрутов',
  route_source: 'Источник маршрутов',
}

function fileBasename(path: string): string {
  const parts = path.split('/').filter(Boolean)
  return parts[parts.length - 1] ?? path
}

function keySourceLabel(source: string): string {
  return WARP_KEY_SOURCES.find((item) => item.value === source)?.label ?? source
}

/** Узел отдаёт путь к файлу ключа (`warp_keys_source`), панель — идентификатор источника. */
export function resolveWarpKeySource(raw: unknown): WarperWarpKeySource | null {
  if (typeof raw !== 'string' || !raw.trim()) return null
  const value = raw.trim()
  if (value === 'local') return 'auto'
  if (value.endsWith('/warp.conf') || value === 'warp.conf') return 'system'
  if (value === '/root/wgcf-profile.conf') return 'root'
  if (value.endsWith('wgcf-profile.conf')) return 'wgcf'
  return null
}

function readOutbound(mode: Record<string, unknown>): Record<string, unknown> | null {
  const raw = mode.outbound
  return raw && typeof raw === 'object' && !Array.isArray(raw) ? (raw as Record<string, unknown>) : null
}

const MTU_MIN = 1280
const MTU_MAX = 1500

function linkError(value: string, schemes: string[]): string | null {
  if (!value.trim()) return null
  const lower = extractProxyLink(value).toLowerCase()
  return schemes.some((scheme) => lower.startsWith(`${scheme}://`))
    ? null
    : `Ссылка должна начинаться с ${schemes.map((scheme) => `${scheme}://`).join(' или ')}`
}

function isValidPort(value: string): boolean {
  const port = Number(value)
  return Number.isInteger(port) && port >= 1 && port <= 65535
}

function singboxStateLabel(status: WarperSingboxStatusResponse): string {
  if (status.active) return 'Работает'
  const state = (status.state ?? '').toLowerCase()
  if (state === 'failed') return 'Ошибка'
  if (state === 'activating') return 'Запускается'
  if (state === 'deactivating') return 'Останавливается'
  return 'Остановлен'
}

function FieldError({ message }: { message: string | null }) {
  if (!message) return null
  return <p className="text-xs text-destructive">{message}</p>
}

interface SettingsTabProps {
  health: WarperHealthResponse | null
  /** AZ-WARP обновлён: странице нужно перечитать версию и состояние. */
  onUpdated?: () => void
}

/** Поля формы, как их отдал узел: с ними сравнивается черновик при перечитывании. */
function serverFields(mode: Record<string, unknown>) {
  return {
    mtu: typeof mode.mtu === 'number' ? String(mode.mtu) : '',
    logLevel: typeof mode.log_level === 'string' ? mode.log_level : '',
    subnet: typeof mode.subnet === 'string' ? mode.subnet : '',
    modeDraft: normalizeOutboundMode(mode.outbound_mode ?? mode.mode) ?? ('warp' as WarperOutboundMode),
    warpKeySource: resolveWarpKeySource(mode.warp_keys_source) ?? ('auto' as WarperWarpKeySource),
  }
}

export default function SettingsTab({ health, onUpdated }: SettingsTabProps) {
  const { activeNode } = useNode()
  const { success, error: notifyError } = useNotifications()
  const { confirm, dialogProps } = useConfirmDialog()
  const onReplica = useHaReplicaReadonly()
  const disabled = isWarperDisabled(health)

  const [mode, setMode] = useState<Record<string, unknown>>({})
  const [group, selectGroup] = useState(0)
  const [warpKeys, setWarpKeys] = useState<WarperWarpKeyItem[]>([])
  const [wgConfigs, setWgConfigs] = useState<string[]>([])
  const [ovpnConfigs, setOvpnConfigs] = useState<WarperOvpnConfig[]>([])
  const [singbox, setSingbox] = useState<WarperSingboxStatusResponse | null>(null)
  const [subnets, setSubnets] = useState<Record<string, string>>({})
  const [mtu, setMtu] = useState('')
  const [logLevel, setLogLevel] = useState<string>('')
  const [subnet, setSubnet] = useState('')
  const [fullVpn, setFullVpn] = useState(false)
  const [autopatch, setAutopatch] = useState<boolean | null>(null)
  const [warpKeySource, setWarpKeySource] = useState<WarperWarpKeySource>('auto')
  const [modeDraft, setModeDraft] = useState<WarperOutboundMode>('warp')
  const [slaveLink, setSlaveLink] = useState('')
  const [slaveHost, setSlaveHost] = useState('')
  const [slavePort, setSlavePort] = useState('8444')
  const [slaveKey, setSlaveKey] = useState('')
  const [wgConfigPath, setWgConfigPath] = useState('')
  const [vlessLink, setVlessLink] = useState('')
  const [hy2Link, setHy2Link] = useState('')
  const [ovpnPath, setOvpnPath] = useState('')
  const [ovpnUser, setOvpnUser] = useState('')
  const [ovpnPassword, setOvpnPassword] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [updating, setUpdating] = useState(false)
  const serverRef = useRef(serverFields({}))
  const draftsNodeRef = useRef<number | null | undefined>(undefined)
  const modeRequests = useLatestRequest(activeNode?.id ?? null)
  const extrasRequests = useLatestRequest(activeNode?.id ?? null)

  const currentMode = normalizeOutboundMode(mode.outbound_mode ?? mode.mode)
  const outboundLabel = typeof mode.outbound_label === 'string' ? mode.outbound_label : null
  const outbound = readOutbound(mode)
  const selectedOvpn = ovpnConfigs.find((item) => item.path === ovpnPath) ?? null

  const savedMtu = typeof mode.mtu === 'number' ? String(mode.mtu) : null
  const savedLogLevel = typeof mode.log_level === 'string' ? mode.log_level : null
  const savedSubnet = typeof mode.subnet === 'string' ? mode.subnet : ''
  const mtuNumber = Number(mtu)
  const mtuError =
    mtu.trim() && (!Number.isInteger(mtuNumber) || mtuNumber < MTU_MIN || mtuNumber > MTU_MAX)
      ? `MTU должен быть целым числом от ${MTU_MIN} до ${MTU_MAX}`
      : null
  const overlap = warpSubnetOverlap(subnet, savedSubnet, subnets)
  const subnetError =
    subnet.trim() && !parseWarpSubnet(subnet) ? `Укажите подсеть в формате ${DEFAULT_FAKE_SUBNET}` : null
  const slaveLinkError = linkError(slaveLink, ['ss'])
  const slavePortError = slavePort.trim() && !isValidPort(slavePort) ? 'Порт 1–65535' : null
  const vlessError = linkError(vlessLink, ['vless'])
  const hy2Error = linkError(hy2Link, ['hy2', 'hysteria2'])
  const ovpnPasswordMissing = Boolean(ovpnUser.trim()) && !ovpnPassword
  const ovpnPasswordWithoutUser = Boolean(ovpnPassword) && !ovpnUser.trim()

  const slaveManualReady = Boolean(slaveHost.trim() && slaveKey.trim()) && isValidPort(slavePort)
  const slaveReady = (Boolean(slaveLink.trim()) && !slaveLinkError) || slaveManualReady
  const wgReady = Boolean(wgConfigPath.trim())
  const vlessReady = Boolean(vlessLink.trim()) && !vlessError
  const hy2Ready = Boolean(hy2Link.trim()) && !hy2Error
  const ovpnReady = Boolean(ovpnPath.trim()) && !ovpnPasswordMissing && !ovpnPasswordWithoutUser
  const mtuDirty = Boolean(mtu.trim()) && mtu !== savedMtu
  const logLevelDirty = Boolean(logLevel) && logLevel !== savedLogLevel
  const subnetDirty = Boolean(subnet.trim()) && subnet.trim() !== savedSubnet
  const dirty =
    mtuDirty ||
    logLevelDirty ||
    subnetDirty ||
    !!(
      slaveLink ||
      slaveHost ||
      slavePort !== '8444' ||
      ovpnUser ||
      slaveKey ||
      vlessLink ||
      hy2Link ||
      ovpnPassword
    ) ||
    (!!currentMode && modeDraft !== currentMode)
  useUnsavedGuard(dirty)

  const resetServerFields = useCallback(() => {
    serverRef.current = serverFields({})
    setMode({})
    setWarpKeys([])
    setWgConfigs([])
    setOvpnConfigs([])
    setSingbox(null)
    setSubnets({})
    setMtu('')
    setLogLevel('')
    setSubnet('')
    setFullVpn(false)
    setAutopatch(null)
    setWarpKeySource('auto')
    setModeDraft('warp')
  }, [])

  const loadExtras = useCallback(async () => {
    await runLatest(extrasRequests, () => Promise.allSettled([getWarperSingboxStatus(), getWarperSubnets()]), {
      apply: ([singboxResult, subnetsResult]) => {
        setSingbox(singboxResult.status === 'fulfilled' ? singboxResult.value : null)
        setSubnets(subnetsResult.status === 'fulfilled' ? (subnetsResult.value.subnets ?? {}) : {})
      },
      fail: () => {},
    })
  }, [extrasRequests])

  /** Перечитывает настройки, не трогая набранное; `reset` — для нового узла, форма начинается с нуля. */
  const load = useCallback(
    async ({ reset = false }: { reset?: boolean } = {}) => {
      if (reset) resetServerFields()
      setLoadError(null)
      if (!health?.installed) {
        modeRequests.begin()
        setLoading(false)
        return
      }
      if (reset) setLoading(true)
      await runLatest(modeRequests, () => Promise.all([getWarperMode(), getWarperSettingsOptions()]), {
        apply: ([modeResponse, optionsResponse]) => {
          const modeData = modeResponse.mode ?? {}
          setMode(modeData)
          const keyItems =
            optionsResponse.warp_key_items && optionsResponse.warp_key_items.length > 0
              ? optionsResponse.warp_key_items
              : (optionsResponse.warp_keys ?? []).map((path) => ({ source: '', path, address: '', is_current: false }))
          setWarpKeys(keyItems)
          const configs = optionsResponse.wg_configs ?? []
          setWgConfigs(configs)
          const ovpn = optionsResponse.ovpn_configs ?? []
          setOvpnConfigs(ovpn)
          const before = serverRef.current
          const next = serverFields(modeData)
          serverRef.current = next
          setMtu((current) => (current === before.mtu ? next.mtu : current))
          setLogLevel((current) => (current === before.logLevel ? next.logLevel : current))
          setSubnet((current) => (current === before.subnet ? next.subnet : current))
          setModeDraft((current) => (current === before.modeDraft ? next.modeDraft : current))
          setWarpKeySource((current) => (current === before.warpKeySource ? next.warpKeySource : current))
          setFullVpn(typeof modeData.fullvpn === 'boolean' ? modeData.fullvpn : false)
          setAutopatch(typeof modeData.autopatch === 'boolean' ? modeData.autopatch : null)
          setWgConfigPath((current) => {
            if (configs.length === 0) return ''
            return current && configs.includes(current) ? current : configs[0]
          })
          setOvpnPath((current) => {
            if (ovpn.length === 0) return ''
            return current && ovpn.some((item) => item.path === current) ? current : ovpn[0].path
          })
        },
        fail: (err) => {
          const message = err instanceof Error ? err.message : 'Не удалось загрузить настройки'
          setLoadError(message)
          notifyError(message)
        },
        settle: () => setLoading(false),
      })
      void loadExtras()
    },
    [health?.installed, loadExtras, modeRequests, notifyError, resetServerFields],
  )

  useEffect(() => {
    // Drafts belong to the node they were typed for: switching the node must not send
    // a donor link, password or config path of node A to node B.
    const previous = draftsNodeRef.current
    const current = activeNode?.id ?? null
    draftsNodeRef.current = current
    if (previous === undefined || previous === current) return
    setSlaveLink('')
    setSlaveHost('')
    setSlavePort('8444')
    setSlaveKey('')
    setWgConfigPath('')
    setVlessLink('')
    setHy2Link('')
    setOvpnPath('')
    setOvpnUser('')
    setOvpnPassword('')
    setModeDraft('warp')
    setWarpKeySource('auto')
  }, [activeNode?.id])

  useEffect(() => {
    void load({ reset: true })
  }, [load, activeNode?.id])

  async function runAction(
    action: () => Promise<{ message?: string | null }>,
    okMessage: string,
    failMessage: string,
  ): Promise<boolean> {
    setBusy(true)
    try {
      const result = await action()
      success(result.message || okMessage)
      await load()
      return true
    } catch (err) {
      notifyError(err instanceof Error ? err.message : failMessage)
      return false
    } finally {
      setBusy(false)
    }
  }

  function runSingbox(action: 'start' | 'stop' | 'restart' | 'enable' | 'disable' | 'upgrade') {
    const messages = {
      start: 'sing-box запущен',
      stop: 'sing-box остановлен',
      restart: 'sing-box перезапущен',
      enable: 'Автозагрузка sing-box включена',
      disable: 'Автозагрузка sing-box выключена',
      upgrade: 'sing-box обновлён',
    } as const
    return runAction(() => postWarperSingbox(action), messages[action], 'Ошибка sing-box')
  }

  function confirmSingboxStop() {
    confirm({
      title: 'Остановить sing-box?',
      description:
        'Трафик через AZ-WARP перестанет ходить: домены и IP-подсети из списков AZ-WARP станут недоступны клиентам, пока sing-box не запустят снова. Чтобы выключить AZ-WARP совсем и вернуть эти домены в AntiZapret, нажмите «Выключить» вверху страницы.',
      confirmLabel: 'Остановить',
      destructive: true,
      onConfirm: async () => {
        await runSingbox('stop')
      },
    })
  }

  function confirmSingboxUpgrade() {
    confirm({
      title: 'Обновить sing-box?',
      description:
        'Будет установлена версия из установщика AZ-WARP. Конфиг проверяется заранее, затем служба перезапускается — соединения клиентов через AZ-WARP кратковременно оборвутся.',
      confirmLabel: 'Обновить',
      onConfirm: async () => {
        await runSingbox('upgrade')
      },
    })
  }

  function saveMtu() {
    if (mtuError || !mtuDirty) return
    return runAction(() => setWarperMtu(mtuNumber), `MTU установлен: ${mtuNumber}`, 'Не удалось сохранить MTU')
  }

  function saveLogLevel() {
    return runAction(
      () => setWarperLogLevel(logLevel),
      `Уровень логов: ${logLevel}`,
      'Не удалось сохранить уровень логов',
    )
  }

  function applyWarpMode() {
    const keySource = warpKeySource === 'auto' ? null : warpKeySource
    return runAction(() => setWarperModeWarp(keySource), 'Режим WARP применён', 'Не удалось переключить WARP')
  }

  function applySlaveMode() {
    if (slaveLink.trim() && !slaveLinkError) {
      return runAction(
        () => setWarperModeSlaveLink(extractProxyLink(slaveLink)),
        'Режим Slave применён',
        'Не удалось переключить Slave',
      )
    }
    const port = Number(slavePort)
    if (!slaveHost.trim() || !slaveKey.trim() || !Number.isFinite(port)) return
    return runAction(
      () => setWarperModeSlave(slaveHost.trim(), port, slaveKey.trim()),
      'Режим Slave применён',
      'Не удалось переключить Slave',
    )
  }

  function applyWgMode() {
    if (!wgConfigPath.trim()) return
    return runAction(
      () => setWarperModeWg(wgConfigPath.trim()),
      'Режим WireGuard применён',
      'Не удалось переключить WireGuard',
    )
  }

  function applyVlessMode() {
    if (!vlessLink.trim()) return
    return runAction(
      () => setWarperModeVless(extractProxyLink(vlessLink)),
      'Режим VLESS применён',
      'Не удалось переключить VLESS',
    )
  }

  function applyHy2Mode() {
    if (!hy2Link.trim()) return
    return runAction(
      () => setWarperModeHy2(extractProxyLink(hy2Link)),
      'Режим Hysteria2 применён',
      'Не удалось переключить Hysteria2',
    )
  }

  async function applyOpenVpnMode() {
    if (!ovpnPath.trim()) return
    const ok = await runAction(
      () => setWarperModeOpenVpn(ovpnPath.trim(), ovpnUser.trim() || null, ovpnUser.trim() ? ovpnPassword : null),
      'Режим OpenVPN применён',
      'Не удалось переключить OpenVPN',
    )
    if (ok) setOvpnPassword('')
  }

  function forgetOvpn() {
    if (!ovpnPath.trim()) return
    return runAction(
      () => forgetWarperOvpnCredentials(ovpnPath.trim()),
      'Логин и пароль удалены',
      'Не удалось удалить логин',
    )
  }

  async function saveFullVpn(enable: boolean) {
    await saveSwitch(fullVpn, enable, setFullVpn, () =>
      runAction(
        () => setWarperFullVpn(enable),
        `FullVPN ${enable ? 'включён' : 'выключен'}`,
        'Не удалось изменить FullVPN',
      ),
    )
  }

  async function saveAutopatch(enable: boolean) {
    await saveSwitch(autopatch, enable, setAutopatch, () =>
      runAction(
        () => setWarperAutopatch(enable),
        `Автопатч DNS ${enable ? 'включён' : 'выключен'}`,
        'Не удалось изменить автопатч',
      ),
    )
  }

  function saveSubnet() {
    const value = subnet.trim()
    if (!value || overlap || subnetError || !subnetDirty) return
    confirm({
      title: `Сменить fake-подсеть на ${value}?`,
      description:
        'Правила AZ-WARP и DNS-патч будут переприменены. Клиентам AntiZapret нужно переподключиться, иначе домены AZ-WARP у них перестанут открываться.',
      confirmLabel: 'Сменить подсеть',
      destructive: true,
      onConfirm: async () => {
        await runAction(() => setWarperSubnet(value), 'Подсеть обновлена', 'Не удалось сохранить подсеть')
      },
    })
  }

  function runResync() {
    return runAction(() => postWarperResync(), 'Состояние AZ-WARP восстановлено', 'Не удалось выполнить resync')
  }

  function confirmRestartKresd() {
    confirm({
      title: 'Перезапустить kresd?',
      description:
        'DNS-патч AZ-WARP будет собран заново, и оба резолвера AntiZapret (kresd@1 и kresd@2) перезапустятся. Несколько секунд клиенты не смогут разрешать имена.',
      confirmLabel: 'Перезапустить',
      onConfirm: async () => {
        await runAction(() => postWarperRestartKresd(), 'kresd перезапущен', 'Не удалось перезапустить kresd')
      },
    })
  }

  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <Spinner label="Загрузка настроек AZ-WARP..." />
      </div>
    )
  }

  const modeIcons = { warp: Cloud, slave: Server, wg: Shield, vless: Zap, hy2: Zap, openvpn: FileKey } as const
  const controlsDisabled = disabled || busy || updating || loadError != null

  return (
    <div className="wp-settings" data-warp-dirty={dirty}>
      <ConfirmDialogHost dialogProps={dialogProps} />
      {loadError && (
        <SettingsAlert variant="danger" title="Не удалось загрузить настройки AZ-WARP">
          <p>{loadError}</p>
          <div className="mt-3">
            <Button type="button" variant="secondary" size="sm" onClick={() => void load()}>
              <RefreshCw className="mr-1.5 h-4 w-4" />
              Повторить
            </Button>
          </div>
        </SettingsAlert>
      )}
      <div className="wp-groupbar">
        <div className="wp-subnav">
          {['Режим выхода', 'Сеть и sing-box', 'Обслуживание', 'Обновления'].map((label, i) => (
            <button type="button" aria-pressed={i === group} onClick={() => selectGroup(i)} key={label}>
              {label}
            </button>
          ))}
        </div>
        <Button variant="outline" size="sm" disabled={busy || updating} onClick={() => void load()}>
          <RefreshCw size={14} />
          Обновить
        </Button>
      </div>
      <div className="wp-mode">
        <strong>{formatOutboundMode(currentMode ?? null)}</strong>
        <span>MTU {savedMtu ?? '—'}</span>
        <span>Логи · {savedLogLevel ?? '—'}</span>
        <span>sing-box · {singbox ? singboxStateLabel(singbox) : '—'}</span>
        <span>FullVPN · {fullVpn ? 'включён' : 'выключен'}</span>
        {outboundLabel && <span>{outboundLabel}</span>}
        {disabled && <Badge variant="warning">Только просмотр</Badge>}
      </div>
      <div hidden={group !== 0}>
        <WarperSection
          title="Режим выхода"
          icon={Cloud}
          description="При ошибке узел сохранит прежний режим и настройки."
        >
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {OUTBOUND_MODE_OPTIONS.map((option) => {
              const Icon = modeIcons[option.id]
              const selected = modeDraft === option.id
              const active = currentMode === option.id
              return (
                <button
                  key={option.id}
                  type="button"
                  disabled={controlsDisabled}
                  aria-pressed={modeDraft === option.id}
                  data-warp-mode={option.id}
                  onClick={() => setModeDraft(option.id)}
                  className={cn(
                    'rounded-lg border p-4 text-left transition-colors',
                    selected ? 'border-primary bg-primary/5 ring-1 ring-primary/30' : 'hover:bg-muted/30',
                    disabled && 'opacity-60',
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="flex h-9 w-9 items-center justify-center rounded-md bg-muted">
                      <Icon className="h-4 w-4" />
                    </span>
                    {active && <Badge variant="success">Активен</Badge>}
                  </div>
                  <div className="mt-3 font-medium">{option.label}</div>
                  <p className="mt-1 text-xs text-muted-foreground">{option.description}</p>
                </button>
              )
            })}
          </div>

          {outbound && currentMode && ['vless', 'hy2', 'openvpn'].includes(currentMode) && (
            <div className="mt-3 flex flex-wrap gap-2 text-xs text-muted-foreground">
              {Object.entries(outbound).map(([key, value]) => (
                <span key={key} className="rounded border bg-muted/30 px-2 py-0.5 font-mono">
                  {key}: {Array.isArray(value) ? value.join(',') : String(value)}
                </span>
              ))}
            </div>
          )}

          <div className="mt-4 rounded-lg border bg-muted/10 p-4">
            {modeDraft === 'warp' && (
              <div className="space-y-4">
                <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
                  <div className="min-w-0 flex-1 space-y-2">
                    <Label htmlFor="warp-key-source">Источник WARP-ключа</Label>
                    <Select
                      value={warpKeySource}
                      onValueChange={(value) => setWarpKeySource(value as WarperWarpKeySource)}
                      disabled={controlsDisabled}
                    >
                      <SelectTrigger id="warp-key-source" className="w-full lg:max-w-sm">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {WARP_KEY_SOURCES.map((item) => (
                          <SelectItem key={item.value} value={item.value}>
                            {item.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <p className="text-xs text-muted-foreground">
                      {WARP_KEY_SOURCES.find((item) => item.value === warpKeySource)?.description}
                    </p>
                  </div>
                  <Button
                    className="w-full shrink-0 lg:w-auto"
                    disabled={controlsDisabled}
                    onClick={() => void applyWarpMode()}
                  >
                    Применить WARP
                  </Button>
                </div>

                {warpKeys.length > 0 && (
                  <div className="rounded-md border bg-background/40 px-3 py-2.5">
                    <p className="mb-2 text-xs font-medium text-muted-foreground">
                      Найденные ключи на узле ({warpKeys.length})
                    </p>
                    <ul className="grid gap-2 sm:grid-cols-2">
                      {warpKeys.map((key) => (
                        <li
                          key={key.path}
                          className={cn(
                            'flex min-w-0 items-start gap-2 rounded-md border bg-muted/20 px-2.5 py-2',
                            key.is_current && 'border-primary/50',
                          )}
                        >
                          <Cloud className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary/70" />
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="truncate text-sm font-medium">
                                {key.source ? keySourceLabel(key.source) : fileBasename(key.path)}
                              </span>
                              {key.is_current && <Badge variant="success">Текущий</Badge>}
                            </div>
                            <div className="truncate font-mono text-[11px] text-muted-foreground" title={key.path}>
                              {key.path}
                            </div>
                            {key.address && (
                              <div className="truncate font-mono text-[11px] text-muted-foreground">{key.address}</div>
                            )}
                          </div>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}

            {modeDraft === 'slave' && (
              <div className="space-y-4">
                <div className="space-y-1.5">
                  <Label htmlFor="slave-link">Ссылка донора</Label>
                  <Input
                    id="slave-link"
                    className="font-mono text-sm"
                    placeholder="ss://…"
                    value={slaveLink}
                    disabled={controlsDisabled}
                    aria-invalid={Boolean(slaveLinkError)}
                    onChange={(e) => setSlaveLink(e.target.value)}
                  />
                  <FieldError message={slaveLinkError} />
                  <p className="text-xs text-muted-foreground">
                    Выполните <code>warperslave link</code> на доноре и вставьте ссылку или всю строку вывода.
                  </p>
                </div>
                <div className="grid gap-3 sm:grid-cols-3">
                  <div className="space-y-1.5">
                    <Label htmlFor="slave-host">Host</Label>
                    <Input
                      id="slave-host"
                      placeholder="1.2.3.4"
                      value={slaveHost}
                      disabled={controlsDisabled}
                      onChange={(e) => setSlaveHost(e.target.value)}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="slave-port">Port</Label>
                    <Input
                      id="slave-port"
                      type="number"
                      placeholder="8444"
                      value={slavePort}
                      disabled={controlsDisabled}
                      aria-invalid={Boolean(slavePortError)}
                      onChange={(e) => setSlavePort(e.target.value)}
                    />
                    <FieldError message={slavePortError} />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="slave-key">SS-key</Label>
                    <Input
                      id="slave-key"
                      placeholder="ss-key"
                      value={slaveKey}
                      disabled={controlsDisabled}
                      onChange={(e) => setSlaveKey(e.target.value)}
                    />
                  </div>
                </div>
                <div className="flex justify-end">
                  <Button
                    className="w-full sm:w-auto"
                    disabled={controlsDisabled || !slaveReady}
                    onClick={() => void applySlaveMode()}
                  >
                    Применить Slave
                  </Button>
                </div>
              </div>
            )}

            {modeDraft === 'wg' && (
              <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
                <div className="min-w-0 flex-1 space-y-2">
                  <Label htmlFor="wg-config">Файл WireGuard</Label>
                  {wgConfigs.length > 0 ? (
                    <Select value={wgConfigPath} onValueChange={setWgConfigPath} disabled={controlsDisabled}>
                      <SelectTrigger id="wg-config" className="w-full lg:max-w-lg font-mono text-sm">
                        <SelectValue placeholder="Выберите .conf" />
                      </SelectTrigger>
                      <SelectContent>
                        {wgConfigs.map((path) => (
                          <SelectItem key={path} value={path} className="font-mono text-xs">
                            {path}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  ) : (
                    <Input
                      id="wg-config"
                      className="font-mono text-sm"
                      placeholder="/root/vpn.conf"
                      value={wgConfigPath}
                      disabled={controlsDisabled}
                      onChange={(e) => setWgConfigPath(e.target.value)}
                    />
                  )}
                  <p className="text-xs text-muted-foreground">
                    Конфиги из /root/ и /root/warper/. PresharedKey необязателен, MTU и DNS берутся из файла.
                  </p>
                </div>
                <Button
                  className="w-full shrink-0 lg:w-auto"
                  disabled={controlsDisabled || !wgReady}
                  onClick={() => void applyWgMode()}
                >
                  Применить WireGuard
                </Button>
              </div>
            )}

            {modeDraft === 'vless' && (
              <div className="space-y-3">
                <div className="space-y-1.5">
                  <Label htmlFor="vless-link">Ссылка vless://</Label>
                  <Input
                    id="vless-link"
                    className="font-mono text-sm"
                    placeholder="vless://uuid@host:443?security=reality&…"
                    value={vlessLink}
                    disabled={controlsDisabled}
                    aria-invalid={Boolean(vlessError)}
                    onChange={(e) => setVlessLink(e.target.value)}
                  />
                  <FieldError message={vlessError} />
                  <p className="text-xs text-muted-foreground">
                    Reality, транспорты ws / grpc / httpupgrade / http, flow xtls-rprx-vision. VLESS Encryption
                    (mlkem768x25519plus) в sing-box не поддерживается. Свой донор выдаёт ссылку командой{' '}
                    <code>warperslave link</code>.
                  </p>
                </div>
                <div className="flex justify-end">
                  <Button
                    className="w-full sm:w-auto"
                    disabled={controlsDisabled || !vlessReady}
                    onClick={() => void applyVlessMode()}
                  >
                    Применить VLESS
                  </Button>
                </div>
              </div>
            )}

            {modeDraft === 'hy2' && (
              <div className="space-y-3">
                <div className="space-y-1.5">
                  <Label htmlFor="hy2-link">Ссылка hy2://</Label>
                  <Input
                    id="hy2-link"
                    className="font-mono text-sm"
                    placeholder="hy2://password@host:443?sni=…"
                    value={hy2Link}
                    disabled={controlsDisabled}
                    aria-invalid={Boolean(hy2Error)}
                    onChange={(e) => setHy2Link(e.target.value)}
                  />
                  <FieldError message={hy2Error} />
                  <p className="text-xs text-muted-foreground">
                    Поддерживаются obfs salamander, диапазоны портов и пиннинг сертификата (pinSHA256).
                  </p>
                </div>
                <div className="flex justify-end">
                  <Button
                    className="w-full sm:w-auto"
                    disabled={controlsDisabled || !hy2Ready}
                    onClick={() => void applyHy2Mode()}
                  >
                    Применить Hysteria2
                  </Button>
                </div>
              </div>
            )}

            {modeDraft === 'openvpn' && (
              <div className="space-y-4">
                <div className="space-y-2">
                  <Label htmlFor="ovpn-config">Файл .ovpn</Label>
                  {ovpnConfigs.length > 0 ? (
                    <Select value={ovpnPath} onValueChange={setOvpnPath} disabled={controlsDisabled}>
                      <SelectTrigger id="ovpn-config" className="w-full lg:max-w-lg font-mono text-sm">
                        <SelectValue placeholder="Выберите .ovpn" />
                      </SelectTrigger>
                      <SelectContent>
                        {ovpnConfigs.map((item) => (
                          <SelectItem key={item.path} value={item.path} className="font-mono text-xs">
                            {item.path}
                            {item.server ? ` → ${item.server}` : ''}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  ) : (
                    <Input
                      id="ovpn-config"
                      className="font-mono text-sm"
                      placeholder="/root/provider.ovpn"
                      value={ovpnPath}
                      disabled={controlsDisabled}
                      onChange={(e) => setOvpnPath(e.target.value)}
                    />
                  )}
                  <p className="text-xs text-muted-foreground">
                    Файлы из /root/ и /root/warper/. dev tap и статический ключ sing-box не поддерживает.
                  </p>
                </div>

                {(selectedOvpn?.needs_auth ?? !selectedOvpn) && (
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <Label htmlFor="ovpn-user">Логин</Label>
                      <Input
                        id="ovpn-user"
                        autoComplete="off"
                        placeholder={
                          selectedOvpn?.saved_user ? `Сохранён: ${selectedOvpn.saved_user}` : 'если требуется'
                        }
                        value={ovpnUser}
                        disabled={controlsDisabled}
                        onChange={(e) => setOvpnUser(e.target.value)}
                      />
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="ovpn-password">Пароль</Label>
                      <Input
                        id="ovpn-password"
                        type="password"
                        autoComplete="new-password"
                        value={ovpnPassword}
                        disabled={controlsDisabled || !ovpnUser.trim()}
                        aria-invalid={ovpnPasswordMissing || ovpnPasswordWithoutUser}
                        onChange={(e) => setOvpnPassword(e.target.value)}
                      />
                      <FieldError
                        message={
                          ovpnPasswordWithoutUser
                            ? 'Введите логин вместе с паролем'
                            : ovpnPasswordMissing
                              ? 'Введите пароль для этого логина'
                              : null
                        }
                      />
                    </div>
                    <p className="text-xs text-muted-foreground sm:col-span-2">
                      Логин и пароль запоминаются для каждого .ovpn отдельно. Оставьте поля пустыми, чтобы использовать
                      сохранённые.
                    </p>
                  </div>
                )}

                <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center sm:justify-between">
                  {selectedOvpn?.saved_user ? (
                    <Button variant="outline" size="sm" disabled={controlsDisabled} onClick={() => void forgetOvpn()}>
                      Забыть логин ({selectedOvpn.saved_user})
                    </Button>
                  ) : (
                    <span />
                  )}
                  <Button
                    className="w-full sm:w-auto"
                    disabled={controlsDisabled || !ovpnReady}
                    onClick={() => void applyOpenVpnMode()}
                  >
                    Применить OpenVPN
                  </Button>
                </div>
              </div>
            )}
          </div>
        </WarperSection>
      </div>
      <div hidden={group !== 1} className="wp-pair">
        <WarperSection title="Сеть WARP" icon={Network} description="FullVPN, автопатч DNS и fake-подсеть">
          <div className="space-y-4">
            {group === 1 && <DnsTransport disabled={controlsDisabled || onReplica} />}
            <div className="flex items-center justify-between gap-3 rounded-lg border p-3">
              <div>
                <div className="text-sm font-medium">FullVPN</div>
                <p className="text-xs text-muted-foreground">WARP-резолвинг доменов и для клиентов full VPN</p>
              </div>
              <Switch
                checked={fullVpn}
                disabled={controlsDisabled}
                aria-label={`FullVPN: ${fullVpn ? 'включён' : 'выключен'}`}
                onCheckedChange={(checked) => void saveFullVpn(checked)}
              />
            </div>
            <div className="flex items-center justify-between gap-3 rounded-lg border p-3">
              <div>
                <div className="text-sm font-medium">Автопатч DNS при загрузке</div>
                <p className="text-xs text-muted-foreground">Служба warper-autopatch переприменяет патч kresd</p>
              </div>
              <Switch
                checked={Boolean(autopatch)}
                disabled={controlsDisabled || autopatch === null}
                aria-label={`Автопатч DNS: ${autopatch ? 'включён' : 'выключен'}`}
                onCheckedChange={(checked) => void saveAutopatch(checked)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="warp-subnet">Fake-подсеть</Label>
              <div className="flex gap-2">
                <Input
                  id="warp-subnet"
                  placeholder={DEFAULT_FAKE_SUBNET}
                  value={subnet}
                  disabled={controlsDisabled}
                  aria-invalid={Boolean(subnetError)}
                  onChange={(e) => setSubnet(e.target.value)}
                />
                <Button
                  disabled={controlsDisabled || !subnetDirty || Boolean(subnetError || overlap)}
                  onClick={saveSubnet}
                >
                  Сохранить
                </Button>
              </div>
              <FieldError message={subnetError} />
              {subnetDirty && overlap && (
                <p role="alert" className="text-sm text-destructive">
                  Пересечение с {overlap} на узле. Выберите другую подсеть.
                </p>
              )}
              <p className="text-xs text-muted-foreground">
                По умолчанию {DEFAULT_FAKE_SUBNET}. Не используйте 198.18.0.0/15 (занят AntiZapret) и 172.16.0.0/12 (пул
                Docker). После смены подсети клиентам нужно переподключиться.
              </p>
            </div>
          </div>
        </WarperSection>

        <WarperSection title="Параметры sing-box" icon={Gauge} description="MTU и уровень логирования">
          <div className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="warper-mtu">MTU</Label>
              <div className="flex gap-2">
                <Input
                  id="warper-mtu"
                  type="number"
                  min={MTU_MIN}
                  max={MTU_MAX}
                  placeholder="1420"
                  value={mtu}
                  disabled={controlsDisabled}
                  aria-invalid={Boolean(mtuError)}
                  onChange={(e) => setMtu(e.target.value)}
                />
                <Button disabled={controlsDisabled || !mtuDirty || Boolean(mtuError)} onClick={() => void saveMtu()}>
                  Сохранить
                </Button>
              </div>
              {mtuError ? (
                <FieldError message={mtuError} />
              ) : (
                <p className="text-xs text-muted-foreground">
                  {MTU_MIN}–{MTU_MAX}, по умолчанию 1420. Снижайте при обрывах на мобильных сетях.
                </p>
              )}
            </div>
            <div className="space-y-2">
              <Label>Уровень логов</Label>
              <div className="flex gap-2">
                <Select value={logLevel || undefined} onValueChange={setLogLevel} disabled={controlsDisabled}>
                  <SelectTrigger aria-label="Уровень логов">
                    <SelectValue placeholder="Неизвестно" />
                  </SelectTrigger>
                  <SelectContent>
                    {LOG_LEVELS.map((level) => (
                      <SelectItem key={level} value={level}>
                        {level}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Button disabled={controlsDisabled || !logLevelDirty} onClick={() => void saveLogLevel()}>
                  Сохранить
                </Button>
              </div>
            </div>
          </div>
        </WarperSection>
      </div>

      <div hidden={group !== 2} className="wp-pair">
        <WarperSection
          title="Управление sing-box"
          icon={RotateCw}
          description="Запуск, остановка, автозагрузка и обновление бинарника sing-box"
        >
          <div className="space-y-4">
            {singbox && (
              <div className="flex flex-col gap-3 rounded-lg border p-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <span
                    className={cn(
                      'h-2.5 w-2.5 rounded-full',
                      singbox.active
                        ? 'bg-emerald-500'
                        : singbox.state === 'failed'
                          ? 'bg-destructive'
                          : 'bg-muted-foreground/50',
                    )}
                    aria-hidden
                  />
                  <span className="font-medium">{singboxStateLabel(singbox)}</span>
                  {singbox.version && <Badge variant="outline">sing-box {singbox.version}</Badge>}
                  {!singbox.active && singbox.state !== 'failed' && (
                    <span className="text-xs text-muted-foreground">трафик через AZ-WARP не идёт</span>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-xs text-muted-foreground">Запуск при загрузке узла</span>
                  <Switch
                    checked={singbox.enabled}
                    disabled={controlsDisabled}
                    aria-label="Запуск sing-box при загрузке узла"
                    onCheckedChange={(checked) => void runSingbox(checked ? 'enable' : 'disable')}
                  />
                </div>
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              {!singbox?.active && (
                <Button size="sm" disabled={controlsDisabled} onClick={() => void runSingbox('start')}>
                  <Play className="mr-1.5 h-4 w-4" />
                  Запустить
                </Button>
              )}
              {(!singbox || singbox.active) && (
                <>
                  <Button
                    size="sm"
                    variant={singbox ? 'default' : 'secondary'}
                    disabled={controlsDisabled}
                    onClick={() => void runSingbox('restart')}
                  >
                    <RefreshCw className="mr-1.5 h-4 w-4" />
                    Перезапустить
                  </Button>
                  <Button size="sm" variant="outline" disabled={controlsDisabled} onClick={confirmSingboxStop}>
                    <Square className="mr-1.5 h-4 w-4" />
                    Остановить
                  </Button>
                </>
              )}
              {singbox && (
                <Button size="sm" variant="outline" disabled={controlsDisabled} onClick={confirmSingboxUpgrade}>
                  <ArrowUpCircle className="mr-1.5 h-4 w-4" />
                  Обновить sing-box
                </Button>
              )}
            </div>
          </div>
        </WarperSection>

        <WarperSection
          title="Обслуживание"
          icon={Wrench}
          description="Восстановление правил после пересборки AntiZapret и подсети клиентов"
        >
          <div className="space-y-4">
            <div className="flex flex-col gap-3 rounded-lg border p-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <div className="flex items-center gap-2 text-sm font-medium">
                  <ShieldCheck className="h-4 w-4 text-primary" />
                  Восстановить (resync)
                </div>
                <p className="text-xs text-muted-foreground">
                  Переприменяет правила FORWARD, ipset, маршруты и патч kresd. Узел делает это сам раз в 10 минут и
                  после ночной пересборки AntiZapret.
                </p>
              </div>
              <Button size="sm" variant="secondary" disabled={controlsDisabled} onClick={() => void runResync()}>
                Запустить resync
              </Button>
            </div>

            <div className="flex flex-col gap-3 rounded-lg border p-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <div className="flex items-center gap-2 text-sm font-medium">
                  <RotateCw className="h-4 w-4 text-primary" />
                  Перезапустить kresd
                </div>
                <p className="text-xs text-muted-foreground">
                  Собирает DNS-патч заново и перезапускает резолверы, даже если список доменов не менялся. Помогает,
                  если домены AZ-WARP перестали открываться, а resync не помог. Нужен AZ-WARP 1.5.1.
                </p>
              </div>
              <Button size="sm" variant="secondary" disabled={controlsDisabled} onClick={confirmRestartKresd}>
                Перезапустить kresd
              </Button>
            </div>

            {Object.keys(subnets).length > 0 && (
              <dl className="grid gap-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
                {Object.entries(subnets).map(([key, value]) => (
                  <div key={key} className="rounded-md border bg-muted/20 px-3 py-2">
                    <dt className="text-xs text-muted-foreground">{SUBNET_LABELS[key] ?? key}</dt>
                    <dd className="mt-0.5 font-mono text-xs">{value || '—'}</dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
        </WarperSection>
      </div>
      <div hidden={group !== 3}>
        <WarperUpdatesSection
          health={health}
          onUpdatingChange={setUpdating}
          onUpdated={() => {
            void load()
            onUpdated?.()
          }}
        />
      </div>
    </div>
  )
}
