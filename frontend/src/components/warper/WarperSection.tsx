import type { LucideIcon } from 'lucide-react'

interface WarperSectionProps {
  title: string
  icon: LucideIcon
  description?: string
  children: React.ReactNode
}

export default function WarperSection({
  title,
  icon: Icon,
  description,
  children,
}: WarperSectionProps) {
  return (
    <section className="rounded-lg border bg-card/50 p-4">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 text-sm font-semibold">
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary">
              <Icon className="h-4 w-4" />
            </span>
            {title}
          </h3>
          {description && <p className="mt-1 pl-9 text-xs text-muted-foreground">{description}</p>}
        </div>
      </div>
      {children}
    </section>
  )
}

interface WarperStatTileProps {
  label: string
  value: React.ReactNode
  hint?: string
}

export function WarperStatTile({ label, value, hint }: WarperStatTileProps) {
  return (
    <div className="rounded-lg border bg-muted/20 p-3">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-1 text-sm font-medium">{value}</div>
      {hint && <div className="mt-1 text-xs text-muted-foreground">{hint}</div>}
    </div>
  )
}
