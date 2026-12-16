const BYTES_PER_GB = 1024n ** 3n
const MAX_BYTES = BigInt(Number.MAX_SAFE_INTEGER)

const GROUP_SEPARATOR = '[\\u0020\\u00A0\\u202F]'
const DECIMAL_RE = new RegExp(`^(\\d{1,3}(?:${GROUP_SEPARATOR}\\d{3})+|\\d+)(?:[.,](\\d{1,18}))?$`)

export type TrafficLimitParse =
  | { kind: 'unset' }
  | { kind: 'invalid' }
  | { kind: 'bytes'; bytes: number }

function toBytes(intPart: string, fracPart: string): bigint {
  const whole = BigInt(intPart) * BYTES_PER_GB
  if (!fracPart) return whole
  const scale = 10n ** BigInt(fracPart.length)
  const rounded = (BigInt(fracPart) * BYTES_PER_GB + scale / 2n) / scale
  return whole + rounded
}

/**
 * «Лимит трафика, ГБ» из поля ввода. Пустое поле — снять лимит. Принимается только
 * десятичное число: целая часть с необязательными разделителями тысяч (пробел, nbsp,
 * тонкий пробел) и необязательная дробная часть через «.» или «,» (как в панели).
 * Экспонента, hex, знак и мусор — `invalid`, чтобы опечатка не сняла ограничение молча.
 */
export function parseTrafficLimitGb(raw: string): TrafficLimitParse {
  const trimmed = raw.trim()
  if (!trimmed) return { kind: 'unset' }
  const match = DECIMAL_RE.exec(trimmed)
  if (!match) return { kind: 'invalid' }
  const intPart = match[1].replace(new RegExp(GROUP_SEPARATOR, 'g'), '')
  const bytes = toBytes(intPart, match[2] ?? '')
  if (bytes <= 0n || bytes > MAX_BYTES) return { kind: 'invalid' }
  return { kind: 'bytes', bytes: Number(bytes) }
}
