function pad(value: number): string {
  return String(value).padStart(2, '0')
}

/** Календарная дата в локальной зоне устройства — значение для `<input type="date">`. */
export function localIsoDate(date: Date = new Date()): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

export function localIsoDateOffset(days: number, date: Date = new Date()): string {
  const shifted = new Date(date)
  shifted.setDate(shifted.getDate() + days)
  return localIsoDate(shifted)
}
