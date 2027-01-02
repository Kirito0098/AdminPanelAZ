import { ChevronRight, MonitorSmartphone, ShieldCheck } from 'lucide-react'
import { protocolLabel } from '@/lib/vpnTypes'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import type { SubscriberRequest } from '@/tg-mini/api'
import type { TgMeConfig, TgMeConfigNode } from '@/types'
import { useState } from 'react'
import '@/tg-mini/styles/subscriber.css'

const states = {
  pending: 'на рассмотрении',
  approved: 'одобрена',
  rejected: 'отклонена',
  expired: 'срок истёк',
}

export function RequestStatus({ request }: { request?: SubscriberRequest | null }) {
  if (!request) return null
  return (
    <div role="status" className="text-sm space-y-1">
      <p>Заявка №{request.id} · {states[request.state] ?? request.state}</p>
      {request.state === 'pending' && request.receipt_received && (
        <p className="text-muted-foreground">Чек получен. Бот сообщит о решении.</p>
      )}
      {request.state === 'rejected' && request.reason && <p>{request.reason}</p>}
    </div>
  )
}

export function ConnectCard({ groups, quotaLabel, onConnect, downloads }: {
  groups: TgMeConfig[]
  quotaLabel: string
  onConnect: (entry: TgMeConfigNode & { clientName: string }) => void
  downloads: boolean
}) {
  const [picked, setPicked] = useState<number>()
  const profiles = groups.flatMap(group => group.nodes.map(node => ({ ...node, clientName: group.name })))
  const selected = profiles.find(node => node.config_id === picked) ?? profiles[0]
  return (
    <Card>
      <CardContent className="p-4 space-y-3">
        {!downloads ? (
          <p className="text-sm">Выдача профилей отключена администратором.</p>
        ) : selected ? (
          <>
            {profiles.length > 1 ? (
              <label className="block text-xs text-muted-foreground">
                Профиль подключения
                <select
                  className="subscriber-select"
                  value={selected.config_id}
                  onChange={event => setPicked(Number(event.target.value))}
                >
                  {profiles.map(node => (
                    <option key={node.config_id} value={node.config_id}>
                      {node.clientName} · {node.node_label} · {protocolLabel(node.vpn_type)}
                    </option>
                  ))}
                </select>
              </label>
            ) : <p className="text-sm font-medium [overflow-wrap:anywhere]">{selected.clientName} · {selected.node_label}</p>}
            <Button className="w-full gap-2" onClick={() => onConnect(selected)}>
              <ShieldCheck size={18} aria-hidden />Подключить VPN
            </Button>
            <p className="text-xs text-muted-foreground">Выберите систему устройства. Бот пришлёт файл и инструкцию по установке.</p>
          </>
        ) : <p className="text-sm">Для подключения добавьте устройство или запросите профиль.</p>}
        <a className="subscriber-devices" href="#/devices">
          <MonitorSmartphone size={18} aria-hidden />Устройства
          <span>{quotaLabel}</span><ChevronRight size={16} aria-hidden />
        </a>
      </CardContent>
    </Card>
  )
}
