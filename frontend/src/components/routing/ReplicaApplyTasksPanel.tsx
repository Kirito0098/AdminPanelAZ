import { AlertTriangle } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'
import type { ReplicaApplyTaskState } from '@/types'
import { statusBadgeVariant, statusLabel } from './utils'

interface ReplicaApplyTasksPanelProps {
  tasks: ReplicaApplyTaskState[]
}

export default function ReplicaApplyTasksPanel({ tasks }: ReplicaApplyTasksPanelProps) {
  if (tasks.length === 0) return null
  const hasFailures = tasks.some((task) => task.status === 'failed')

  return (
    <div
      className={cn(
        'rounded-lg border p-4 space-y-2',
        hasFailures ? 'border-amber-500/40 bg-amber-500/10' : 'bg-card',
      )}
    >
      <div className="flex items-center gap-2 text-sm font-medium">
        <AlertTriangle size={15} />
        Применение маршрутизации на HA-реплики
      </div>
      <div className="space-y-1">
        {tasks.map((task) => {
          const detail = task.error || (task.status !== 'completed' ? task.message : null)
          return (
            <div key={task.task_id} className="flex flex-wrap items-center gap-2 text-xs">
              <span className="font-medium">{task.node_name || task.task_id}</span>
              <Badge variant={statusBadgeVariant(task.status)}>{statusLabel(task.status)}</Badge>
              {detail && <span className="text-muted-foreground break-words">{detail}</span>}
            </div>
          )
        })}
      </div>
    </div>
  )
}
