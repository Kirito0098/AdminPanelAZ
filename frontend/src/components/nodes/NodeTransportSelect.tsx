import { useEffect, useState } from 'react'
import { Settings } from 'lucide-react'
import { listNodeTransports } from '@/api/nodes'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { cn } from '@/lib/utils'
import type { Node, NodeTransportId, NodeTransportOption } from '@/types'
import { nodeTransportId } from './nodeHelpers'

const DEFAULT_ITEMS: NodeTransportOption[] = [
  { id: 'http', label: 'HTTP', available: true },
  { id: 'mtls', label: 'HTTPS + mTLS', available: true },
  { id: 'ssh', label: 'SSH tunnel', available: false },
]

let transportsRequest: Promise<NodeTransportOption[]> | null = null

/** Один запрос на все карточки узлов: селектов на странице столько же, сколько узлов. */
function loadTransports(): Promise<NodeTransportOption[]> {
  if (!transportsRequest) {
    transportsRequest = listNodeTransports()
      .then((res) =>
        Array.isArray(res.items) && res.items.length > 0 ? res.items : DEFAULT_ITEMS,
      )
      .catch(() => DEFAULT_ITEMS)
      .finally(() => {
        transportsRequest = null
      })
  }
  return transportsRequest
}

type NodeTransportSelectProps = {
  node: Node
  compact?: boolean
  onChange: (transport: NodeTransportId) => void
  onConfigureSsh?: () => void
}

export default function NodeTransportSelect({
  node,
  compact = false,
  onChange,
  onConfigureSsh,
}: NodeTransportSelectProps) {
  const [items, setItems] = useState<NodeTransportOption[]>(DEFAULT_ITEMS)
  const current = nodeTransportId(node)
  const currentFallback = DEFAULT_ITEMS.find((item) => item.id === current)
  const allItems = items.some((item) => item.id === current) || !currentFallback ? items : [...items, currentFallback]
  const visibleItems = allItems.filter((item) => item.available || item.id === current)

  useEffect(() => {
    let cancelled = false
    loadTransports()
      .then((items) => {
        if (!cancelled) setItems(items)
      })
      .catch(() => {
        // keep defaults
      })
    return () => {
      cancelled = true
    }
  }, [])

  const select = (
    <Select
      value={current}
      disabled={node.is_local}
      onValueChange={(value) => {
        const next = value as NodeTransportId
        const opt = items.find((i) => i.id === next)
        if (!opt?.available || next === current) return
        onChange(next)
      }}
    >
      <SelectTrigger
        className={cn(compact ? 'h-8 w-[8.5rem] text-xs' : 'h-9 w-[11rem] text-sm')}
        title="Способ связи"
        aria-label="Способ связи"
      >
        <SelectValue placeholder="Способ связи" />
      </SelectTrigger>
      <SelectContent>
        {visibleItems.map((item) => (
          <SelectItem
            key={item.id}
            value={item.id}
            disabled={!item.available}
            title={item.available ? item.label : 'Модуль отключён'}
          >
            {item.label}
            {!item.available ? ' (выключено)' : ''}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )

  if (current === 'ssh' && onConfigureSsh && !node.is_local) {
    return (
      <div className="inline-flex items-center gap-1">
        {select}
        <Button
          type="button"
          variant="outline"
          size={compact ? 'icon' : 'sm'}
          className={compact ? 'h-8 w-8' : 'h-9'}
          title="Настроить SSH"
          aria-label="Настроить SSH"
          onClick={onConfigureSsh}
        >
          <Settings size={14} />
          {!compact && 'Настроить SSH'}
        </Button>
      </div>
    )
  }

  return select
}
