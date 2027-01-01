import { useState, type ReactNode } from 'react'
import { CalendarDays, Gauge } from 'lucide-react'
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs'
import { DialogTitle, DialogDescription } from '@/components/ui/dialog'
import { getConfigStatus } from '@/lib/configCardUtils'
import { formatDate } from '@/lib/datetime'
import type { ClientAccessPolicy, VpnConfig } from '@/types'
import { DeviceIcon, deviceName } from './ClientDevice'
import './ClientActionsDialog.css'

interface ClientActionPagesProps {
  config: VpnConfig
  policy?: ClientAccessPolicy
  protocol: string
  profileFirst?: boolean
  actions: ReactNode
  access: ReactNode
  profile: ReactNode
  files: ReactNode
}

function Usage({ policy }: { policy?: ClientAccessPolicy }) {
  const limit = policy?.traffic_limit_bytes ?? 0
  const used = policy?.traffic_consumed_bytes ?? 0
  const percent = limit > 0 ? Math.min(100, Math.max(0, (100 * used) / limit)) : 0
  const until = policy?.access_until ? formatDate(policy.access_until) : policy ? 'Без срока' : '—'
  return (
    <div className="ra-usage">
      <div>
        <small>
          <CalendarDays />
          Доступ до
        </small>
        <strong>{until}</strong>
      </div>
      <div>
        <small>
          <Gauge />
          Трафик
        </small>
        <strong>
          {policy?.traffic_consumed_human ?? '—'}{' '}
          <span>{limit > 0 ? '/ ' + (policy?.traffic_limit_human ?? '—') : policy ? 'без лимита' : ''}</span>
        </strong>
        {limit > 0 && <progress className="ra-meter" aria-label="Использовано трафика" value={percent} max={100} />}
      </div>
    </div>
  )
}

export default function ClientActionPages({
  config,
  policy,
  protocol,
  profileFirst,
  actions,
  access,
  profile,
  files,
}: ClientActionPagesProps) {
  const status = getConfigStatus(config, policy)
  const details = [
    deviceName(config),
    protocol,
    policy?.node_name || config.node_label,
    config.owner_username && '@' + config.owner_username,
  ]
    .filter(Boolean)
    .join(' · ')
  const pages = [
    { id: 'actions', label: 'Действия', content: actions },
    { id: 'access', label: 'Доступ', content: access },
    { id: 'profile', label: 'Профиль', content: profile },
    { id: 'files', label: 'Файлы', content: files },
  ].filter((page) => page.content)
  const [selected, setSelected] = useState(profileFirst && profile ? 'profile' : pages[0]?.id)
  const active = pages.some((page) => page.id === selected) ? selected : pages[0]?.id
  return (
    <>
      <div className="ra-head">
        <span className="ra-symbol">
          <DeviceIcon config={config} size={24} />
        </span>
        <div>
          <div className="ra-title">
            <DialogTitle title={config.client_name}>{config.client_name}</DialogTitle>
            <span data-tone={status.variant}>{status.label}</span>
          </div>
          <DialogDescription>{details}</DialogDescription>
          {!policy && <small>Политика не загружена</small>}
        </div>
      </div>
      {active ? (
        <Tabs value={active} onValueChange={setSelected} className="ra-tabs">
          <TabsList aria-label="Управление клиентом">
            {pages.map(({ id, label }) => (
              <TabsTrigger key={id} value={id}>
                {label}
              </TabsTrigger>
            ))}
          </TabsList>
          {pages.map(({ id, content }) => (
            <TabsContent key={id} value={id}>
              {id === 'actions' && <Usage policy={policy} />}
              {content}
            </TabsContent>
          ))}
        </Tabs>
      ) : (
        <p className="px-6 pb-6 text-sm text-muted-foreground">Нет доступных действий.</p>
      )}
    </>
  )
}
