import '@/styles/portal.css'
import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useParams } from 'react-router-dom'
import {
  ArrowLeftRight,
  CalendarDays,
  CheckCircle2,
  ChevronDown,
  Copy,
  Download,
  ExternalLink,
  Link2,
  Shield,
  UserRound,
} from 'lucide-react'
import {
  dismissPublicPortalBanner,
  fetchPublicPortalMeta,
  PortalLinkError,
  redeemPublicPortalCode,
  type PortalBanner,
  type PortalClientEntry,
  type PortalFileMeta,
  type PortalMetaResponse,
} from '@/api/client'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import Spinner from '@/components/ui/Spinner'
import { closedAccessCopy } from '@/lib/closedAccess'
import { copyText } from '@/lib/clipboard'
import { parseTimestamp } from '@/lib/datetime'
import {
  OPENVPN_TRANSPORT_LABEL,
  OPENVPN_TRANSPORT_ORDER,
  defaultTransport,
  groupOpenVpnFiles,
  type OpenVpnFamilyGroup,
  type OpenVpnTransport,
} from '@/lib/portalOpenVpnGroups'
import {
  normalizePortalNodes,
  pickPortalSelection,
  portalClientKey,
  portalProfileLabel,
  portalStatusForProtocol,
} from '@/lib/portalNodes'
import {
  PORTAL_OS_OPTIONS as OS_OPTIONS,
  resolveAppDownload,
  type PortalOsId,
} from '@/lib/portalAppDownloads'
import { cn } from '@/lib/utils'
import { protocolModuleLabel } from '@/lib/vpnTypes'
import type { ClosedAccessView } from '@/types'

type OsId = PortalOsId
type KitStep = 'install' | 'profile' | 'connect'

function detectOs(): OsId {
  const ua = navigator.userAgent || ''
  if (/Android/i.test(ua)) return 'android'
  if (/iPhone|iPad|iPod/i.test(ua)) return 'ios'
  if (/Mac OS X|Macintosh/i.test(ua) && !/iPhone|iPad|iPod/i.test(ua)) return 'mac'
  if (/Linux/i.test(ua)) return 'linux'
  return 'windows'
}

function connectHint(protocol: string, os: OsId): string {
  if (protocol === 'openvpn') {
    if (os === 'linux') {
      return 'Подключитесь через NetworkManager или командой sudo openvpn --config <файл>.ovpn.'
    }
    return 'В OpenVPN Connect включите переключатель рядом с добавленным профилем.'
  }
  if (protocol === 'wireguard') {
    if (os === 'linux') return 'Подключение: sudo wg-quick up <имя>.conf'
    if (os === 'windows' || os === 'mac')
      return 'В WireGuard выберите добавленный туннель и нажмите «Подключить» (Activate).'
    return 'В WireGuard включите переключатель рядом с добавленным туннелем.'
  }
  return 'В приложении Amnezia выберите добавленный профиль и подключитесь. Обычный WireGuard не подойдёт.'
}

/** Как передать скачанный файл приложению: на каждой системе по-своему. */
function profileHint(protocol: string, os: OsId, canImport: boolean): string {
  const app =
    protocol === 'openvpn' ? 'OpenVPN Connect' : protocol === 'wireguard' ? 'WireGuard' : 'AmneziaWG'
  const lead = canImport
    ? 'Нажмите «Импорт в OpenVPN». Если не сработает, скачайте файл. '
    : 'Скачайте файл. '
  if (os === 'ios') {
    return `${lead}Затем откройте «Файлы» → «Загрузки», нажмите на файл, «Поделиться» и выберите ${app}.`
  }
  if (os === 'android') {
    return `${lead}Затем в ${app} нажмите «+», выберите импорт из файла и укажите файл из папки «Загрузки».`
  }
  if (os === 'linux') return `${lead}Команда для подключения в шаге 3.`
  return `${lead}Затем в ${app} выберите импорт из файла и укажите скачанный файл.`
}

type FileRoute = 'antizapret' | 'vpn'

function fileRoute(filename: string): FileRoute | null {
  const match = /(?:^|-)(AZ|VPN)-/i.exec(filename)
  if (!match) return null
  return match[1].toUpperCase() === 'AZ' ? 'antizapret' : 'vpn'
}

const ROUTE_TITLE: Record<FileRoute, string> = {
  antizapret: 'Только заблокированные сайты',
  vpn: 'Весь трафик через VPN',
}

const ROUTE_HINT: Record<FileRoute, string> = {
  antizapret: 'Подойдёт большинству: остальные сайты открываются напрямую.',
  vpn: 'Через сервер идёт всё, что делает устройство.',
}

function isAmneziaVpnFile(filename: string): boolean {
  return filename.toLowerCase().endsWith('.vpn')
}

