import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Plus, Trash2, Globe, RefreshCw, Save, Server, ShieldCheck } from 'lucide-react'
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

export type DnsChoice = Pick<DnsServersState, 'antizapret' | 'vpn' | 'custom'>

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
  if (choice.vpn === 'custom') return 'custom'
  return choice.vpn === '1' && choice.antizapret !== '1' ? choice.antizapret : '2'
}

const targets = [
  { key: 'antizapret', name: 'AntiZapret', resolver: 'kresd@1', icon: Globe },
  { key: 'vpn', name: 'Полный VPN', resolver: 'kresd@2', icon: ShieldCheck },
] as const

type Scope = 'vpn' | 'antizapret'

// Номера зависят от установленного kresd.conf: под 6 встречаются и Comss, и GeoHide.
// Неизвестные подписи агента оставляем без изменений.
function preset(label: string) {
  switch (label) {
    case 'MSK-IX + NSDI + BI.ZONE + TransTeleCom (по умолчанию, для РФ)':
    case 'Для России':
      return { title: 'Для России', hint: 'MSK-IX, NSDI, BI.ZONE и ТТК' }
    case 'Cloudflare + Quad9 + ControlD + UltraDNS':
    case 'Международные DNS':
      return { title: 'Международные DNS', hint: 'Cloudflare, Quad9, Control D и UltraDNS' }
    case 'Яндекс (EDNS Client Subnet)':
    case 'Google (EDNS Client Subnet)':
    case 'Яндекс':
    case 'Google':
      return { title: label.split(' ')[0], hint: 'DNS с поддержкой EDNS Client Subnet' }
    case 'AdGuard (блокировка рекламы и фишинга)':
    case 'AdGuard':
      return { title: 'AdGuard', hint: 'Блокировка рекламы и фишинга' }
    case 'Comss (доп. проксирование)':
    case 'GeoHide (доп. проксирование)':
    case 'Comss':
    case 'GeoHide':
      return { title: label.split(' ')[0], hint: 'Дополнительное проксирование для части сайтов' }
    default:
      return { title: label, hint: undefined }
  }
}

function vpnTitle(label: string) {
  if (label === 'Как у AntiZapret (self-hosted)') return 'Использовать DNS AntiZapret'
  if (label === 'Cloudflare/Quad9 — разрешает свой DNS в vpn-*') return 'Разрешить свой DNS на клиенте'
  return label
}

