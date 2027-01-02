const units: Record<string, string> = {
  cpu_sustained: '%', disk_free: '%', connections_drop: '%',
  ha_error: 'групп', proxy_offline: 'прокси', cert_days: 'дн.', backup_age: 'ч',
}

export const metricUnit = (id: string) => units[id] ?? (id.endsWith('_seconds') ? 'с' : '')
export const metricMax = (id: string) => metricUnit(id) === '%' ? 100 : 1_000_000_000
export const integerMetric = (id: string) => ['ha_error', 'proxy_offline', 'cert_days'].includes(id)
export const measuredMetric = (id: string) => Object.prototype.hasOwnProperty.call(units, id)