/** Сначала «Только заблокированные сайты», внутри — обычный файл раньше файла AmneziaVPN. */
function fileRank(file: PortalFileMeta): number {
  const route = fileRoute(file.filename)
  return (route === 'antizapret' ? 0 : route === 'vpn' ? 2 : 4) + (isAmneziaVpnFile(file.filename) ? 1 : 0)
}

/** Первый вариант — главный, остальные свёрнуты: человеку нужен один файл. */
function FileVariants({ children }: { children: ReactNode[] }) {
  const [main, ...rest] = children
  return (
    <>
      {main}
      {rest.length > 0 && (
        <details className="rounded-xl border border-white/10 px-3.5 py-1">
          <summary className="flex min-h-[44px] cursor-pointer items-center text-sm font-medium text-slate-200">
            Другие маршруты и форматы ({rest.length})
          </summary>
          <div className="space-y-2.5 pb-2.5">{rest}</div>
        </details>
      )}
    </>
  )
}

/** Prefer OpenVPN → AWG2 → AWG → WG when choosing the initial protocol tab. */
function preferredProtocol(protocols: string[]): string {
  for (const key of ['openvpn', 'amneziawg2', 'amneziawg', 'wireguard']) {
    if (protocols.includes(key)) return key
  }
  return protocols[0] || ''
}

function statusToneClass(status?: string) {
  if (!status) return 'text-slate-300 bg-white/5 border-white/10'
  if (status === 'blocked' || status === 'expired') {
    return 'text-amber-300 bg-amber-500/15 border-amber-500/30'
  }
  return 'text-emerald-300 bg-emerald-500/15 border-emerald-500/30'
}

