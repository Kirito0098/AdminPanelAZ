import { ArrowRightLeft, BookOpen, Layers, MoreHorizontal, Pause, Play, RefreshCw } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import { DOCS } from '@/lib/docsUrls'
import { REFRESH_INTERVAL } from './useRoutingPage'
import type { NodeStatus } from '@/types'

interface RoutingPageHeaderProps {
  nodeName?: string | null
  nodeStatus?: NodeStatus
  autoRefresh: boolean
  /** When the next auto-refresh fires; the hook keeps the deadline, not the ticking counter. */
  nextRefreshAt: number | null
  refreshing: boolean
  pipelineBusy: boolean
  /** HA replica: routing data is shown read-only, mutations are refused by the hook. */
  readonly: boolean
  onToggleAutoRefresh: () => void
  onRefresh: () => void
  onSyncProviders: () => void
  onApplyDoall: () => void
}

function remainingSeconds(nextRefreshAt: number | null): number {
  if (nextRefreshAt === null) return REFRESH_INTERVAL
  const left = Math.ceil((nextRefreshAt - Date.now()) / 1000)
  return Math.min(REFRESH_INTERVAL, Math.max(0, left))
}

/** Second-by-second display only: re-renders the header alone, not the routing page tree. */
function useCountdown(nextRefreshAt: number | null, enabled: boolean): number {
  const [seconds, setSeconds] = useState(() => remainingSeconds(nextRefreshAt))

  useEffect(() => {
    setSeconds(remainingSeconds(nextRefreshAt))
    if (!enabled) return
    const id = window.setInterval(() => setSeconds(remainingSeconds(nextRefreshAt)), 1000)
    return () => window.clearInterval(id)
  }, [nextRefreshAt, enabled])

  return seconds
}

export default function RoutingPageHeader({
  nodeName,
  nodeStatus,
  autoRefresh,
  nextRefreshAt,
  refreshing,
  pipelineBusy,
  readonly,
  onToggleAutoRefresh,
  onRefresh,
  onSyncProviders,
  onApplyDoall,
}: RoutingPageHeaderProps) {
  const countdown = useCountdown(nextRefreshAt, autoRefresh)

  const { isEnabled } = useFeatureModules()
  const busy = refreshing || pipelineBusy
  return (
    <header className="rt-head">
      <div>
        <h1>Маршрутизация</h1>
        <span className="rt-node" data-on={nodeStatus === 'online'}>
          {nodeName || 'Узел не выбран'}
          {nodeStatus && nodeStatus !== 'online' && (nodeStatus === 'offline' ? ' · Не в сети' : ' · Статус неизвестен')}
        </span>
      </div>
      <div>
        <Button
          variant="outline"
          disabled={busy}
          onClick={onRefresh}
          aria-label="Обновить данные"
          title="Обновить данные"
        >
          <RefreshCw size={16} className={refreshing ? 'animate-spin' : undefined} />
          {autoRefresh && <span className="tabular-nums">{countdown} с</span>}
        </Button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" aria-label="Меню маршрутизации"><MoreHorizontal size={17} /></Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="max-w-[calc(100vw-24px)]">
            {isEnabled('qr_downloads') && isEnabled('openvpn') && (
              <DropdownMenuItem asChild>
                <Link to="/settings/config_delivery?part=routes"><Layers />Файлы для роутеров</Link>
              </DropdownMenuItem>
            )}
            <DropdownMenuItem onSelect={onToggleAutoRefresh}>
              {autoRefresh ? <Pause /> : <Play />}
              {autoRefresh ? 'Приостановить автообновление' : 'Включить автообновление'}
            </DropdownMenuItem>
            <DropdownMenuItem disabled={busy || readonly} onSelect={onSyncProviders}>
              <ArrowRightLeft />Синхронизировать списки
            </DropdownMenuItem>
            <DropdownMenuItem asChild>
              <a href={DOCS.routing} target="_blank" rel="noopener noreferrer"><BookOpen />Инструкция</a>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        <Button disabled={busy || readonly} onClick={onApplyDoall} title="Применить маршрутизацию">
          Применить
        </Button>
      </div>
    </header>
  )
}
