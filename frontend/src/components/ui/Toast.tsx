import { CheckCircle2, AlertCircle, AlertTriangle, Info, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { ToastItem } from '@/context/NotificationContext'
import { Button } from './button'

const icons = {
  success: CheckCircle2,
  error: AlertCircle,
  warning: AlertTriangle,
  info: Info,
}

const styles = {
  success: 'border-emerald-500/60',
  error: 'border-destructive/70',
  warning: 'border-amber-500/60',
  info: 'border-primary/60',
}

const iconStyles = {
  success: 'text-emerald-600 dark:text-emerald-400',
  error: 'text-destructive',
  warning: 'text-amber-600 dark:text-amber-400',
  info: 'text-primary',
}

interface ToastProps {
  toast: ToastItem
  onDismiss: (id: string) => void
}

export default function Toast({ toast, onDismiss }: ToastProps) {
  const Icon = icons[toast.type]

  return (
    <div
      className={cn(
        'pointer-events-auto flex w-full max-w-sm items-start gap-3 rounded-lg border bg-popover p-4 text-popover-foreground shadow-lg',
        'animate-in slide-in-from-right-full fade-in duration-300',
        styles[toast.type],
      )}
      role="alert"
      data-relay-toast={toast.type}
    >
      <Icon className={cn('mt-0.5 h-5 w-5 shrink-0', iconStyles[toast.type])} />
      <p className="min-w-0 flex-1 break-words text-sm font-medium leading-snug">{toast.message}</p>
      <Button
        variant="ghost"
        size="icon"
        className="-m-2 h-9 w-9 shrink-0 opacity-70 max-md:h-11 max-md:w-11 hover:opacity-100"
        onClick={() => onDismiss(toast.id)}
        aria-label="Закрыть"
      >
        <X className="h-4 w-4" />
      </Button>
    </div>
  )
}
