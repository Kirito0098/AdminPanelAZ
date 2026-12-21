import { cn } from '@/lib/utils'
import { parseProviderGeoSource, providerGeoSourceTitle } from './utils'

interface ProviderGeoSourceProps {
  source?: string | null
  compact?: boolean
  className?: string
}

export default function ProviderGeoSource({
  source,
  compact = false,
  className,
}: ProviderGeoSourceProps) {
  const geoSource = parseProviderGeoSource(source)
  if (!geoSource) return null

  if (compact && geoSource.provider === 'dbip') {
    return (
      <span
        className={cn('text-muted-foreground', className)}
        title={providerGeoSourceTitle(geoSource)}
      >
        <span className="block">Гео: DB-IP</span>
        <span className="block tabular-nums">{geoSource.version}</span>
      </span>
    )
  }

  const label =
    geoSource.provider === 'dbip'
      ? `Гео-источник: DB-IP Country Lite (${geoSource.version})`
      : compact
        ? 'Гео: RIPE Stat'
        : 'Гео-источник: RIPE Stat'

  return (
    <span
      className={cn('text-muted-foreground', className)}
      title={providerGeoSourceTitle(geoSource)}
    >
      {label}
    </span>
  )
}
