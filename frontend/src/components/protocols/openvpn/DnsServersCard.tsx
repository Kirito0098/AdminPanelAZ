import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Globe, RefreshCw, Save, Server, ShieldCheck } from 'lucide-react'
import { ApiError, applyDnsServers, getDnsServers } from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { DOCS } from '@/lib/docsUrls'
import { createLatestRequest } from '@/lib/latestRequest'
import type { DnsServersState } from '@/types'

export type DnsChoice = Pick<DnsServersState, 'antizapret' | 'vpn'>

type DnsServersCardProps = {
  activeNodeId: number
  nodeName: string
  disabled?: boolean
  aaaaSaving?: boolean
  initialDraft?: DnsChoice
  pendingElsewhere?: boolean
  onDraftChange?: (draft?: DnsChoice) => void
  children?: (blocked: boolean, refreshKey: number) => ReactNode
}

// Правило setup.sh и effective_vpn_dns в kresd_dns_choice.py.
function vpnResolver(choice: DnsChoice) {
  return choice.vpn === '1' && choice.antizapret !== '1' ? choice.antizapret : '2'
}

const targets = [
  { key: 'antizapret', name: 'AntiZapret', resolver: 'kresd@1', icon: Globe },
  { key: 'vpn', name: 'Полный VPN', resolver: 'kresd@2', icon: ShieldCheck },
] as const

