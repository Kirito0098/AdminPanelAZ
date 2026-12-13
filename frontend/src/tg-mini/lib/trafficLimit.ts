const BYTES_PER_GB = 1024 ** 3

export type TrafficLimitParse =
  | { kind: 'unset' }
  | { kind: 'invalid' }
  | { kind: 'bytes'; bytes: number }

/**
 * «Лимит трафика, ГБ» из поля ввода. Пустое поле — снять лимит; всё остальное
 * должно быть положительным числом (дробные через запятую тоже) — иначе `invalid`,
 * чтобы опечатка «0» или «0,5x» не снимала ограничение молча.
 */
export function parseTrafficLimitGb(raw: string): TrafficLimitParse {
  const trimmed = raw.trim()
  if (!trimmed) return { kind: 'unset' }
  const value = Number(trimmed.replace(',', '.'))
  if (!Number.isFinite(value) || value <= 0) return { kind: 'invalid' }
  return { kind: 'bytes', bytes: Math.round(value * BYTES_PER_GB) }
}
