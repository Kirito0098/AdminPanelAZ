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
  /** Wrap the header in the standard gradient hero card (off inside a custom card). */
  card?: boolean
  iconClassName?: string
}

/**
 * Standard page hero: icon, title block, and a flex-wrapping action toolbar.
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
        <div
          className={cn(
            'flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary',
            iconClassName,
          )}
        >
          <Icon size={22} />
        </div>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-bold tracking-tight">{title}</h1>
            {titleAddon}
          </div>
          {description ? <div className="text-sm text-muted-foreground">{description}</div> : null}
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

  if (!card) return content

  return (
    <div className="relative overflow-hidden rounded-2xl border border-border/80 bg-gradient-to-br from-primary/5 via-card to-card p-5 shadow-sm">
      <div className="pointer-events-none absolute -right-10 -top-10 h-40 w-40 rounded-full bg-primary/10 blur-3xl" />
      <div className="relative">{content}</div>
    </div>
  )
}