function dnsAddressErrors(values: string[], ipv6Disabled?: boolean) {
  const seen = new Set<string>()
  return values.map((raw) => {
    const ip = raw.trim()
    if (!ip) return 'Введите IP-адрес'
    let normalized: string | undefined
    if (ip.includes(':') && /^[a-f\d:.]+$/i.test(ip)) {
      if (ipv6Disabled) return 'На узле отключён IPv6 для исходящих запросов DNS. Укажите IPv4'
      try {
        normalized = new URL('http://[' + ip + ']/').hostname
      } catch {
        normalized = undefined
      }
    } else if (
      ip.split('.').length === 4 &&
      ip.split('.').every((x) => /^(0|[1-9]\d{0,2})$/.test(x) && Number(x) <= 255)
    )
      normalized = ip
    if (
      !normalized ||
      ['0.0.0.0', '255.255.255.255', '[::]'].includes(normalized) ||
      /^\[ff/i.test(normalized) ||
      /^2(?:2[4-9]|3\d)\./.test(ip)
    )
      return 'Укажите IPv4 или IPv6 без порта и протокола'
    if (seen.has(normalized)) return 'Этот адрес уже указан'
    seen.add(normalized)
    return ''
  })
}

function listFor(choice: DnsChoice, key: Scope) {
  return choice.custom?.[key]?.length ? choice.custom[key] : ['']
}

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
      if (current())
        setLoadError(err instanceof ApiError ? err.message : 'Не удалось прочитать выбор DNS-серверов')
    } finally {
      if (current()) setLoading(false)
    }
  }, [requests])

  useEffect(() => {
    void load()
    return () => requests.reset(activeNodeId)
  }, [load, activeNodeId, requests])

  const choice = draft ?? state
  const options = (key: Scope) =>
    state?.[`${key}_options`].map(({ value, label }) => ({
      value,
      ...(key === 'antizapret' ? preset(label) : { title: vpnTitle(label), hint: undefined }),
    }))
  const label = (value: string) =>
    preset(state?.antizapret_options.find((option) => option.value === value)?.label ?? `Набор ${value}`).title
  function display(cfg: DnsChoice, key: Scope, value = key === 'vpn' ? vpnResolver(cfg) : cfg.antizapret) {
    if (value !== 'custom') return label(value)
    return listFor(cfg, key === 'vpn' && cfg.vpn === '1' ? 'antizapret' : key).join(', ')
  }
  const currentAz = state?.applied_antizapret ?? state?.antizapret
  const currentVpn = state?.applied_vpn_dns ?? (state ? vpnResolver(state) : undefined)
  const mismatch = !!state && (currentAz !== state.antizapret || currentVpn !== vpnResolver(state))
  const valid =
    !!state?.supported &&
    !!choice &&
    targets.every(({ key }) => {
      const value = choice[key]
      if (value === 'custom')
        return (
          state.custom_supported && !dnsAddressErrors(listFor(choice, key), state.ipv6_disabled).some(Boolean)
        )
      return (
        /^[1-7]$/.test(value) &&
        (key !== 'vpn' || Number(value) <= 2) &&
        state[`${key}_options`].some((option) => option.value === value)
      )
    })
  const locked = disabled || aaaaSaving || loading || saving || !state?.supported
  const canApply = !locked && valid && (!!draft || mismatch)
  function change(next?: DnsChoice) {
    const value =
      next &&
      state &&
      targets.some(
        ({ key }) =>
          next[key] !== state[key] ||
          (next[key] === 'custom' &&
            JSON.stringify(next.custom?.[key]) !== JSON.stringify(state.custom?.[key])),
      )
        ? next
        : undefined
    setDraft(value)
    onDraftChange?.(value)
  }
  function askApply() {
    if (!canApply || !state || !choice || !currentAz || !currentVpn) return
    const vpnLabel = options('vpn')?.find((option) => option.value === choice.vpn)?.title
    confirm({
      title: `Применить DNS на узле «${nodeName}»?`,
      className: 'z-[110]',
      children: (
        <div className="dn-review">
          <strong>AntiZapret</strong>
          <p>
            {display(state, 'antizapret', currentAz)} → {display(choice, 'antizapret')}
          </p>
          <strong>Полный VPN</strong>
          <p>
            {display(state, 'vpn', currentVpn)} → {display(choice, 'vpn')}
          </p>
          <p>
            {choice.vpn === 'custom'
              ? 'Запросы DNS полного VPN будут направлены на резолвер узла.'
              : vpnLabel}
          </p>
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
          const custom = Object.fromEntries(
            targets
              .filter(({ key }) => choice[key] === 'custom')
              .map(({ key }) => [key, listFor(choice, key).map((ip) => ip.trim())]),
          )
          const updated = Object.keys(custom).length
            ? await applyDnsServers(
                choice.antizapret === 'custom' ? 'custom' : Number(choice.antizapret),
                choice.vpn === 'custom' ? 'custom' : Number(choice.vpn),
                custom,
              )
            : await applyDnsServers(Number(choice.antizapret), Number(choice.vpn))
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
      {choice && (choice.antizapret === 'custom' || choice.vpn === 'custom') && (
        <aside className="dn-reinstall">
          <strong>Свои DNS при переустановке</strong>
          <small>
            Установщик AntiZapret-VPN может заменить адреса. После переустановки проверьте настройки.
          </small>
        </aside>
      )}
      {state?.supported &&
        !valid &&
        ((choice?.antizapret !== 'custom' && choice?.vpn !== 'custom') || !state.custom_supported) && (
          <SettingsAlert variant="warning">
            Набор недоступен на этом узле. Выберите другой вариант.
          </SettingsAlert>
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
                {loading
                  ? 'Загрузка наборов DNS…'
                  : 'На установленной версии AntiZapret выбор DNS недоступен.'}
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
                {options(key)?.map(({ value, title, hint }) => (
                  <label key={value} className="dn-option">
                    <input
                      type="radio"
                      name={key}
                      value={value}
                      checked={choice[key] === value}
                      disabled={locked}
                      onChange={() =>
                        change({
                          antizapret: choice.antizapret,
                          vpn: choice.vpn,
                          custom: choice.custom,
                          [key]: value,
                        })
                      }
                    />
                    <span>
                      <strong>
                        {title}
                        {(key === 'antizapret' ? currentAz : state.vpn) === value && (
                          <em>{key === 'vpn' && mismatch ? 'В setup' : 'Действует'}</em>
                        )}
                      </strong>
                      {hint && <small>{hint}</small>}
                      {key === 'vpn' && (
                        <small>
                          {value === '1'
                            ? choice.antizapret === '1'
                              ? `Для первого набора сохраняется вариант «${label('2')}».`
                              : `Итоговый набор — ${display(choice, 'antizapret')}`
                            : `Набор на узле — «${label('2')}».`}
                        </small>
                      )}
                    </span>
                  </label>
                ))}
                {state.custom_supported && (
                  <CustomEditor
                    scope={key}
                    name={name}
                    choice={choice}
                    saved={state}
                    disabled={locked}
                    change={change}
                  />
                )}
              </fieldset>
              {key === 'vpn' && currentVpn && (
                <footer>Сейчас используется {display(state, 'vpn', currentVpn)}</footer>
              )}
            </section>
          ))
        )}
        {children?.(!!draft || saving, refreshKey)}
      </div>
      {draft && (
        <div className="dn-pending" role="status">
          <span>
            {valid
              ? 'После применения · AntiZapret — ' +
                display(draft, 'antizapret') +
                ' · Полный VPN — ' +
                display(draft, 'vpn')
              : 'Проверьте выбранные DNS-серверы'}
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

function CustomEditor({
  scope,
  name,
  choice,
  saved,
  disabled,
  change,
}: {
  scope: Scope
  name: string
  choice: DnsChoice
  saved: DnsServersState
  disabled: boolean
  change: (choice: DnsChoice) => void
}) {
  const selected = choice[scope] === 'custom'
  const list = listFor(choice, scope)
  const errors = dnsAddressErrors(list, saved.ipv6_disabled)
  const update = (values: string[]) => change({ ...choice, custom: { ...choice.custom, [scope]: values } })
  return (
    <div className="dn-custom">
      <label className="dn-option">
        <input
          type="radio"
          name={scope}
          value="custom"
          checked={selected}
          disabled={disabled}
          onChange={() => change({ ...choice, [scope]: 'custom' })}
        />
        <span>
          <strong>Свои DNS-серверы{saved[scope] === 'custom' && <em>Действует</em>}</strong>
          <small>
            {!selected && choice.custom?.[scope]?.length
              ? list.join(', ')
              : saved.ipv6_disabled
                ? 'Указать IPv4 на узле'
                : 'Указать IP-адреса на узле'}
          </small>
        </span>
      </label>
      {selected && (
        <div className="dn-fields">
          {list.map((ip, i) => (
            <div key={i}>
              <div className="dn-address">
                <input
                  aria-label={name + ' · DNS ' + (i + 1)}
                  disabled={disabled}
                  value={ip}
                  spellCheck={false}
                  autoComplete="off"
                  placeholder={saved.ipv6_disabled ? 'IPv4' : 'IPv4 или IPv6'}
                  aria-invalid={Boolean(ip && errors[i])}
                  maxLength={45}
                  onChange={(e) => update(list.map((v, j) => (i === j ? e.target.value : v)))}
                />
                {list.length > 1 && (
                  <button
                    type="button"
                    disabled={disabled}
                    aria-label={'Удалить DNS ' + (i + 1) + ' · ' + name}
                    onClick={() => update(list.filter((_, j) => j !== i))}
                  >
                    <Trash2 size={15} />
                  </button>
                )}
              </div>
              {errors[i] && <small className={ip ? 'dn-error' : ''}>{errors[i]}</small>}
            </div>
          ))}
          <button
            className="dn-add"
            type="button"
            disabled={disabled || errors.some(Boolean) || list.length >= 16}
            onClick={() => update([...list, ''])}
          >
            <Plus size={14} />
            Добавить сервер
          </button>
        </div>
      )}
    </div>
  )
}
