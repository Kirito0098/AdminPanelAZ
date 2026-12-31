import { useCallback, useEffect, useId, useState } from 'react'
import { ApiError, getDnsAaaa, setDnsAaaa } from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'
import { Network } from 'lucide-react'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { createLatestRequest } from '@/lib/latestRequest'
import type { DnsAaaaState, DnsAaaaTarget } from '@/types'

const TARGETS: Array<{ id: DnsAaaaTarget; label: string; resolver: string; file: string }> = [
  { id: 'antizapret', label: 'AntiZapret', resolver: 'kresd@1', file: 'custom.lua' },
  { id: 'vpn', label: 'Полный VPN', resolver: 'kresd@2', file: 'custom2.lua' },
]

type DnsAaaaCardProps = {
  activeNodeId: number | null
  disabled?: boolean
  pendingChanges?: boolean
  refreshKey?: number
  nodeName?: string
  onSavingChange?: (saving: boolean) => void
}

export default function DnsAaaaCard({
  activeNodeId,
  disabled = false,
  pendingChanges,
  refreshKey,
  nodeName,
  onSavingChange,
}: DnsAaaaCardProps) {
  const { success, error: notifyError, warning: notifyWarning } = useNotifications()
  const { confirm, dialogProps } = useConfirmDialog()
  const idBase = useId()
  const [state, setState] = useState<DnsAaaaState | null>(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [requests] = useState(() => createLatestRequest<number | null>(null))

  const load = useCallback(async () => {
    requests.reset(activeNodeId)
    setState(null)
    setLoadError(null)
    setLoading(false)
    if (activeNodeId == null) return
    const isCurrent = requests.begin()
    setLoading(true)
    try {
      const data = await getDnsAaaa()
      if (isCurrent()) setState(data)
    } catch (err) {
      if (!isCurrent()) return
      setLoadError(err instanceof ApiError ? err.message : 'Не удалось прочитать настройки DNS')
    } finally {
      if (isCurrent()) setLoading(false)
    }
  }, [activeNodeId, requests])

  useEffect(() => {
    void load()
    return () => requests.reset(null)
  }, [load, requests, refreshKey])

  function askToggle(target: (typeof TARGETS)[number], nodata: boolean) {
    confirm({
      title: nodata ? `${target.label}: отвечать NODATA на AAAA?` : `${target.label}: вернуть ответ :: на AAAA?`,
      description: `На узле «${nodeName}» DNS-резолвер ${target.resolver} перезапустится — несколько секунд клиенты не смогут разрешать имена. Клиенты могут помнить прежний ответ до суток: переподключите VPN или перезапустите приложение.`,
      confirmLabel: nodata ? 'Включить NODATA' : 'Вернуть ::',
      onConfirm: async () => {
        const isCurrent = requests.begin()
        setSaving(true)
        onSavingChange?.(true)
        try {
          const updated = await setDnsAaaa(target.id, nodata)
          const warnings = updated.warnings ?? []
          if (warnings.length === 0) {
            success(`${nodeName} · ${target.label}: ${nodata ? 'AAAA отвечает NODATA' : 'AAAA отвечает ::'}`)
          }
          for (const warning of warnings) notifyWarning(warning)
          if (isCurrent()) setState(updated)
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Не удалось изменить ответ на AAAA')
          if (isCurrent() && err instanceof ApiError && err.status === 409) void load()
        } finally {
          setSaving(false)
          onSavingChange?.(false)
        }
      },
    })
  }

  const controlsDisabled = disabled || loading || saving || state == null

  return (
    <section>
      <header>
        <Network />
        <div>
          <h2>Ответы на запросы IPv6</h2>
          <p>Как отвечать на запросы AAAA</p>
        </div>
      </header>
      {loading && (
        <p className="dn-issue" role="status">
          Загрузка настроек AAAA…
        </p>
      )}
      {loadError && (
        <div className="dn-issue">
          <SettingsAlert variant="danger" title="Не удалось прочитать настройки AAAA">
            {loadError}
          </SettingsAlert>
          <Button
            type="button"
            className="mt-3"
            variant="outline"
            size="sm"
            disabled={loading}
            onClick={() => void load()}
          >
            Повторить
          </Button>
        </div>
      )}
      {!!state?.warnings?.length && (
        <SettingsAlert variant="warning" title="HA-синхронизация: предупреждения">
          <ul className="list-disc space-y-1 pl-4">
            {state.warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        </SettingsAlert>
      )}
      {state &&
        TARGETS.map((target) => {
          const mode = state[target.id]
          const custom = mode !== 'nodata' && mode !== 'zero'
          const switchId = `${idBase}-${target.id}`
          const hintId = `${switchId}-hint`
          return (
            <div key={target.id} className="dn-switch">
              <div>
                <Label htmlFor={switchId}>{target.label}</Label>
                <small id={hintId} title={target.resolver}>
                  {custom
                    ? `Ручная настройка в ${target.file}. Измените её в редакторе файлов.`
                    : mode === 'nodata'
                      ? 'NODATA · без IPv6-адреса'
                      : 'Ответ ::'}
                </small>
              </div>
              <Switch
                id={switchId}
                aria-label={`NODATA · ${target.label}`}
                aria-describedby={hintId}
                checked={mode === 'nodata'}
                disabled={controlsDisabled || custom}
                onCheckedChange={(checked) => askToggle(target, checked)}
              />
            </div>
          )
        })}
      <footer>
        {pendingChanges
          ? 'Сначала примените или сбросьте изменения DNS.'
          : 'NODATA сообщает клиенту, что у домена нет IPv6-адреса. Режим меняется отдельно для каждого профиля VPN.'}
      </footer>
      <ConfirmDialogHost dialogProps={dialogProps} />
    </section>
  )
}
