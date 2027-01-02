import { nodeNameWithHost } from '@/lib/nodeLabels'
import { resolveWarperDomainsSeedText } from '@/lib/warperDomainsSeed'
import type { Node, WarperDomainsResponse, WarperHealthResponse } from '@/types'

export const INSTALL_CMD = 'curl -fsSL https://raw.githubusercontent.com/Liafanx/AZ-WARP/main/install.sh | bash'

export function formatNodeLabel(health: WarperHealthResponse | null, activeNode: Node | null): string {
  return nodeNameWithHost(health, activeNode)
}

export function hasPartialInstallation(health: WarperHealthResponse | null): boolean {
  if (!health || health.installed) return false
  if (health.warper_api || health.warper_bin || health.warper_script) return true
  const missing = health.missing_components ?? []
  return missing.length > 0 && !(missing.includes('warper_api') && missing.includes('warper_bin'))
}

export function formatMissingComponents(health: WarperHealthResponse | null): string | null {
  const missing = health?.missing_components ?? []
  if (missing.length === 0) return null
  const labels: Record<string, string> = {
    warper_api: 'Python API',
    warper_bin: 'CLI warper',
    warper_symlink: 'симлинк /usr/local/bin/warper',
    warper_bin_broken_symlink: 'битый симлинк warper',
  }
  return missing.map((key) => labels[key] ?? key).join(', ')
}

export function isWarperDisabled(health: WarperHealthResponse | null): boolean {
  return !health?.installed || Boolean(health?.conflict_antizapret_warp)
}

/** `warper toggle` switches off whenever the kresd patch is present, even with sing-box stopped. */
export function warperToggleLabel(health: WarperHealthResponse | null): string {
  if (health?.active) return 'Выключить'
  if (health?.dns_patch_orphaned) return 'Выключить полностью'
  return 'Включить'
}

export function warperSwitchOffDialog(nodeLabel: string) {
  return {
    title: 'Выключить AZ-WARP полностью?',
    description: `Узел: ${nodeLabel}. DNS-патч AZ-WARP будет убран из kresd.conf, автопатч при загрузке выключен, оба резолвера AntiZapret (kresd@1 и kresd@2) перезапустятся — несколько секунд клиенты не смогут разрешать имена.`,
    confirmLabel: 'Выключить полностью',
    destructive: true,
  }
}

/** Shows the new switch position while saving and puts the previous one back if the save failed. */
export async function saveSwitch<T>(
  previous: T,
  next: T,
  show: (value: T) => void,
  save: () => Promise<boolean>,
): Promise<boolean> {
  show(next)
  let saved = false
  try {
    saved = await save()
    return saved
  } finally {
    if (!saved) show(previous)
  }
}

export { formatBytes } from '@/lib/trafficFormat'

export function countActiveTextLines(text: string): number {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith('#')).length
}

export function countWarperUserDomains(payload: WarperDomainsResponse | null | undefined): number {
  return countActiveTextLines(resolveWarperDomainsSeedText(payload))
}

export function buildIpRangesTextFromItems(ranges: Array<string | Record<string, unknown>>): string {
  const lines: string[] = []
  for (const item of ranges) {
    const label = typeof item === 'string' ? item : cidrLabel(item)
    if (label) lines.push(label)
  }
  return lines.length ? `${lines.join('\n')}\n` : ''
}

function cidrLabel(item: string | Record<string, unknown>): string {
  if (typeof item === 'string') return item
  const cidr = item.cidr ?? item.range ?? item.network
  return typeof cidr === 'string' ? cidr : ''
}

export function readWarperTrafficNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim()) {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : null
  }
  return null
}

/**
 * Один разбор `GET /warper/traffic` для карточки обзора и вкладки «Трафик».
 * Узел отдаёт `period_*` (или `today_*` на коротком окне), старые aliases `rx`/`tx`
 * остаются совместимостью для нестандартных сборок AZ-WARP.
 */
export function readWarperTraffic(data: Record<string, unknown> | null | undefined): {
  rx: number | null
  tx: number | null
} {
  if (!data) return { rx: null, tx: null }
  return {
    rx:
      readWarperTrafficNumber(data.period_rx) ??
      readWarperTrafficNumber(data.today_rx) ??
      readWarperTrafficNumber(data.rx),
    tx:
      readWarperTrafficNumber(data.period_tx) ??
      readWarperTrafficNumber(data.today_tx) ??
      readWarperTrafficNumber(data.tx),
  }
}

