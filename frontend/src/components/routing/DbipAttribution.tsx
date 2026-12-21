import { cn } from '@/lib/utils'

interface DbipAttributionProps {
  className?: string
}

export default function DbipAttribution({ className }: DbipAttributionProps) {
  return (
    <p className={cn('text-[11px] leading-relaxed text-muted-foreground', className)}>
      IP Geolocation by{' '}
      <a
        href="https://db-ip.com"
        target="_blank"
        rel="noopener noreferrer"
        className="text-primary underline-offset-2 hover:underline"
      >
        DB-IP
      </a>
      {' · лицензия: '}
      <a
        href="https://creativecommons.org/licenses/by/4.0/"
        target="_blank"
        rel="noopener noreferrer"
        className="text-primary underline-offset-2 hover:underline"
      >
        CC BY 4.0
      </a>
      {' · адаптированное сопоставление, зеркало '}
      <a
        href="https://github.com/sapics/ip-location-db"
        target="_blank"
        rel="noopener noreferrer"
        className="text-primary underline-offset-2 hover:underline"
      >
        sapics/ip-location-db
      </a>
    </p>
  )
}
