import { useState } from 'react'
import { postWarperResync } from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useNotifications } from '@/context/NotificationContext'
import type { WarperHealthResponse, WarperStatusResponse } from '@/types'
import { isWarperDisabled } from './utils'

export function flag(value: unknown) {
  if (typeof value === 'boolean') return value
  if (['1', 'enabled', 'on', 'true', 'active', 'yes'].includes(String(value).toLowerCase())) return true
  if (['0', 'disabled', 'off', 'false', 'inactive', 'no'].includes(String(value).toLowerCase())) return false
  return null
}
export function facts(status?: WarperStatusResponse | null) {
  const s = status?.status
  function group(key: string) {
    const value = s?.[key]
    return value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
  }
  const ip = group('ip_ranges')
  const routes = ip.routes_count
  return {
    domains: flag(group('domains').synced),
    applied: flag(ip.synced),
    exported: flag(ip.export_to_antizapret),
    routes: typeof routes === 'number' || typeof routes === 'string' ? routes : 'Нет данных',
    conflict: flag(group('subnet').conflict),
    full: flag(s?.fullvpn_warp_resolve ?? s?.fullvpn),
    patched: flag(group('kresd').patched),
    fullPatch: flag(group('kresd').fullvpn_patched),
  }
}
export function Check({
  label,
  value,
  yes = 'Включён',
  no = 'Выключен',
  warn = false,
}: {
  label: string
  value: boolean | null
  yes?: string
  no?: string
  warn?: boolean
}) {
  return (
    <div className="flex items-center justify-between gap-2 py-2 text-sm">
      <span>{label}</span>
      <Badge variant={value === null ? 'secondary' : warn ? 'warning' : value ? 'success' : 'secondary'}>
        {value === null ? 'Нет данных' : value ? yes : no}
      </Badge>
    </div>
  )
}
export function HealthChecks({
  status,
  health,
  onUpdated,
}: {
  status: WarperStatusResponse | null
  health: WarperHealthResponse | null
  onUpdated?: () => void
}) {
  const { confirm, dialogProps } = useConfirmDialog()
  const { success, error } = useNotifications()
  const [busy, setBusy] = useState(false)
  const { domains, applied, exported, routes, conflict, full, patched, fullPatch } = facts(status)
  const need = domains === false || applied === false || patched === false || (full === true && fullPatch === false)
  function repair() {
    confirm({
      title: 'Восстановить правила AZ-WARP?',
      description:
        'На узле «' +
        (health?.node_name || 'текущий') +
        '» повторно применятся правила, маршруты и патч DNS. Подключения могут кратковременно прерваться.',
      confirmLabel: 'Восстановить правила',
      destructive: true,
      onConfirm: async () => {
        setBusy(true)
        try {
          const result = await postWarperResync()
          success(result.message || 'Запрос отправлен')
          onUpdated?.()
        } catch (e) {
          error(e instanceof Error ? e.message : 'Не удалось восстановить правила')
        } finally {
          setBusy(false)
        }
      },
    })
  }
  return (
    <div className="mt-4 border-t pt-2">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <div className="grid gap-x-6 md:grid-cols-2">
        <Check label="Домены и DNS" value={domains} yes="Синхронизированы" no="Есть отличия" warn={domains === false} />
        <Check label="IP-подсети" value={applied} yes="Применены" no="Есть отличия" warn={applied === false} />
        <Check
          label="Текущая подсеть"
          value={conflict === null ? null : !conflict}
          yes="Конфликтов нет"
          no="Конфликт"
          warn={!!conflict}
        />
        <div className="flex justify-between py-2 text-sm">
          Маршруты на узле<strong>{routes}</strong>
        </div>
        <Check
          label="Патч DNS для FullVPN"
          value={fullPatch}
          yes="Установлен"
          no={full === false ? 'Не требуется' : 'Не установлен'}
          warn={full === true && fullPatch === false}
        />
        <Check label="Экспорт в AntiZapret" value={exported} />
      </div>
      {conflict && <p role="alert">Выберите свободную подсеть в настройках «Сеть и sing-box».</p>}
      {need && health?.active && !isWarperDisabled(health) && (
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-sm">
          Состояние узла отличается от сохранённых настроек.
          <Button size="sm" variant="outline" disabled={busy || !!health.update_pending} onClick={repair}>
            Восстановить правила
          </Button>
        </div>
      )}
    </div>
  )
}
