import { ChevronDown, Download, Loader2, Send, Server, Users } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import type { BackgroundTask, BulkNodesAction } from '@/types'

type UsersBulkBarProps = {
  /** Сколько пользователей выбрано в списке. */
  selectedCount: number
  /** Сколько пользователей в текущем фильтре — область действий без выбора. */
  filteredCount: number
  /** Идёт ли сейчас массовая операция (одна за раз). */
  busy: boolean
  /** Текущая задача массовой операции — прогресс и отчёт. */
  task: BackgroundTask | null
  onAction: (action: BulkNodesAction) => void
  onDownloadReport: (taskId: string) => void
  onBulkAction?: () => void
  onNotify?: () => void
  /** id последней рассылки — показать «Отчёт рассылки». */
  notifyTaskId?: string | null
  onDownloadNotifyReport?: (taskId: string) => void
}

const MENU_ITEMS: { id: BulkNodesAction; label: string }[] = [
  { id: 'add', label: 'Добавить сервер…' },
  { id: 'remove', label: 'Убрать сервер…' },
  { id: 'replace', label: 'Перенести на другой…' },
]

/** Панель массовых операций с серверами над списком пользователей. */
export default function UsersBulkBar({
  selectedCount,
  filteredCount,
  busy,
  task,
  onAction,
  onDownloadReport,
  onBulkAction,
  onNotify,
  notifyTaskId,
  onDownloadNotifyReport,
}: UsersBulkBarProps) {
  const running = task?.status === 'queued' || task?.status === 'running'
  const finished = task?.status === 'completed' || task?.status === 'failed'
  const hasTargets = selectedCount > 0 || filteredCount > 0
  const disabled = busy || !hasTargets
  const scopeLabel =
    selectedCount > 0 ? `Выбрано: ${selectedCount}` : `Всем в фильтре: ${filteredCount}`

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/30 p-2">
      <span
        className="text-xs text-muted-foreground"
        title={
          selectedCount > 0
            ? 'Действия применятся к выбранным абонентам'
            : 'Никто не выбран — действия применятся ко всем абонентам в текущем фильтре'
        }
      >
        {scopeLabel}
      </span>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button type="button" size="sm" variant="outline" className="h-7 text-xs max-md:min-h-[44px]" disabled={disabled}>
            <Server size={12} />
            Серверы
            <ChevronDown size={12} />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-56">
          {MENU_ITEMS.map((item) => (
            <DropdownMenuItem key={item.id} disabled={disabled} onClick={() => onAction(item.id)}>
              <Server size={14} />
              {item.label}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>

      <Button
        type="button"
        size="sm"
        variant="outline"
        className="h-7 text-xs max-md:min-h-[44px]"
        disabled={disabled}
        onClick={onBulkAction}
      >
        <Users size={12} />
        Действия…
      </Button>

      <Button
        type="button"
        size="sm"
        variant="outline"
        className="h-7 text-xs max-md:min-h-[44px]"
        disabled={disabled}
        onClick={onNotify}
      >
        <Send size={12} />
        Уведомить…
      </Button>

      {notifyTaskId && onDownloadNotifyReport ? (
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="h-7 text-xs max-md:min-h-[44px]"
          onClick={() => onDownloadNotifyReport(notifyTaskId)}
        >
          <Download size={12} />
          Отчёт рассылки
        </Button>
      ) : null}

      {running && task && (
        <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Loader2 size={12} className="animate-spin" />
          {task.progress_stage || task.message || 'Массовая операция выполняется…'}
        </span>
      )}

      {finished && task && (
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="h-7 text-xs max-md:min-h-[44px]"
          onClick={() => onDownloadReport(task.task_id)}
        >
          <Download size={12} />
          Скачать отчёт
        </Button>
      )}
    </div>
  )
}
