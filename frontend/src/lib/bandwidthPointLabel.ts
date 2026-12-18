import { formatTime } from '@/lib/datetime'

export function bandwidthPointLabel(range: '1d' | '7d' | '30d', label: string, timestamp: string): string {
  if (range === '1d' && timestamp) return formatTime(timestamp, { hour: '2-digit', minute: '2-digit' })
  return label
}
