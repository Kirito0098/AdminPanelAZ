import type { UserDeletePreview } from '@/api/client'

export default function DeleteImpact({ plan, keep = false }: { plan: UserDeletePreview; keep?: boolean }) {
  return (
    <span className="my-3 grid gap-1 rounded-xl border border-border bg-muted/40 p-3 text-sm text-foreground">
      <strong>VPN-профили · {plan.remove + plan.transfer}</strong>
      <span>
        Удалить · {keep ? 0 : plan.remove} · Передать вам · {plan.transfer + (keep ? plan.remove : 0)}
      </span>
      <span className="text-xs text-muted-foreground">Затронуто узлов · {plan.nodes} · Без копий HA</span>
    </span>
  )
}
