import type { MonitoringOverview, TrafficClientRow } from '@/types'

export { protocolLabel } from '@/lib/vpnTypes'

export function formatPeriodBytes(
  row: Pick<TrafficClientRow, 'has_period_samples'>,
  bytes: number,
): string {
  return row.has_period_samples === false ? '—' : formatBytes(bytes)
}

export function sumPeriodBytes(rows: TrafficClientRow[], key: 'traffic_period' | 'period_sent' | 'period_received') {
  const measured = rows.filter((row) => row.has_period_samples !== false)
  return measured.length ? measured.reduce((sum, row) => sum + row[key], 0) : NaN
}

function ruDecimal(value: number, digits: number): string {
  return value.toFixed(digits).replace('.', ',')
}

/** Байты в русских единицах: 512 Б / 1,5 КБ / 798,48 ГБ. */
export function formatBytes(n: number): string {
  if (!Number.isFinite(n) || n < 0) return '—'
  const unit = '\u00A0'
  if (n < 1024) return `${String(n).replace('.', ',')}${unit}Б`
  if (n < 1024 ** 2) return `${ruDecimal(n / 1024, 1)}${unit}КБ`
  if (n < 1024 ** 3) return `${ruDecimal(n / 1024 ** 2, 1)}${unit}МБ`
  if (n < 1024 ** 4) return `${ruDecimal(n / 1024 ** 3, 2)}${unit}ГБ`
  return `${ruDecimal(n / 1024 ** 4, 2)}${unit}ТБ`
}

export function totalTraffic(data: MonitoringOverview) {
  const ovpn = data.openvpn_clients.reduce((s, c) => s + c.bytes_received + c.bytes_sent, 0)
  const wg = data.wireguard_peers.reduce((s, p) => s + p.transfer_rx + p.transfer_tx, 0)
  const awg2 = (data.amneziawg2_peers ?? []).reduce((s, p) => s + p.transfer_rx + p.transfer_tx, 0)
  return ovpn + wg + awg2
}