export function formatOutboundMode(mode: string | null | undefined): string {
  switch (mode) {
    case 'warp':
      return 'WARP'
    case 'slave':
      return 'Slave'
    case 'wg':
      return 'WireGuard'
    case 'vless':
      return 'VLESS'
    case 'hy2':
      return 'Hysteria2'
    case 'openvpn':
      return 'OpenVPN'
    default:
      return mode ?? '—'
  }
}

export type WarperTab = 'domains' | 'catalog' | 'ip-ranges' | 'exits' | 'monitoring' | 'settings'

export type WarperOutboundMode = 'warp' | 'slave' | 'wg' | 'vless' | 'hy2' | 'openvpn'

export const DEFAULT_FAKE_SUBNET = '10.224.0.0/16'

const PROXY_LINK_RE = /(?:ss|vless|hy2|hysteria2):\/\/[^\s"']+/i
const PROXY_SCHEMES = new Set(['ss', 'vless', 'hy2', 'hysteria2'])

function normalizeProxyLinkScheme(link: string): string {
  const match = /^([a-z][a-z0-9+.-]*):\/\//i.exec(link)
  if (!match || !PROXY_SCHEMES.has(match[1].toLowerCase())) return link
  return `${match[1].toLowerCase()}${link.slice(match[1].length)}`
}

/** Pulls the donor link out of pasted `warperslave link` output or a `warper mode … '<link>'` line. */
export function extractProxyLink(text: string): string {
  const value = text.trim()
  return normalizeProxyLinkScheme(PROXY_LINK_RE.exec(value)?.[0] ?? value)
}

export const WARP_KEY_SOURCES = [
  { value: 'auto', label: 'Автовыбор', description: 'WARP сам выберет доступный ключ' },
  {
    value: 'system',
    label: 'AntiZapret',
    description: 'Ключи встроенного WARP AntiZapret (warp-antizapret / warp-vpn)',
  },
  { value: 'wgcf', label: 'wgcf (локальный)', description: 'wgcf-profile.conf в каталоге AZ-WARP' },
  { value: 'root', label: 'wgcf в /root', description: '/root/wgcf-profile.conf' },
  { value: 'generate', label: 'Новый ключ', description: 'Сгенерировать новый WARP-ключ' },
] as const

export type WarperWarpKeySource = (typeof WARP_KEY_SOURCES)[number]['value']

export const OUTBOUND_MODE_OPTIONS: Array<{
  id: WarperOutboundMode
  label: string
  description: string
}> = [
  {
    id: 'warp',
    label: 'WARP',
    description: 'Cloudflare WARP — основной режим AZ-WARP',
  },
  {
    id: 'slave',
    label: 'Slave',
    description: 'Свой донор warperslave (ссылка из warperslave link или host/port/key)',
  },
  {
    id: 'wg',
    label: 'WireGuard',
    description: 'Собственный WG-конфиг на узле',
  },
  {
    id: 'vless',
    label: 'VLESS',
    description: 'VLESS / Reality по ссылке vless://',
  },
  {
    id: 'hy2',
    label: 'Hysteria2',
    description: 'Hysteria2 по ссылке hy2://',
  },
  {
    id: 'openvpn',
    label: 'OpenVPN',
    description: 'Сторонний сервер по файлу .ovpn на узле',
  },
]

export function normalizeOutboundMode(value: unknown): WarperOutboundMode | null {
  const mode = typeof value === 'string' ? value.trim().toLowerCase() : ''
  return OUTBOUND_MODE_OPTIONS.some((option) => option.id === mode) ? (mode as WarperOutboundMode) : null
}

export function formatAzWarpMode(mode: string | null | undefined): string {
  switch (mode) {
    case 'all':
      return 'весь трафик'
    case 'selective':
      return 'выборочно (домены)'
    case 'off':
      return 'выключен'
    default:
      return '—'
  }
}

export function parseWarpSubnet(value: string) {
  const match = /^(\d{1,3}(?:\.\d{1,3}){3})\/(\d{1,2})$/.exec(value.trim())
  if (!match || Number(match[2]) > 32) return null
  const octets = match[1].split('.').map(Number)
  if (octets.some((n) => n > 255)) return null
  return { address: octets.reduce((n, x) => n * 256 + x, 0), bits: Number(match[2]) }
}

export function warpSubnetOverlap(value: string, current: string, subnets: Record<string, string>) {
  const candidate = parseWarpSubnet(value)
  if (!candidate) return
  return Object.values(subnets).find((range) => {
    if (typeof range !== 'string' || range === current) return false
    const other = parseWarpSubnet(range)
    if (!other) return false
    const size = 2 ** (32 - Math.min(candidate.bits, other.bits))
    return Math.floor(candidate.address / size) === Math.floor(other.address / size)
  })
}