function formatPortalDate(value: string | null): string {
  if (!value) return ''
  const date = parseTimestamp(value)
  if (!date) return value
  return new Intl.DateTimeFormat('ru-RU', {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(date)
}

function portalExpiresLabel(status?: { expires_at: string | null; expires_label: string }): string {
  const date = parseTimestamp(status?.expires_at)
  if (!date) return status?.expires_label || '—'
  const until = new Intl.DateTimeFormat('ru-RU').format(date)
  const msLeft = date.getTime() - Date.now()
  if (msLeft <= 0) return `истёк ${until}`
  return `${Math.floor(msLeft / 86_400_000)} дн. (до ${until})`
}

function StatCard({
  label,
  value,
  icon,
  tone,
}: {
  label: string
  value: string
  icon: ReactNode
  tone?: string
}) {
  return (
    <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-3.5 backdrop-blur-sm">
      <div className="mb-2 flex items-center justify-between gap-2">
        <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-slate-400">{label}</p>
        <span className={cn('inline-flex h-7 w-7 items-center justify-center rounded-lg border', tone)}>
          {icon}
        </span>
      </div>
      <p className="break-words text-base font-semibold text-slate-50 sm:text-lg">{value}</p>
    </div>
  )
}

function KitPanel({
  open,
  onToggle,
  step,
  title,
  children,
}: {
  open: boolean
  onToggle: () => void
  step: number
  title: string
  children: ReactNode
}) {
  return (
    <div
      className={cn(
        'overflow-hidden rounded-2xl border transition-colors',
        open ? 'border-cyan-400/40 bg-cyan-400/[0.06]' : 'border-white/10 bg-white/[0.02]',
      )}
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className="flex w-full items-center gap-3 px-4 py-3.5 text-left"
      >
        <span
          className={cn(
            'flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-bold',
            open ? 'bg-cyan-400 text-slate-950' : 'bg-white/10 text-slate-200',
          )}
        >
          {step}
        </span>
        <span className="flex-1 text-sm font-semibold text-slate-100">{title}</span>
        <ChevronDown size={18} className={cn('text-slate-400 transition-transform', open && 'rotate-180')} />
      </button>
      {open && <div className="space-y-3 border-t border-white/10 px-4 py-4">{children}</div>}
    </div>
  )
}

const PRIMARY_BUTTON = 'rp-primary gap-1.5'
const SECONDARY_BUTTON = 'gap-1.5 border border-white/15 bg-transparent text-slate-100 hover:bg-white/10'

function FileActions({
  file,
  primary = false,
  onCopied,
}: {
  file: PortalFileMeta
  /** Главная кнопка на экране одна: у остальных вариантов обводка. */
  primary?: boolean
  onCopied: (ok: boolean) => void
}) {
  const isOpenVpn = file.vpn_type === 'openvpn' || file.filename.toLowerCase().endsWith('.ovpn')
  return (
    <div className="rp-download flex flex-wrap gap-2">
      {isOpenVpn && file.openvpn_import_url && (
        <Button asChild className={primary ? PRIMARY_BUTTON : SECONDARY_BUTTON}>
          <a href={file.openvpn_import_url}>
            <ExternalLink size={16} />
            Импорт в OpenVPN
          </a>
        </Button>
      )}
      <Button
        asChild
        className={primary && !(isOpenVpn && file.openvpn_import_url) ? PRIMARY_BUTTON : SECONDARY_BUTTON}
      >
        <a href={file.download_url} download={file.filename}>
          <Download size={16} />
          Скачать
        </a>
      </Button>
      <Button
        type="button"
        variant="outline"
        size="icon"
        className="border-white/15 bg-transparent text-slate-100 hover:bg-white/10"
        title="Скопировать ссылку на файл"
        aria-label="Скопировать ссылку на файл"
        onClick={async () => {
          let ok = false
          try {
            ok = await copyText(file.download_url)
          } catch {
            ok = false
          }
          onCopied(ok)
        }}
      >
        <Copy size={16} />
      </Button>
    </div>
  )
}

function OpenVpnFamilyCard({
  group,
  primary,
  onCopied,
}: {
  group: OpenVpnFamilyGroup
  primary: boolean
  onCopied: (ok: boolean) => void
}) {
  const available = OPENVPN_TRANSPORT_ORDER.filter((t) => group.byTransport[t])
  const [transport, setTransport] = useState<OpenVpnTransport>(() => defaultTransport(group))
  const selected = group.byTransport[transport] || group.byTransport[defaultTransport(group)]

  useEffect(() => {
    if (!group.byTransport[transport]) {
      const next = defaultTransport(group)
      if (next !== transport) setTransport(next)
    }
  }, [group, transport])

  if (!selected) return null
  const route = fileRoute(selected.filename)

  return (
    <div className="space-y-3 rounded-xl border border-white/10 bg-black/20 p-3.5">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <p className="text-sm font-medium text-slate-100">{route ? ROUTE_TITLE[route] : group.title}</p>
          {route && <p className="text-xs text-slate-300">{ROUTE_HINT[route]}</p>}
          <p className="break-all text-xs text-slate-400">{selected.filename}</p>
        </div>
        {available.length > 1 && (
          <div className="rp-transport" role="group" aria-label="Транспорт">
            {available.map((t) => (
              <button
                key={t}
                type="button"
                aria-pressed={transport === t}
                onClick={() => setTransport(t)}
                className={cn(
                  'min-h-[44px] rounded-lg border px-3 text-xs font-semibold transition-colors',
                  transport === t
                    ? 'border-cyan-400/50 bg-cyan-400/15 text-cyan-200'
                    : 'border-white/10 text-slate-400 hover:bg-white/5 hover:text-slate-200',
                )}
              >
                {OPENVPN_TRANSPORT_LABEL[t]}
              </button>
            ))}
          </div>
        )}
      </div>
      {available.length > 1 && (
        <p className="text-xs text-slate-400">UDP быстрее. TCP берите, если UDP не подключается.</p>
      )}
      <FileActions file={selected} primary={primary} onCopied={onCopied} />
    </div>
  )
}

function ProfileFileList({
  files,
  protocol,
  onCopied,
}: {
  files: PortalFileMeta[]
  protocol: string
  onCopied: (ok: boolean) => void
}) {
  if (files.length === 0) {
    return <p className="text-sm text-slate-400">Файлы профиля для этого протокола не найдены.</p>
  }

  if (protocol === 'openvpn') {
    const groups = groupOpenVpnFiles(files)
    return (
      <FileVariants>
        {groups.map((group, index) => (
          <OpenVpnFamilyCard key={group.key} group={group} primary={index === 0} onCopied={onCopied} />
        ))}
      </FileVariants>
    )
  }

  return (
    <FileVariants>
      {[...files]
        .sort((a, b) => fileRank(a) - fileRank(b))
        .map((file, index) => {
          const route = fileRoute(file.filename)
          return (
            <div key={file.file_id} className="space-y-3 rounded-xl border border-white/10 bg-black/20 p-3.5">
              <div className="min-w-0">
                <p className="text-sm font-medium text-slate-100">
                  {route ? ROUTE_TITLE[route] : file.label}
                </p>
                {route && <p className="text-xs text-slate-300">{ROUTE_HINT[route]}</p>}
                {isAmneziaVpnFile(file.filename) && (
                  <p className="text-xs text-slate-300">
                    Этот файл открывает только приложение{' '}
                    <a
                      href="https://amnezia.org/en/downloads"
                      target="_blank"
                      rel="noreferrer"
                      className="text-cyan-300 underline underline-offset-2"
                    >
                      AmneziaVPN
                    </a>
                    .
                  </p>
                )}
                <p className="break-all text-xs text-slate-400">{file.filename}</p>
              </div>
              <FileActions file={file} primary={index === 0} onCopied={onCopied} />
            </div>
          )
        })}
    </FileVariants>
  )
}

function preferredClientProtocol(client: PortalClientEntry | null | undefined, current = ''): string {
  if (!client) return ''
  const available = client.protocols.length ? client.protocols : client.files.map((file) => file.vpn_type)
  return available.includes(current) ? current : preferredProtocol(available)
}

/** Баннер закрытого доступа (спека 7.4): конфиги остаются доступны. */
function ClosedAccessBanner({
  view,
  onRedeem,
  redeemAvailable,
}: {
  view: ClosedAccessView
  onRedeem: () => void
  redeemAvailable: boolean
}) {
  const copy = closedAccessCopy(view)
  if (!copy) return null
  const danger = copy.tone === 'danger'
  return (
    <section
      role="status"
      className={cn(
        'space-y-3 rounded-3xl border p-4 backdrop-blur-sm sm:p-5',
        danger ? 'border-rose-400/40 bg-rose-500/10' : 'border-amber-400/40 bg-amber-500/10',
      )}
    >
      <div>
        <h2 className={cn('text-base font-semibold', danger ? 'text-rose-200' : 'text-amber-200')}>
          {copy.title}
        </h2>
        {copy.description && <p className="mt-1 text-xs text-slate-300">{copy.description}</p>}
        {!view.contact_url && (
          <p className="mt-1 text-xs text-slate-300">
            Чтобы вернуть или продлить доступ, обратитесь к администратору.
          </p>
        )}
      </div>
      <div className="flex flex-wrap gap-2">
        {copy.canRedeem && redeemAvailable && (
          <Button type="button" size="sm" className={PRIMARY_BUTTON} onClick={onRedeem}>
            {copy.redeemLabel}
          </Button>
        )}
        {copy.canRequest && view.contact_url && (
          <Button type="button" size="sm" className={SECONDARY_BUTTON} asChild>
            <a href={`${view.contact_url}?start=pay`} target="_blank" rel="noreferrer">
              Запросить продление
            </a>
          </Button>
        )}
        {copy.canContact && view.contact_url && (
          <Button type="button" size="sm" className={SECONDARY_BUTTON} asChild>
            <a href={`${view.contact_url}?start=chat`} target="_blank" rel="noreferrer">
              Написать администратору
            </a>
          </Button>
        )}
      </div>
    </section>
  )
}

/** Баннер портала (Stage 4): уведомление о массовой операции с серверами. */
function PortalBannerCard({ banner, onDismiss }: { banner: PortalBanner; onDismiss: () => void }) {
  return (
    <section
      role="status"
      className="flex items-start gap-3 rounded-3xl border border-cyan-400/40 bg-cyan-500/10 p-4 backdrop-blur-sm sm:p-5"
    >
      <div className="min-w-0 flex-1">
        <p className="whitespace-pre-line text-sm text-slate-100">{banner.text}</p>
      </div>
      <Button
        type="button"
        size="sm"
        variant="outline"
        className="shrink-0 border-white/15 bg-white/[0.03] text-slate-100 hover:bg-white/10"
        onClick={onDismiss}
      >
        Понятно
      </Button>
    </section>
  )
}

export default function PortalPage() {
  const { token = '' } = useParams()
  const [data, setData] = useState<PortalMetaResponse | null>(null)
  const [error, setError] = useState<{ message: string; deadLink: boolean } | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [loading, setLoading] = useState(true)
  const [os, setOs] = useState<OsId>(() => detectOs())
  const [choice, setChoice] = useState({ nodeId: null as number | null, clientKey: '', protocol: '' })
  const { nodeId: selectedNodeId, clientKey: selectedClientKey, protocol } = choice
  const [openStep, setOpenStep] = useState<KitStep>('install')
  const [toast, setToast] = useState<string | null>(null)
  const [redeemCode, setRedeemCode] = useState('')
  const [redeeming, setRedeeming] = useState(false)
  const [redeemError, setRedeemError] = useState<string | null>(null)
  const [redeemResult, setRedeemResult] = useState<string | null>(null)
  const [metaRefreshError, setMetaRefreshError] = useState<string | null>(null)
  const [bannerDismissed, setBannerDismissed] = useState(false)
  const redeemSectionRef = useRef<HTMLElement | null>(null)
  const redeemInputRef = useRef<HTMLInputElement | null>(null)
  function nextStep(step: KitStep) {
    setOpenStep(step)
    requestAnimationFrame(() => {
      const target = document.querySelector<HTMLButtonElement>('.rp-steps [aria-expanded=true]')
      target?.focus({ preventScroll: true })
      target?.scrollIntoView?.({ block: 'start' })
    })
  }
  const requests = useLatestRequest(token)
  const tokenRef = useRef(token)
  tokenRef.current = token

  useEffect(() => {
    setError(null)
    setData(null)
    setMetaRefreshError(null)
    setBannerDismissed(false)
    setRedeemError(null)
    setRedeemResult(null)
    setToast(null)
    setOpenStep('install')
    setRedeemCode('')
    setRedeeming(false)
    if (!token) {
      setError({ message: 'Ссылка недействительна', deadLink: true })
      setLoading(false)
      return
    }
    let cancelled = false
    setLoading(true)
    fetchPublicPortalMeta(token)
      .then((meta) => {
        if (cancelled) return
        const first = pickPortalSelection(normalizePortalNodes(meta), null, '')
        setData(meta)
        setChoice({
          nodeId: first.node?.node_id ?? null,
          clientKey: first.client ? portalClientKey(first.client) : '',
          protocol: preferredClientProtocol(first.client),
        })
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setError({
          message: err instanceof Error ? err.message : 'Ошибка загрузки',
          deadLink: err instanceof PortalLinkError,
        })
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [token, reloadKey])

  useEffect(() => {
    if (!toast) return
    const t = window.setTimeout(() => setToast(null), 2200)
    return () => window.clearTimeout(t)
  }, [toast])

  function applyPortalMeta(meta: PortalMetaResponse) {
    const refreshedNodes = normalizePortalNodes(meta)
    setData(meta)
    setChoice((current) => {
      const next = pickPortalSelection(refreshedNodes, current.nodeId, current.clientKey)
      return {
        nodeId: next.node?.node_id ?? null,
        clientKey: next.client ? portalClientKey(next.client) : '',
        protocol: preferredClientProtocol(next.client, current.protocol),
      }
    })
  }

  async function handlePortalRefresh() {
    const requestToken = token
    const isCurrent = requests.begin(requestToken)
    const stillCurrent = () => requestToken === tokenRef.current && isCurrent()
    try {
      const refreshed = await fetchPublicPortalMeta(requestToken)
      if (!stillCurrent()) return
      applyPortalMeta(refreshed)
      setMetaRefreshError(null)
    } catch (err: unknown) {
      if (!stillCurrent()) return
      setMetaRefreshError(err instanceof Error ? err.message : 'Не удалось обновить данные портала')
    }
  }

  async function handleRedeem(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const code = redeemCode.trim()
    if (!token || !code || redeeming) return
    const requestToken = token
    const stillOnToken = () => requestToken === tokenRef.current
    setRedeeming(true)
    setRedeemError(null)
    setRedeemResult(null)
    let result: Awaited<ReturnType<typeof redeemPublicPortalCode>>
    try {
      result = await redeemPublicPortalCode(requestToken, code)
    } catch (err: unknown) {
      if (!stillOnToken()) return
      setRedeemError(err instanceof Error ? err.message : 'Не удалось активировать ключ')
      setRedeeming(false)
      return
    }
    if (!stillOnToken()) return
    setRedeemCode('')
    setMetaRefreshError(null)
    const applied = result.protocols_applied || []
    const byProtocol = result.access_until_by_protocol || {}
    const appliedDates = applied
      .map((protocol) => byProtocol[protocol])
      .filter((value): value is string => Boolean(value))
      .sort()
    const appliedLatest = appliedDates.length > 0 ? appliedDates[appliedDates.length - 1] : null
    const protocolNames = applied.map((protocol) => protocolModuleLabel(protocol)).join(', ')
    if (
      appliedLatest &&
      result.access_until &&
      appliedLatest.slice(0, 10) !== result.access_until.slice(0, 10)
    ) {
      setRedeemResult(
        `Ключ принят (${protocolNames || 'протоколы'}): до ${formatPortalDate(appliedLatest)}. Общий срок портала: до ${formatPortalDate(result.access_until)}`,
      )
    } else if (appliedLatest || result.access_until) {
      setRedeemResult(
        `Ключ принят${protocolNames ? ` (${protocolNames})` : ''}. Доступ до ${formatPortalDate(appliedLatest || result.access_until!)}`,
      )
    } else {
      setRedeemResult('Ключ принят')
    }
    const isMetaCurrent = requests.begin(requestToken)
    try {
      const refreshed = await fetchPublicPortalMeta(requestToken)
      if (!stillOnToken() || !isMetaCurrent()) return
      applyPortalMeta(refreshed)
    } catch (err: unknown) {
      if (!stillOnToken() || !isMetaCurrent()) return
      setMetaRefreshError(err instanceof Error ? err.message : 'Не удалось обновить данные портала')
    } finally {
      if (stillOnToken()) setRedeeming(false)
    }
  }

  const nodes = useMemo(() => (data ? normalizePortalNodes(data) : []), [data])
  const selection = useMemo(
    () => pickPortalSelection(nodes, selectedNodeId, selectedClientKey),
    [nodes, selectedNodeId, selectedClientKey],
  )
  const activeNode = selection.node
  const activeClient = selection.client
  const nodeClients = activeNode?.clients ?? []

  const filesForProtocol = useMemo(() => {
    if (!activeClient) return []
    return activeClient.files.filter((f) => !protocol || f.vpn_type === protocol)
  }, [activeClient, protocol])

  const appLink = resolveAppDownload(data?.app_links, protocol, os)
  const status =
    portalStatusForProtocol(activeClient, protocol) ?? (data?.kind === 'user' ? data.access : undefined)
  const closedAccess: ClosedAccessView | null =
    data && data.kind === 'user' ? (data.closed_access ?? null) : null

  const portalBanner: PortalBanner | null =
    data && data.kind === 'user' && !bannerDismissed ? (data.portal_banner ?? null) : null

  const handleDismissBanner = async () => {
    const requestToken = token
    try {
      await dismissPublicPortalBanner(requestToken)
      if (requestToken !== tokenRef.current) return
      setBannerDismissed(true)
    } catch (err: unknown) {
      if (requestToken !== tokenRef.current) return
      setToast(err instanceof Error ? err.message : 'Не удалось скрыть уведомление')
    }
  }

  useEffect(() => {
    if (redeemResult || redeemError) redeemSectionRef.current?.scrollIntoView?.({ block: 'nearest' })
  }, [redeemResult, redeemError])
  const focusRedeem = () => {
    redeemSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    redeemInputRef.current?.focus()
  }

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center rp rp-message text-slate-100">
        <Spinner label="Загрузка…" />
      </div>
    )
  }

  if (error || !data) {
    return (
      <div className="flex min-h-screen items-center justify-center rp rp-message p-6 text-slate-100">
        <div className="max-w-md rounded-2xl border border-white/10 bg-white/[0.03] p-6 text-center">
          <h1 className="text-lg font-semibold">
            {error?.deadLink ? 'Ссылка недоступна' : 'Не удалось загрузить страницу'}
          </h1>
          {/* Сбой сети браузер описывает по-английски («Failed to fetch»): такой текст не показываем. */}
          {!error?.deadLink && /[а-яё]/i.test(error?.message ?? '') && (
            <p className="mt-2 text-sm text-slate-300">{error?.message}</p>
          )}
          <p className="mt-2 text-sm text-slate-300">
            {error?.deadLink
              ? 'Ссылка устарела или отозвана. Попросите у администратора новую.'
              : 'Ссылка, скорее всего, работает: подождите минуту и повторите.'}
          </p>
          {!error?.deadLink && (
            <Button
              type="button"
              className={cn('mt-4', PRIMARY_BUTTON)}
              onClick={() => setReloadKey((key) => key + 1)}
            >
              Повторить
            </Button>
          )}
        </div>
      </div>
    )
  }

  return (
    <div className="rp">
      <div className="rp-shell">
        <header className="flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border border-cyan-400/30 bg-cyan-400/10 text-cyan-300">
              <Shield size={22} />
            </div>
            <div className="min-w-0">
              <h1 className="truncate text-xl font-semibold tracking-tight sm:text-2xl">
                {data.brand_title}
              </h1>
              <p className="text-xs text-slate-400">Личный кабинет</p>
            </div>
          </div>
          <Button
            type="button"
            variant="outline"
            size="icon"
            className="shrink-0 border-white/15 bg-white/[0.03] text-slate-100 hover:bg-white/10"
            aria-label="Скопировать ссылку портала"
            title="Скопировать ссылку портала"
            onClick={async () => {
              let ok = false
              try {
                ok = await copyText(window.location.href)
              } catch {
                ok = false
              }
              setToast(ok ? 'Ссылка скопирована' : 'Не удалось скопировать')
            }}
          >
            <Link2 size={16} />
          </Button>
        </header>

        {portalBanner && (
          <PortalBannerCard banner={portalBanner} onDismiss={() => void handleDismissBanner()} />
        )}

        {closedAccess && (
          <ClosedAccessBanner
            view={closedAccess}
            onRedeem={focusRedeem}
            redeemAvailable={data.unlock_codes_enabled}
          />
        )}

        <section className="rp-stats">
          <StatCard
            label={data.kind === 'user' ? 'Профиль' : 'Клиент'}
            value={activeClient?.client_name || portalProfileLabel(nodes, selection)}
            icon={<UserRound size={14} />}
            tone="border-sky-400/30 bg-sky-400/10 text-sky-300"
          />
          <StatCard
            label="Статус"
            value={status?.status_label || '—'}
            icon={<CheckCircle2 size={14} />}
            tone={statusToneClass(status?.status)}
          />
          <StatCard
            label="Срок доступа"
            value={portalExpiresLabel(status)}
            icon={<CalendarDays size={14} />}
            tone="border-orange-400/30 bg-orange-400/10 text-orange-300"
          />
          <StatCard
            label="Трафик"
            value={status?.traffic_label?.replace(/GB/g, 'ГБ').replace(/MB/g, 'МБ') || '—'}
            icon={<ArrowLeftRight size={14} />}
            tone="border-teal-400/30 bg-teal-400/10 text-teal-300"
          />
        </section>

        <aside className="rp-side">
          {nodes.length > 1 && (
            <section className="space-y-3 rounded-3xl border border-white/10 bg-white/[0.03] p-4 backdrop-blur-sm sm:p-5">
              <div>
                <h2 id="portal-node-picker-title" className="text-base font-semibold">
                  Сервер
                </h2>
                <p className="text-xs text-slate-400">Выберите сервер, через который хотите подключаться.</p>
              </div>
              <div role="group" aria-labelledby="portal-node-picker-title" className="flex flex-wrap gap-1.5">
                {nodes.map((node) => {
                  const selected = node.node_id === activeNode?.node_id
                  return (
                    <button
                      key={node.node_id}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => {
                        if (selected) return
                        const first = node.clients[0] ?? null
                        setChoice((current) => ({
                          nodeId: node.node_id,
                          clientKey: first ? portalClientKey(first) : '',
                          protocol: preferredClientProtocol(first, current.protocol),
                        }))
                        setOpenStep('install')
                      }}
                      className={cn(
                        'min-h-[44px] rounded-xl border px-3 text-xs font-medium transition-colors',
                        selected
                          ? 'border-cyan-400/50 bg-cyan-400/15 text-cyan-200'
                          : 'border-white/10 text-slate-300 hover:bg-white/5',
                      )}
                    >
                      {node.label}
                    </button>
                  )
                })}
              </div>
            </section>
          )}

          {nodeClients.length > 1 && (
            <section className="space-y-3 rounded-3xl border border-white/10 bg-white/[0.03] p-4 backdrop-blur-sm sm:p-5">
              <div>
                <h2 id="portal-profile-picker-title" className="text-base font-semibold">
                  Ваши профили
                </h2>
                <p className="text-xs text-slate-400">
                  Доступно профилей: {nodeClients.length}. Выберите нужный.
                </p>
              </div>
              <div
                role="group"
                aria-labelledby="portal-profile-picker-title"
                className="flex flex-wrap gap-1.5"
              >
                {nodeClients.map((client) => {
                  const key = portalClientKey(client)
                  const selected = activeClient !== null && key === portalClientKey(activeClient)
                  return (
                    <button
                      key={key}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => {
                        setChoice((current) => ({
                          ...current, clientKey: key, protocol: preferredClientProtocol(client, current.protocol),
                        }))
                        setOpenStep('install')
                      }}
                      className={cn(
                        'min-h-[44px] rounded-xl border px-3 text-xs font-medium transition-colors',
                        selected
                          ? 'border-cyan-400/50 bg-cyan-400/15 text-cyan-200'
                          : 'border-white/10 text-slate-300 hover:bg-white/5',
                      )}
                    >
                      {client.client_name}
                    </button>
                  )
                })}
              </div>
            </section>
          )}

          {data.unlock_codes_enabled && closedAccess?.state !== 'suspended' && (
            <section
              ref={redeemSectionRef}
              data-redeem=""
              className="space-y-3 rounded-3xl border border-white/10 bg-white/[0.03] p-4 backdrop-blur-sm sm:p-5"
            >
              <div>
                <h2 className="text-base font-semibold">Активировать ключ</h2>
                <p className="text-xs text-slate-400">Введите ключ продления, который дал администратор.</p>
              </div>
              <form className="flex flex-col gap-3 sm:flex-row" onSubmit={handleRedeem}>
                <Input
                  ref={redeemInputRef}
                  value={redeemCode}
                  onChange={(event) => {
                    setRedeemCode(event.target.value)
                    if (redeemError) setRedeemError(null)
                  }}
                  placeholder="Введите ключ"
                  aria-label="Ключ продления"
                  aria-invalid={Boolean(redeemError)}
                  autoComplete="off"
                  spellCheck={false}
                  className="border-white/10 bg-black/20 text-slate-100 placeholder:text-slate-500"
                />
                <Button
                  type="submit"
                  disabled={redeeming || redeemCode.trim().length === 0}
                  className={cn('shrink-0', PRIMARY_BUTTON)}
                >
                  {redeeming ? 'Проверка…' : 'Активировать ключ'}
                </Button>
              </form>
              {redeemError && (
                <p role="alert" className="text-sm text-amber-300">
                  {redeemError}
                </p>
              )}
              {redeemResult && (
                <p role="status" className="text-sm text-emerald-300">
                  {redeemResult}
                </p>
              )}
              {metaRefreshError && (
                <div className="flex flex-wrap items-center gap-2 rounded-xl border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                  <span>Не удалось обновить данные портала: {metaRefreshError}</span>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="border-white/15 bg-white/[0.03] text-slate-100 hover:bg-white/10"
                    onClick={() => void handlePortalRefresh()}
                  >
                    Обновить
                  </Button>
                </div>
              )}
            </section>
          )}
        </aside>
        <div className="rp-main">
          {data.servers_unavailable && (
            <p
              role="status"
              className="rounded-2xl border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-200"
            >
              Часть серверов сейчас не отвечает, поэтому показаны не все профили. Обновите страницу через
              несколько минут.
            </p>
          )}

          {!activeClient && !data.servers_unavailable && (
            <section className="space-y-3 rounded-3xl border border-white/10 bg-white/[0.03] p-4 backdrop-blur-sm sm:p-5">
              <p className="text-sm text-slate-300">
                Сейчас нет доступных профилей. Попробуйте позже или обратитесь к администратору.
              </p>
            </section>
          )}

          {activeClient && (
            <section className="space-y-4 rounded-3xl border border-white/10 bg-white/[0.03] p-4 backdrop-blur-sm sm:p-5">
              <div className="rp-protocol">
                <div>
                  <h2 className="text-base font-semibold">Подключение</h2>
                  <p className="text-xs text-slate-400">Выберите протокол и устройство.</p>
                </div>
                {activeClient.protocols.length > 1 && (
                  <div className="rp-protocols" role="group" aria-label="Протокол">
                    {[...activeClient.protocols]
                      .sort((a, b) => {
                        const order = ['openvpn', 'amneziawg2', 'amneziawg', 'wireguard']
                        const ia = order.indexOf(a)
                        const ib = order.indexOf(b)
                        return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib)
                      })
                      .map((p) => (
                        <button
                          key={p}
                          type="button"
                          aria-pressed={protocol === p}
                          onClick={() => {
                            setChoice((current) => ({ ...current, protocol: p }))
                            setOpenStep('install')
                          }}
                          className={cn(
                            'min-h-[44px] rounded-xl border px-3 text-xs font-medium transition-colors',
                            protocol === p
                              ? 'border-cyan-400/50 bg-cyan-400/15 text-cyan-200'
                              : 'border-white/10 text-slate-300 hover:bg-white/5',
                          )}
                        >
                          {protocolModuleLabel(p)}
                        </button>
                      ))}
                  </div>
                )}
              </div>

              <div className="rp-os" role="group" aria-label="Устройство">
                {OS_OPTIONS.map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    aria-pressed={os === opt.id}
                    onClick={() => {
                      setOs(opt.id)
                      setOpenStep('install')
                    }}
                    className={cn(
                      'min-h-[44px] rounded-lg border px-3 text-xs font-medium transition-colors',
                      os === opt.id
                        ? 'border-white/25 bg-white/10 text-white'
                        : 'border-transparent text-slate-400 hover:bg-white/5 hover:text-slate-200',
                    )}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>

              <div className="space-y-2.5 rp-steps">
                <KitPanel
                  open={openStep === 'install'}
                  onToggle={() => nextStep('install')}
                  step={1}
                  title="Установить приложение"
                >
                  <p className="text-sm text-slate-300">
                    Установите приложение для {OS_OPTIONS.find((o) => o.id === os)?.label} и{' '}
                    {protocolModuleLabel(protocol || preferredClientProtocol(activeClient) || 'openvpn')}.
                  </p>
                  {appLink ? (
                    <Button
                      asChild
                      className={cn('h-auto min-h-[44px] max-w-full whitespace-normal', PRIMARY_BUTTON)}
                    >
                      <a href={appLink.url} target="_blank" rel="noreferrer">
                        <ExternalLink size={16} />
                        Скачать {appLink.label}
                      </a>
                    </Button>
                  ) : (
                    <p className="text-sm text-slate-400">
                      Ссылка на приложение для этой ОС появится после выбора протокола.
                    </p>
                  )}
                  <button className="rp-next" onClick={() => nextStep('profile')}>
                    Приложение установлено →
                  </button>
                </KitPanel>

                <KitPanel
                  open={openStep === 'profile'}
                  onToggle={() => nextStep('profile')}
                  step={2}
                  title="Получить файл"
                >
                  <p className="text-sm text-slate-300">
                    {profileHint(
                      protocol || 'openvpn',
                      os,
                      filesForProtocol.some((file) => file.openvpn_import_url),
                    )}
                  </p>
                  <ProfileFileList
                    files={filesForProtocol}
                    protocol={protocol || 'openvpn'}
                    onCopied={(ok) => setToast(ok ? 'Ссылка на файл скопирована' : 'Не удалось скопировать')}
                  />
                  <button className="rp-next" onClick={() => nextStep('connect')}>
                    Как подключиться →
                  </button>
                </KitPanel>

                <KitPanel
                  open={openStep === 'connect'}
                  onToggle={() => nextStep('connect')}
                  step={3}
                  title="Подключиться"
                >
                  <p className="text-sm text-slate-300">{connectHint(protocol || 'openvpn', os)}</p>
                  <p className="text-xs text-slate-300">
                    Если соединение не поднимается — проверьте, что выбран правильный протокол и приложение
                    установлено из официального источника.
                  </p>
                </KitPanel>
              </div>
            </section>
          )}

          {activeClient && activeClient.files.length === 0 && (
            <p className="text-center text-sm text-slate-400">Для этого клиента пока нет файлов профиля.</p>
          )}
        </div>
      </div>
      {toast && (
        <div
          role="status"
          className="rp-toast fixed bottom-5 left-1/2 z-50 -translate-x-1/2 rounded-full border border-white/10 bg-slate-900/95 px-4 py-2 text-xs font-medium text-slate-100 shadow-lg"
        >
          {toast}
        </div>
      )}
    </div>
  )
}
