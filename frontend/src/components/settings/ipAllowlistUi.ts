export interface AllowlistParse {
  entries: string[]
  invalid: string[]
}

export const EMPTY_ALLOWLIST_ERROR =
  'Список разрешённых адресов пуст: ограничение не действует, панель открыта всем. Добавьте хотя бы один IP или подсеть.'

const INVALID_ALLOWLIST_PREFIX = 'Некорректные адреса: '
const INVALID_ALLOWLIST_SUFFIX = '. Укажите IP или подсеть, например 192.168.1.0/24.'

const IPV4_OCTET = /^(0|[1-9]\d{0,2})$/
const IPV6_GROUP = /^[0-9a-fA-F]{1,4}$/

function isValidIpv4(value: string): boolean {
  const parts = value.split('.')
  if (parts.length !== 4) return false
  return parts.every((part) => IPV4_OCTET.test(part) && Number(part) <= 255)
}

/** Маска вида 255.255.255.0: сервер принимает её как /24 (security.parse_allowed_network). */
function isValidIpv4Netmask(value: string): boolean {
  if (!isValidIpv4(value)) return false
  const bits = value.split('.').reduce((acc, part) => ((acc << 8) | Number(part)) >>> 0, 0)
  if (bits === 0) return true
  const hostBits = ~bits >>> 0
  return (hostBits & (hostBits + 1)) === 0
}

function isValidIpv6(value: string): boolean {
  if (!value.includes(':')) return false
  // Зона (%eth0) сервер принимает, но в списке разрешённых адресов она бесполезна:
  // адрес с зоной никогда не совпадёт с IP клиента, поэтому отклоняем её на клиенте.
  if (value.includes('%')) return false
  const doubleColon = value.indexOf('::')
  if (doubleColon !== value.lastIndexOf('::')) return false
  const head = doubleColon === -1 ? value : value.slice(0, doubleColon)
  const tail = doubleColon === -1 ? '' : value.slice(doubleColon + 2)
  const countGroups = (part: string, allowIpv4Tail: boolean): number | null => {
    if (part === '') return 0
    const segments = part.split(':')
    let total = 0
    for (let i = 0; i < segments.length; i++) {
      const segment = segments[i]
      if (segment === '') return null
      if (i === segments.length - 1 && allowIpv4Tail && segment.includes('.')) {
        if (!isValidIpv4(segment)) return null
        total += 2
      } else if (!IPV6_GROUP.test(segment)) {
        return null
      } else {
        total += 1
      }
    }
    return total
  }
  const headGroups = countGroups(head, doubleColon === -1)
  if (headGroups === null) return false
  if (doubleColon === -1) return headGroups === 8
  const tailGroups = countGroups(tail, true)
  if (tailGroups === null) return false
  return headGroups + tailGroups <= 7
}

function isValidPrefix(value: string, bits: number): boolean {
  if (!/^\d+$/.test(value)) return false
  const prefix = Number(value)
  return prefix >= 0 && prefix <= bits
}

export function isValidAllowlistEntry(entry: string): boolean {
  const [address, prefix, ...rest] = entry.trim().split('/')
  if (rest.length > 0 || !address) return false
  if (isValidIpv4(address)) {
    if (prefix === undefined) return true
    return isValidPrefix(prefix, 32) || isValidIpv4Netmask(prefix)
  }
  if (isValidIpv6(address)) {
    return prefix === undefined || isValidPrefix(prefix, 128)
  }
  return false
}

export function parseAllowlistInput(raw: string): AllowlistParse {
  const entries: string[] = []
  const invalid: string[] = []
  for (const chunk of raw.split(/[\s,]+/)) {
    const entry = chunk.trim()
    if (!entry) continue
    if (isValidAllowlistEntry(entry)) entries.push(entry)
    else invalid.push(entry)
  }
  return { entries, invalid }
}

export function allowlistSaveError(parsed: AllowlistParse, enabled: boolean): string | null {
  if (parsed.invalid.length > 0) {
    return `${INVALID_ALLOWLIST_PREFIX}${parsed.invalid.join(', ')}${INVALID_ALLOWLIST_SUFFIX}`
  }
  if (enabled && parsed.entries.length === 0) return EMPTY_ALLOWLIST_ERROR
  return null
}
