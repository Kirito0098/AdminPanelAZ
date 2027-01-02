import {
  Ban,
  CheckCircle2,
  Trash2,
  TriangleAlert,
  CalendarClock,
  Gauge,
  LockOpen,
  UserRound,
  Users,
  RefreshCw,
  Shield,
  type LucideIcon,
} from 'lucide-react'
const symbols: Record<string, LucideIcon> = {
  block_temp: Ban,
  unblock: LockOpen,
  delete: Trash2,
  renew_cert: RefreshCw,
  change_owner: UserRound,
}
export function BulkIcon({ action }: { action: string }) {
  const Icon = symbols[action] ?? Users
  return <Icon size={16} aria-hidden />
}
export function PromptMark({ title, danger = false }: { title: string; danger?: boolean }) {
  const Icon = /удал/i.test(title)
    ? Trash2
    : /разблок|снять блок/i.test(title)
      ? LockOpen
      : /блок/i.test(title)
        ? Ban
        : /трафик|лимит/i.test(title)
          ? Gauge
          : /сертификат|продл|срок/i.test(title)
            ? CalendarClock
            : /владель/i.test(title)
              ? Users
              : danger
                ? TriangleAlert
                : /подтверж/i.test(title)
                  ? Shield
                  : CheckCircle2
  return <Icon aria-hidden />
}
export function Days({ value, set, renew = false }: { value: string; set: (next: string) => void; renew?: boolean }) {
  return (
    <div className="rx-days" role="group" aria-label="Быстрый выбор срока">
      {(renew ? [30, 90, 180, 365] : [1, 7, 14, 30]).map((n) => (
        <button type="button" key={n} aria-pressed={Number(value) === n} onClick={() => set(String(n))}>
          {n} дн.
        </button>
      ))}
    </div>
  )
}
