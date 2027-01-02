import { Activity, Copy, Server } from 'lucide-react'
import { Link } from 'react-router-dom'
import { copyText } from '@/lib/clipboard'
import { cn } from '@/lib/utils'
import { protocolLabel } from '@/lib/vpnTypes'
import type { DashboardSummary } from '@/types'

interface ClientsStatusStripProps {
  summary: DashboardSummary | null
  loading: boolean
  nodeName: string
  awg2Enabled: boolean
  onCopied: () => void
  onCopyFailed: () => void
}

/** Сводка узла одной строкой под заголовком: кто в сети, службы и адрес сервера. */
export default function ClientsStatusStrip({
  summary,
  loading,
  nodeName,
  awg2Enabled,
  onCopied,
  onCopyFailed,
}: ClientsStatusStripProps) {
  const node = (
    <span className="inline-flex max-w-full items-center gap-1.5 [overflow-wrap:anywhere]">
      <Server size={14} aria-hidden />
      {nodeName}
    </span>
  )
  if (!summary) {
    return (
      <div className="flex min-h-6 flex-wrap items-center gap-3">
        {node}
        {loading ? (
          <span role="status" aria-label="Загрузка сводки узла" className="h-3.5 w-48 animate-pulse rounded bg-muted" />
        ) : <span>Нет данных мониторинга</span>}
      </div>
    )
  }

  const online = summary.connected_openvpn + summary.connected_wireguard + summary.connected_amneziawg2
  const breakdown = [
    `${protocolLabel('openvpn')} ${summary.connected_openvpn}`,
    `${protocolLabel('wireguard')} ${summary.connected_wireguard}`,
    ...(awg2Enabled ? [`${protocolLabel('amneziawg2')} ${summary.connected_amneziawg2}`] : []),
  ].join(' · ')
  const serverIp = summary.server_ip
  const servicesOk = summary.active_services === summary.total_services
  const itemClass =
    'inline-flex min-h-6 items-center gap-1.5 rounded-sm transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring max-md:min-h-[44px]'

  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-1">
      <Link to="/monitoring" title={breakdown} className={cn(itemClass, 'font-medium text-success hover:text-success')}>
        <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden />
        Подключения · все узлы · {online}
      </Link>
      <Link to="/monitoring" className={cn(itemClass, !servicesOk && 'font-medium text-amber-700 dark:text-amber-300')}>
        <Activity size={14} aria-hidden />
        Службы {summary.total_services ? `${summary.active_services} из ${summary.total_services}` : '· нет данных'}
      </Link>
      {node}
      {serverIp ? (
        <button
          type="button"
          className={cn(itemClass, "max-w-full [overflow-wrap:anywhere]")}
          title="Скопировать адрес сервера"
          onClick={() => {
            void copyText(serverIp).then(
              (ok) => (ok ? onCopied() : onCopyFailed()),
              onCopyFailed,
            )
          }}
        >
          {serverIp}
          <Copy size={13} aria-hidden />
        </button>
      ) : null}
    </div>
  )
}
