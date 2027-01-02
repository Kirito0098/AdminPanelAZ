import type { LucideIcon } from 'lucide-react'
import { useEffect, type ReactNode } from 'react'
import DocsLink from '@/components/shared/DocsLink'
import { cn } from '@/lib/utils'

interface PageSectionHeaderProps {
  icon: LucideIcon
  title: ReactNode
  description?: ReactNode
  /** Badges or extra content rendered beside the title. */
  titleAddon?: ReactNode
  /** Toolbar controls; wraps below the title on narrow screens. */
  actions?: ReactNode
  /** GitHub docs URL — shows «Инструкция» next to actions. */
  docsHref?: string
  docsLabel?: string
  /** Шапка страницы: крупный заголовок без иконки. `false` — заголовок внутри своей карточки. */
  card?: boolean
  iconClassName?: string
}

/**
 * Standard page header: title block and a flex-wrapping action toolbar.
 * Uses column layout on mobile and row layout from the `sm` breakpoint.
 */
export default function PageSectionHeader({
  icon: Icon,
  title,
  description,
  titleAddon,
  actions,
  docsHref,
  docsLabel,
  card = true,
  iconClassName,
}: PageSectionHeaderProps) {
  useEffect(() => {
    if (typeof title !== 'string') return
    const previous = document.title
    document.title = `${title} · AntiZapret`
    return () => {
      document.title = previous
    }
  }, [title])

  const docsControl = docsHref ? (
    <DocsLink href={docsHref} label={docsLabel} variant="button" />
  ) : null

  const content = (
    <div
      className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-start sm:justify-between"
    >
      <div className="flex items-start gap-3">
        {!card && <div
          className={cn(
            'flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary',
            iconClassName,
          )}
        >
          <Icon size={22} />
        </div>}
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className={cn('font-semibold tracking-tight', card ? 'text-[1.75rem] leading-tight' : 'text-2xl')}>{title}</h1>
            {titleAddon}
          </div>
          {description ? <div className="mt-1.5 max-w-3xl text-sm text-muted-foreground">{description}</div> : null}
        </div>
      </div>
      {actions || docsControl ? (
        <div className="flex w-full flex-wrap items-center gap-2 max-sm:[&>button]:w-auto max-sm:[&>button]:flex-1 sm:w-auto">
          {actions}
          {docsControl}
        </div>
      ) : null}
    </div>
  )

  return card ? <div className="pb-1 pt-1">{content}</div> : content
}
