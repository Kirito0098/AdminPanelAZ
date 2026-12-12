export interface AllowlistParse {
  entries: string[]
  invalid: string[]
}

export const EMPTY_ALLOWLIST_ERROR =
  'Список разрешённых адресов пуст: ограничение не действует, панель открыта всем. Добавьте хотя бы один IP или подсеть.'

const INVALID_ALLOWLIST_PREFIX = 'Некорректные адреса: '
const INVALID_ALLOWLIST_SUFFIX = '. Укажите IP или подсеть, например 192.168.1.0/24.'

function isValidIpv4(value: string): boolean {
  const parts = value.split('.')
  if (parts.length !== 4) return false
  return parts.every((part) => /^(0|[1-9]\d{0,2})$/.test(part) && Number(part) <= 255)
}

function isValidIpv6(value: string): boolean {
  const address = value.split('%')[0]
  if (!address.includes(':')) return false
  try {
    return new URL(`http://[${address}]/`).hostname.startsWith('[')
  } catch {
    return false
  }
}

function isValidPrefix(value: string, bits: number): boolean {
  if (!/^\d{1,3}$/.test(value)) return false
  const prefix = Number(value)
  return prefix >= 0 && prefix <= bits
}

export function isValidAllowlistEntry(entry: string): boolean {
  const [address, prefix, ...rest] = entry.split('/')
  if (rest.length > 0 || !address) return false
  if (isValidIpv4(address)) return prefix === undefined || isValidPrefix(prefix, 32)
  if (isValidIpv6(address)) return prefix === undefined || isValidPrefix(prefix, 128)
  return false
}

export function parseAllowlistInput(raw: string): AllowlistParse {
  const entries: string[] = []
  const invalid: string[] = []
  for (const chunk of raw.split(',')) {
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
