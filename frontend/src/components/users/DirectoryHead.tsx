import {
  Activity,
  BookOpen,
  CalendarClock,
  CheckCircle2,
  Clock3,
  Download,
  Layers,
  MoreHorizontal,
  PauseCircle,
  Plus,
  Ticket,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import type { useUsersList } from '@/hooks/useUsersList'

interface Props {
  metrics: ReturnType<typeof useUsersList>['listMetrics'] | null
  tab: 'users' | 'portal'
  count: number
  enabled: boolean
  found: number
  docs: string
  onRequests: () => void
  onPresets: () => void
  onPause: () => void
  onExport: () => void
  onCreate: () => void
}

export default function DirectoryHead({
  metrics,
  tab,
  count,
  enabled,
  found,
  docs,
  onRequests,
  onPresets,
  onPause,
  onExport,
  onCreate,
}: Props) {
  const guide = (
    <a href={docs} target="_blank" rel="noopener noreferrer">
      <BookOpen size={16} />
      Инструкция
    </a>
  )
  return (
    <header className="ru-top">
      <div className="ru-heading">
        <h1>Абоненты</h1>
        {metrics && <span>{metrics.total}</span>}
      </div>
      <div className="ru-tools">
        {tab === 'portal' ? (
          <Button asChild variant="outline" className="ru-docs">
            {guide}
          </Button>
        ) : (
          <>
            {enabled && (
              <Button variant="outline" onClick={onRequests}>
                <Ticket size={16} />
                Заявки{count > 0 && <b>{count}</b>}
              </Button>
            )}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="outline" aria-label="Меню абонентов">
                  <MoreHorizontal size={18} />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                {enabled && (
                  <DropdownMenuItem onSelect={onPresets}>
                    <Layers />
                    Шаблоны
                  </DropdownMenuItem>
                )}
                {enabled && (
                  <DropdownMenuItem onSelect={onPause}>
                    <CalendarClock />
                    Пауза заявок
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem onSelect={onExport} disabled={!found}>
                  <Download />
                  Экспорт CSV ({found})
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem asChild>{guide}</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <Button onClick={onCreate} disabled={!enabled} aria-label="Создать абонента">
              <Plus size={17} />
              Создать<span> абонента</span>
            </Button>
          </>
        )}
      </div>
      {tab === 'users' && metrics && (
        <div className="ru-stats">
          <span data-tone="green">
            <Activity size={15} />
            <b>{metrics.active24h}</b>заходили за сутки
          </span>
          <span>
            <CheckCircle2 size={15} />
            <b>{metrics.withPlan}</b>с планом
          </span>
          <span data-tone="amber">
            <Clock3 size={15} />
            <b>{metrics.expiringOrExpired}</b>истекли или до 7 дней
          </span>
          <span>
            <PauseCircle size={15} />
            <b>{metrics.suspended}</b>на паузе
          </span>
        </div>
      )}
    </header>
  )
}