export default function DnsServersCard({
  activeNodeId,
  nodeName,
  disabled = false,
  aaaaSaving = false,
  initialDraft,
  onDraftChange,
  pendingElsewhere,
  children,
}: DnsServersCardProps) {
  const { success, error: notifyError, warning: notifyWarning } = useNotifications()
  const { trackBackgroundTask } = useProgress()
  const { confirm, dialogProps } = useConfirmDialog()
  const [requests] = useState(() => createLatestRequest(activeNodeId))
  const [state, setState] = useState<DnsServersState | null>(null)
  const [draft, setDraft] = useState<DnsChoice | undefined>(initialDraft)
  const [loadError, setLoadError] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)

  const load = useCallback(async () => {
    const current = requests.begin()
    setLoading(true)
    setLoadError('')
    setState(null)
    try {
      const data = await getDnsServers()
      if (current()) setState(data)
    } catch (err) {
      if (current()) setLoadError(err instanceof ApiError ? err.message : 'Не удалось прочитать выбор DNS-серверов')
    } finally {
      if (current()) setLoading(false)
    }
  }, [requests])

  useEffect(() => {
    void load()
    return () => requests.reset(activeNodeId)
  }, [load, activeNodeId, requests])

  const choice = draft ?? state
  const label = (value: string) =>
    state?.antizapret_options.find((option) => option.value === value)?.label ?? `Набор ${value}`
  const currentAz = state?.applied_antizapret ?? state?.antizapret
  const currentVpn = state?.applied_vpn_dns ?? (state ? vpnResolver(state) : undefined)
  const mismatch = !!state && (currentAz !== state.antizapret || currentVpn !== vpnResolver(state))
  const valid =
    !!state?.supported &&
    !!choice &&
    targets.every(({ key }) => {
      const value = choice[key]
      return (
        /^[1-7]$/.test(value) &&
        (key !== 'vpn' || Number(value) <= 2) &&
        state[`${key}_options`].some((option) => option.value === value)
      )
    })
  const locked = disabled || aaaaSaving || loading || saving || !state?.supported
  const canApply = !locked && valid && (!!draft || mismatch)
  function change(next?: DnsChoice) {
    const value = next && (next.antizapret !== state?.antizapret || next.vpn !== state?.vpn) ? next : undefined
    setDraft(value)
    onDraftChange?.(value)
  }
  function askApply() {
    if (!canApply || !choice || !currentAz || !currentVpn) return
    const vpnLabel = state?.vpn_options.find((option) => option.value === choice.vpn)?.label
    confirm({
      title: `Применить DNS на узле «${nodeName}»?`,
      children: (
        <div className="dn-review">
          <strong>AntiZapret</strong>
          <p>
            {label(currentAz)} → {label(choice.antizapret)}
          </p>
          <strong>Полный VPN</strong>
          <p>
            {label(currentVpn)} → {label(vpnResolver(choice))}
          </p>
          <p>{vpnLabel}</p>
        </div>
      ),
      alert: {
        variant: 'warning',
        title: 'Перезапуск DNS-служб',
        children:
          'Разрешение имён может прерваться на несколько секунд. Клиенты могут хранить прежние ответы до суток.',
      },
      confirmLabel: 'Применить DNS',
      onConfirm: async () => {
        const current = requests.begin()
        setSaving(true)
        try {
          const updated = await applyDnsServers(Number(choice.antizapret), Number(choice.vpn))
          if (current()) {
            setState(updated)
            change()
          }
          if (!updated.warnings.length) success(`DNS обновлён на узле «${nodeName}»`)
          for (const warning of updated.warnings) notifyWarning(warning)
          if (updated.ha_task_id)
            trackBackgroundTask(updated.ha_task_id, {
              onComplete: () => success(`HA-синхронизация DNS завершена · ${nodeName}`),
              onError: (task, message) => notifyError(task?.error || task?.message || message),
            })
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Не удалось применить DNS-серверы')
          if (current()) void load()
        } finally {
          setSaving(false)
        }
      },
    })
  }
  return (
    <>
      <PageSectionHeader
        icon={Globe}
        title="DNS"
        description={
          <p className="dn-node">
            <Server size={14} />
            {nodeName} · Knot Resolver
          </p>
        }
        docsHref={DOCS.antizapretConfig}
        actions={
          <div className="dn-actions">
            {draft ? (
              <Button variant="outline" disabled={saving} onClick={() => change()}>
                Сбросить
              </Button>
            ) : (
              <Button
                variant="outline"
                disabled={loading || saving || aaaaSaving}
                onClick={() => {
                  void load()
                  setRefreshKey((n) => n + 1)
                }}
              >
                <RefreshCw size={15} />
                Обновить
              </Button>
            )}
            <Button disabled={!canApply} onClick={askApply}>
              <Save size={15} />
              Применить DNS
            </Button>
          </div>
        }
      />
      {pendingElsewhere && <p role="status">На другом узле остались несохранённые изменения DNS.</p>}
      {state?.warnings.map((warning) => (
        <SettingsAlert key={warning} variant="warning">
          {warning}
        </SettingsAlert>
      ))}
      {state?.supported && !valid && (
        <SettingsAlert variant="warning">Набор недоступен на этом узле. Выберите другой вариант.</SettingsAlert>
      )}
      <div className="dn-grid">
        {!state?.supported || !choice ? (
          <section className="dn-issue">
            {loadError ? (
              <>
                <SettingsAlert variant="danger" title="Не удалось загрузить DNS-серверы">
                  {loadError}
                </SettingsAlert>
                <Button variant="outline" className="mt-3" onClick={() => void load()}>
                  Повторить
                </Button>
              </>
            ) : (
              <p role="status">
                {loading ? 'Загрузка наборов DNS…' : 'На установленной версии AntiZapret выбор DNS недоступен.'}
              </p>
            )}
          </section>
        ) : (
          targets.map(({ key, name, resolver, icon: Icon }) => (
            <section key={key}>
              <header>
                <Icon />
                <div>
                  <h2>{name}</h2>
                  <p>DNS для профилей {key}-*</p>
                </div>
                <code>{resolver}</code>
              </header>
              <fieldset aria-label={`DNS · ${name}`}>
                {state[`${key}_options`].map((option) => (
                  <label key={option.value} className="dn-option">
                    <input
                      type="radio"
                      name={key}
                      value={option.value}
                      checked={choice[key] === option.value}
                      disabled={locked}
                      onChange={() => change({ antizapret: choice.antizapret, vpn: choice.vpn, [key]: option.value })}
                    />
                    <span>
                      <strong>
                        {option.label}
                        {(key === 'antizapret' ? currentAz : state.vpn) === option.value && (
                          <em>{key === 'vpn' && mismatch ? 'В setup' : 'Действует'}</em>
                        )}
                      </strong>
                      {key === 'vpn' && (
                        <small>
                          {option.value === '1'
                            ? choice.antizapret === '1'
                              ? 'Для первого набора сохраняются международные DNS.'
                              : `Итоговый набор — ${label(choice.antizapret)}`
                            : 'Клиенты могут указывать собственный DNS.'}
                        </small>
                      )}
                    </span>
                  </label>
                ))}
              </fieldset>
              {key === 'vpn' && currentVpn && <footer>Сейчас используется {label(currentVpn)}</footer>}
            </section>
          ))
        )}
        {children?.(!!draft || saving, refreshKey)}
      </div>
      {draft && (
        <div className="dn-pending" role="status">
          <span>
            После применения · AntiZapret — {label(draft.antizapret)} · Полный VPN — {label(vpnResolver(draft))}
          </span>
          <Button disabled={!canApply} onClick={askApply}>
            Применить DNS
          </Button>
        </div>
      )}
      <ConfirmDialogHost dialogProps={dialogProps} />
    </>
  )
}
