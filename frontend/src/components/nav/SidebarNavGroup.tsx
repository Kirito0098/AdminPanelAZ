import { useId, type ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'
import { cn } from '@/lib/utils'

type SidebarNavGroupProps = {
  /** Стабильный id группы: из него строится id панели для aria-controls. */
  id: string
  label: string
  open: boolean
  onToggle: () => void
  children: ReactNode
}

/**
 * Родитель-аккордеон в сайдбаре: раскрытие только по клику (не по hover),
 * дети рендерятся лишь при `open`. Клик по родителю мобильный drawer не закрывает.
 */
export function SidebarNavGroup({ id, label, open, onToggle, children }: SidebarNavGroupProps) {
  const panelId = `sidebar-group-panel-${id}-${useId()}`

  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={onToggle}
        className={cn(
          'orientation-compact-sidebar-group-label flex w-full items-center gap-1 rounded-md px-3 pb-1.5 pt-4 text-left max-lg:min-h-[44px]',
          'text-[11px] font-medium text-muted-foreground transition-colors',
          'first:pt-1 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
        )}
      >
        <span className="min-w-0 flex-1 truncate">{label}</span>
        <ChevronRight
          size={13}
          className={cn('shrink-0 transition-transform duration-200 motion-reduce:transition-none', open && 'rotate-90')}
          aria-hidden
        />
      </button>
      {open ? (
        <ul id={panelId} className="space-y-0.5">
          {children}
        </ul>
      ) : null}
    </div>
  )
}
