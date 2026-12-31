import { ChevronRight, KeyRound, Settings } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'

export default function More() {
  const { features } = useTgAuth()
  const links = [
    ...(features.unlock_codes ? [{ to: '/unlock-codes', label: 'Ключи продления', icon: KeyRound }] : []),
    { to: '/settings', label: 'Настройки', icon: Settings },
  ]
  return (
    <div className="tg-mini-dashboard space-y-3">
      <h1 className="text-xl font-semibold">Ещё</h1>
      <div className="divide-y divide-border rounded-2xl border bg-card">
        {links.map(({ to, label, icon: Icon }) => (
          <Link className="flex min-h-14 items-center gap-3 px-4 py-3 text-sm font-medium" to={to} key={to}>
            <Icon size={18} className="text-primary" aria-hidden />
            {label}
            <ChevronRight className="ml-auto text-muted-foreground" size={16} aria-hidden />
          </Link>
        ))}
      </div>
    </div>
  )
}
