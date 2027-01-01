import { Link } from 'react-router-dom'
import { RefreshCw, Wifi, WifiOff } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import type { MonitoringService } from '@/types'

interface ServiceMatrixProps {
  services: MonitoringService[]
  allowLogs?: boolean
  allowRestart?: boolean
  onRestart?: (serviceName: string) => void
  restartingName?: string | null
}

const SERVICE_STATUS_LABELS: Record<string, string> = {
  active: 'работает',
  inactive: 'остановлена',
  failed: 'ошибка',
  activating: 'запускается',
  deactivating: 'останавливается',
  reloading: 'перезагружается',
}

function serviceStatusLabel(status: string) {
  return SERVICE_STATUS_LABELS[status] ?? status
}

export default function ServiceMatrix({
  services,
  allowLogs = false,
  allowRestart = false,
  onRestart,
  restartingName = null,
}: ServiceMatrixProps) {
  return (
    <div className="watch-matrix">
      {services.map((s) => (
        <div
          key={s.name}
          className={cn(
            'flex min-w-0 items-center gap-3 overflow-hidden rounded-lg border p-3',
            s.active ? 'border-emerald-500/30 bg-emerald-500/5' : 'border-destructive/20 bg-destructive/5',
          )}
        >
          <div className={cn('rounded-md p-2', s.active ? 'text-emerald-500' : 'text-muted-foreground')}>
            {s.active ? <Wifi size={14} /> : <WifiOff size={14} />}
          </div>
          <div className="min-w-0 flex-1">
            <span
              className="block break-all text-sm font-medium leading-snug sm:truncate sm:break-normal"
              title={s.name}
            >
              {s.name}
            </span>
            <Badge variant={s.active ? 'success' : 'destructive'} className="mt-1">
              {serviceStatusLabel(s.status)}
            </Badge>
            {!s.active && allowLogs && (
              <Link
                to={`/monitoring?tab=logs&log=actions&signal=${encodeURIComponent(s.name)}`}
                state={{ fromMonitoring: true }}
                className="mt-1 block text-xs text-primary hover:underline"
              >
                Открыть журнал
              </Link>
            )}
          </div>
          {allowRestart && onRestart && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="shrink-0 gap-1 max-md:min-h-[44px]"
              disabled={restartingName === s.name}
              onClick={() => onRestart(s.name)}
              aria-label={`Перезапустить службу ${s.name}`}
              title={s.active ? 'Перезапустить службу' : 'Перезапустить неактивную службу'}
            >
              <RefreshCw size={12} className={cn(restartingName === s.name && 'animate-spin')} />
              <span className="watch-restart">Перезапустить</span>
            </Button>
          )}
        </div>
      ))}
    </div>
  )
}
