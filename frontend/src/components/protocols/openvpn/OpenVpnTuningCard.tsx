import OpenVpnComparisonPanel from './OpenVpnComparisonPanel'
import { useCallback, useEffect, useState } from 'react'
import {
  ApiError,
  applyOpenVpnDco,
  applyOpenVpnMtu,
  applyOpenVpnPatch,
  applyOpenVpnProtocols,
  applyOpenVpnTuning,
  getOpenVpnTuning,
} from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { createLatestRequest } from '@/lib/latestRequest'
import {
  ALL_OPENVPN_FORM_SCOPES,
  computeMtuChanges,
  DEFAULT_OPENVPN_TUNING_FORM,
  mergeOpenVpnTuningForm,
  syncFieldsForAction,
  toggleChangeNeeded,
  type OpenVpnTuningFormScope,
  type OpenVpnTuningFormState,
} from '@/lib/openVpnTuningForm'
import type { OpenVpnToggleState, OpenVpnTuningState } from '@/types'

const PATCH_OPTIONS = [
  { value: '1', label: '1 — не устанавливать (снять патч)' },
  { value: '2', label: '2 — Random (по умолчанию)' },
  { value: '3', label: '3 — Strong' },
  { value: '4', label: '4 — Error-Free (для роутеров)' },
]

const TOGGLE_HINT: Record<OpenVpnToggleState, string> = {
  on: 'включено во всех конфигах',
  off: 'выключено во всех конфигах',
  mixed: 'в разных конфигах по-разному',
  unknown: 'в конфигах нет нужных строк',
}

function ToggleStateBadge({ value }: { value: OpenVpnToggleState }) {
  if (value === 'on')
    return (
      <Badge variant="outline" className="border-emerald-500/40 text-emerald-700 dark:text-emerald-300">
        вкл
      </Badge>
    )
  if (value === 'off') return <Badge variant="outline">выкл</Badge>
  if (value === 'mixed')
    return (
      <Badge variant="outline" className="border-amber-500/40 text-amber-700 dark:text-amber-300">
        разнобой
      </Badge>
    )
  return (
    <Badge variant="outline" className="text-muted-foreground">
      нет данных
    </Badge>
  )
}

type OpenVpnTuningCardProps = {
  activeNodeId: number | null
  nodeName?: string | null
  disabled?: boolean
  tab: number
  onChange?: (values: [boolean, boolean]) => void
}

export default function OpenVpnTuningCard({
  activeNodeId,
  nodeName,
  disabled = false,
  tab,
  onChange,
}: OpenVpnTuningCardProps) {
  const { success, error: notifyError } = useNotifications()
  const { trackBackgroundTask } = useProgress()
  const { confirm, dialogProps } = useConfirmDialog()
  const [state, setState] = useState<OpenVpnTuningState | null>(null)
  const [form, setForm] = useState<OpenVpnTuningFormState>(DEFAULT_OPENVPN_TUNING_FORM)
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [requests] = useState(() => createLatestRequest<number | null>(null))

  const syncFromState = useCallback(
    (data: OpenVpnTuningState, scopes: OpenVpnTuningFormScope[] = ALL_OPENVPN_FORM_SCOPES) => {
      setState(data)
      setForm((current) => mergeOpenVpnTuningForm(current, data, scopes))
    },
    [],
  )

  const trackHaTask = useCallback(
    (taskId: string | null | undefined) => {
      if (!taskId) return
      trackBackgroundTask(taskId, {
        onComplete: () => success('HA-синхронизация OpenVPN завершена'),
        onError: (task, errMessage) => notifyError(task?.error || task?.message || errMessage),
      })
    },
    [notifyError, success, trackBackgroundTask],
  )

  const load = useCallback(async () => {
    requests.reset(activeNodeId)
    setState(null)
    setLoadError(null)
    setLoading(false)
    if (activeNodeId == null) return
    const isCurrent = requests.begin()
    setLoading(true)
    try {
      const data = await getOpenVpnTuning()
      if (isCurrent()) syncFromState(data)
    } catch (err) {
      if (!isCurrent()) return
      setLoadError(err instanceof ApiError ? err.message : 'Не удалось прочитать настройки OpenVPN')
    } finally {
      if (isCurrent()) setLoading(false)
    }
  }, [activeNodeId, requests, syncFromState])

  useEffect(() => {
    void load()
  }, [load])

  const { duplicate, logs, mtuOpenvpn, mtuWireguard, dco, patchAlgorithm, protocols } = form
  const setFormField = <K extends keyof OpenVpnTuningFormState>(key: K, value: OpenVpnTuningFormState[K]) => {
    setForm((current) => ({ ...current, [key]: value }))
  }
  const dirty =
    state != null &&
    (toggleChangeNeeded(duplicate, state.duplicate_cn) || toggleChangeNeeded(logs, state.logs))
  const controlsDisabled = disabled || loading || saving || busyAction !== null || state == null

  function askApply() {
    confirm({
      title: 'Применить настройки OpenVPN?',
      description: (
        <span className="ov-review">
          <strong>{nodeName}</strong>
          <span>Несколько устройств · {duplicate ? 'Вкл' : 'Выкл'}</span>
          <span>Подробные логи · {logs ? 'Вкл' : 'Выкл'}</span>
          <small>Службы OpenVPN перезапустятся. Клиенты переподключатся.</small>
        </span>
      ),
      confirmLabel: 'Применить',
      destructive: true,
      onConfirm: async () => {
        const isCurrent = requests.begin()
        setSaving(true)
        try {
          const updated = await applyOpenVpnTuning(duplicate, logs)
          success('Настройки OpenVPN применены')
          if (isCurrent()) syncFromState(updated, ['toggles'])
          trackHaTask(updated.ha_task_id)
          for (const warning of updated.warnings) notifyError(warning)
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Не удалось применить настройки OpenVPN')
          if (isCurrent()) void load()
        } finally {
          setSaving(false)
        }
      },
    })
  }

  const runAction = useCallback(
    async (label: string, action: () => Promise<OpenVpnTuningState>, doneMessage: string) => {
      const isCurrent = requests.begin()
      setBusyAction(label)
      try {
        const updated = await action()
        success(doneMessage)
        if (isCurrent()) syncFromState(updated, syncFieldsForAction(label))
        trackHaTask(updated.ha_task_id)
        for (const warning of updated.warnings) notifyError(warning)
      } catch (err) {
        notifyError(err instanceof ApiError ? err.message : `Не удалось выполнить: ${label}`)
        if (isCurrent()) void load()
      } finally {
        setBusyAction(null)
      }
    },
    [load, notifyError, requests, success, syncFromState, trackHaTask],
  )

  const askRestore = () => {
    if (!state) return
    const desiredDuplicate = state.duplicate_cn_desired ?? duplicate
    const desiredLogs = state.logs_desired ?? logs
    confirm({
      title: 'Вернуть выбор панели на узел?',
      description:
        'setup.sh или обновление AntiZapret вернули стоковые conf. Панель перепишет их по своему выбору и перезапустит службы OpenVPN — подключённые клиенты переподключатся.',
      confirmLabel: 'Переписать и перезапустить',
      destructive: true,
      onConfirm: () =>
        runAction(
          'restore',
          () => applyOpenVpnTuning(desiredDuplicate, desiredLogs),
          'Выбор панели возвращён на узел',
        ),
    })
  }

  const mtuResult =
    state != null
      ? computeMtuChanges(state, mtuOpenvpn, mtuWireguard)
      : { changes: {} as { openvpn?: number; wireguard?: number }, dirty: false, invalid: false }
  const mtuChanges = mtuResult.changes
  const mtuDirty = mtuResult.dirty
  const mtuInvalid = mtuResult.invalid

  const askMtu = () => {
    if (mtuInvalid) {
      notifyError('MTU: допустимо целое число 1280–1420')
      return
    }
    if (!mtuDirty) return
    if (!state) return
    confirm({
      title: 'Применить MTU?',
      description: (
        <span className="ov-review">
          <strong>{nodeName}</strong>
          {mtuChanges.openvpn != null && (
            <span>
              OpenVPN · {mtuLabel(state?.mtu_openvpn)} → {mtuChanges.openvpn} байт
            </span>
          )}
          {mtuChanges.wireguard != null && (
            <span>
              WireGuard · {mtuLabel(state?.mtu_wireguard)} → {mtuChanges.wireguard} байт
            </span>
          )}
          <small>Перезапустятся только изменённые службы. Клиенты переподключатся.</small>
        </span>
      ),
      confirmLabel: 'Применить',
      destructive: true,
      onConfirm: () => runAction('mtu', () => applyOpenVpnMtu(mtuChanges), 'MTU применён'),
    })
  }

  const askDco = () => {
    confirm({
      title: dco ? 'Включить OpenVPN DCO?' : 'Выключить OpenVPN DCO?',
      description: dco
        ? 'DCO снижает нагрузку на CPU, но работает только с AES-128-GCM, AES-256-GCM и CHACHA20-POLY1305. Клиенты, у которых остались старые CBC-шифры, не подключатся.'
        : 'DCO будет выключен: вернётся обычный режим OpenVPN с CBC-шифрами. Службы OpenVPN перезапустятся, клиенты переподключатся.',
      confirmLabel: dco ? 'Включить DCO' : 'Выключить DCO',
      destructive: true,
      onConfirm: () => runAction('dco', () => applyOpenVpnDco(dco), dco ? 'DCO включён' : 'DCO выключен'),
    })
  }

  const askPatch = () => {
    confirm({
      title: `Патч OpenVPN: вариант ${patchAlgorithm}`,
      description:
        'Скрипт AntiZapret скачает исходники OpenVPN, соберёт их с патчем и перезапустит службы — это несколько минут, и всё это время OpenVPN на узле недоступен. Узел должен иметь доступ в интернет и свободное место. Вкладку не закрывайте: панель ждёт завершения (до 30 минут).',
      confirmLabel: 'Запустить',
      destructive: true,
      confirmPhrase: nodeName ?? undefined,
      confirmPhraseLabel: nodeName ? `Введите имя узла «${nodeName}»` : undefined,
      onConfirm: () =>
        runAction('patch', () => applyOpenVpnPatch(Number(patchAlgorithm)), 'Патч OpenVPN применён'),
    })
  }

  const changedProtocols = Object.fromEntries(
    Object.entries(protocols).filter(([unit, enabled]) => {
      const current = state?.protocols.find((item) => item.unit === unit)?.enabled === true
      return enabled !== current
    }),
  )
  const protocolsDirty = Object.keys(changedProtocols).length > 0

  const askProtocols = () => {
    const list = Object.entries(changedProtocols)
      .map(([unit, enabled]) => `${unit} — ${enabled ? 'включить' : 'выключить'}`)
      .join('; ')
    confirm({
      title: 'Изменить протоколы узла?',
      description: `${list}. Выключение протокола останавливает его службу: клиенты этого протокола отключатся и не смогут подключиться, пока протокол не включат снова. Профили на диске не удаляются.`,
      confirmLabel: 'Применить',
      destructive: true,
      confirmPhrase: nodeName ?? undefined,
      confirmPhraseLabel: nodeName ? `Введите имя узла «${nodeName}»` : undefined,
      onConfirm: () =>
        runAction('protocols', () => applyOpenVpnProtocols(changedProtocols), 'Протоколы обновлены'),
    })
  }

  const mtuLabel = (value: number | 'mixed' | null | undefined) =>
    value === null || value === undefined ? '—' : value === 'mixed' ? 'разнобой' : `${value}`

  const dcoDirty = !!state && dco !== (state.dco === 'on')
  const profileDirty =
    !!state && (duplicate !== (state.duplicate_cn === 'on') || logs !== (state.logs === 'on'))
  const serverDirty = mtuDirty || mtuInvalid || protocolsDirty || dcoDirty
  useEffect(() => onChange?.([profileDirty, serverDirty]), [profileDirty, serverDirty, onChange])
  if (loadError)
    return (
      <section className="ov-card mt-4" role="alert">
        <header>
          <h2>Настройки узла недоступны</h2>
        </header>
        <div className="ov-pad">
          <p>
            {nodeName} · {loadError}
          </p>
        </div>
        <footer>
          <Button onClick={load}>Повторить загрузку</Button>
        </footer>
      </section>
    )
  if (!state) return <p role="status">Загрузка настроек OpenVPN…</p>
  const toggle = (
    label: string,
    hint: string,
    k: 'duplicate' | 'logs' | 'dco',
    checked: boolean,
    locked = false,
  ) => (
    <div className="ov-line">
      <div>
        <strong>{label}</strong>
        <p>{hint}</p>
      </div>
      <Switch
        aria-label={label}
        disabled={controlsDisabled || locked}
        checked={checked}
        onCheckedChange={(v) => setFormField(k, v)}
      />
    </div>
  )
  const patch = state.patch.in_use
    ? 'Используется'
    : state.patch.custom_binary
      ? 'Собран, но не используется'
      : 'Штатная сборка'
  const value = (v?: boolean | null) => (v == null ? 'Нет данных' : v ? 'Вкл' : 'Выкл')
  return (
    <>
      {state.applied
        ?.filter((x) => !x.ok)
        .map((x) => (
          <p role="alert" key={x.unit}>
            {x.unit} · {x.error || 'Не удалось изменить состояние'}
          </p>
        ))}
      {state.warnings.map((x) => (
        <p role="alert" key={x}>
          {x}
        </p>
      ))}
      <div hidden={tab !== 1}>
        <div className="ov-grid">
          <section className="ov-card">
            <header>
              <h2>Профили и журналы</h2>
            </header>
            {toggle(
              'Один профиль на нескольких устройствах',
              'Разрешить одновременные подключения с одним сертификатом.',
              'duplicate',
              duplicate,
            )}
            {toggle(
              'Подробные логи',
              'Записывать события и состояние подключений для диагностики и Buffer Guard.',
              'logs',
              logs,
            )}
            <footer>
              <Button disabled={controlsDisabled || !dirty} onClick={askApply}>
                Применить
              </Button>
              <Button
                variant="outline"
                disabled={!profileDirty || controlsDisabled}
                onClick={() => syncFromState(state, ['toggles'])}
              >
                Сбросить
              </Button>
            </footer>
          </section>
          <section className="ov-card">
            <header>
              <h2>Панель и узел</h2>
              <span className={state.restore_needed ? 'ov-warn' : state.in_sync ? 'ov-ok' : ''}>
                {state.restore_needed ? 'Есть отличия' : state.in_sync ? 'Совпадают' : ''}
              </span>
            </header>
            <div className="ov-diff">
              <div>
                <span>Параметр</span>
                <span>В панели</span>
                <span>На узле</span>
              </div>
              {(['duplicate_cn', 'logs'] as const).map((k, i) => (
                <div key={k}>
                  <strong>{i ? 'Подробные логи' : 'Несколько устройств'}</strong>
                  <span>{value(k === 'logs' ? state.logs_desired : state.duplicate_cn_desired)}</span>
                  <span>
                    <ToggleStateBadge value={state[k]} />
                  </span>
                </div>
              ))}
            </div>
            {state.restore_needed && (
              <p className="ov-note">
                После переустановки настройки на диске могут измениться. Восстановление вернёт значения из
                панели.
              </p>
            )}
            <footer>
              {state.restore_needed && (
                <Button size="sm" disabled={controlsDisabled || profileDirty} onClick={askRestore}>
                  Вернуть выбор панели
                </Button>
              )}
              <Button
                size="sm"
                variant="outline"
                disabled={loading || saving || !!busyAction || profileDirty || serverDirty}
                onClick={load}
              >
                Обновить состояние
              </Button>
            </footer>
          </section>
          <section className="ov-card ov-wide">
            <header>
              <h2>Конфигурация узла</h2>
            </header>
            <div className="ov-facts">
              {[
                ['MTU OpenVPN', mtuLabel(state.mtu_openvpn)],
                ['MTU WireGuard', mtuLabel(state.mtu_wireguard)],
                ['DCO', TOGGLE_HINT[state.dco]],
                ['Обновление списков', value(state.update_timer)],
                ['Патч OpenVPN', patch],
              ].map(([k, v]) => (
                <div key={k}>
                  <p>{k}</p>
                  <strong>{v}</strong>
                </div>
              ))}
            </div>
            <details className="ov-pad">
              <summary>Файлы конфигурации · {state.confs.length}</summary>
              <p>{state.confs.join(' · ')}</p>
            </details>
          </section>
        </div>
      </div>
      <div hidden={tab !== 2}>
        <OpenVpnComparisonPanel key={activeNodeId} id={activeNodeId} disabled={controlsDisabled}
          dirty={serverDirty || profileDirty} reload={load} track={trackHaTask} lock={setSaving} />
        <div className="ov-grid">
          <div className="ov-stack">
            <section className="ov-card">
              <header>
                <h2>Службы узла</h2>
                <span>
                  {state.protocols.filter((x) => x.enabled).length} из {state.protocols.length} включены
                </span>
              </header>
              {state.protocols.map(({ unit, enabled }) => (
                <div key={unit} className="ov-line">
                  <div>
                    <strong>
                      {unit
                        .replace('openvpn-server@', '')
                        .replace('antizapret-', 'AntiZapret · ')
                        .replace('vpn-', 'Полный VPN · ')
                        .replace('udp', 'UDP')
                        .replace('tcp', 'TCP')}
                    </strong>
                    <p>
                      {unit}
                      {enabled == null ? ' · нет данных' : ''}
                    </p>
                  </div>
                  <Switch
                    aria-label={unit}
                    checked={!!protocols[unit]}
                    disabled={controlsDisabled || enabled == null}
                    onCheckedChange={(v) => setFormField('protocols', { ...protocols, [unit]: v })}
                  />
                </div>
              ))}
              <p className="ov-note">
                При отключении службы её клиенты потеряют соединение. Профили сохранятся.
              </p>
              <footer>
                <Button disabled={controlsDisabled || !protocolsDirty} onClick={askProtocols}>
                  Применить службы
                </Button>
              </footer>
            </section>
            <section className="ov-card">
              <header>
                <h2>DCO в конфигурации</h2>
                <ToggleStateBadge value={state.dco} />
              </header>
              {toggle(
                'Обработка трафика в ядре',
                state.dco === 'unknown'
                  ? 'По конфигурации нельзя определить режим DCO. Выберите нужное значение.'
                  : 'Проверьте совместимость клиентских профилей. CBC не поддерживается.',
                'dco',
                dco,
                false,
              )}
              <details className="ov-pad" open={dco}>
                <summary>Совместимость DCO</summary>
                <p>
                  Для DCO нужны AES-128-GCM, AES-256-GCM или CHACHA20-POLY1305. Проверьте драйвер на узле и
                  профили клиентов перед включением.
                </p>
              </details>
              <footer>
                <Button
                  variant="outline"
                  disabled={!toggleChangeNeeded(dco, state.dco) || controlsDisabled}
                  onClick={askDco}
                >
                  Применить DCO
                </Button>
              </footer>
            </section>
          </div>
          <div className="ov-stack">
            <section className="ov-card">
              <header>
                <h2>Размер пакета · MTU</h2>
                <span>1280–1420 байт</span>
              </header>
              <div className="ov-fields">
                {(
                  [
                    ['OpenVPN', 'mtuOpenvpn', mtuOpenvpn],
                    ['WireGuard', 'mtuWireguard', mtuWireguard],
                  ] as const
                ).map(([label, k, v]) => (
                  <label key={k}>
                    {label}
                    <Input
                      type="number"
                      min={1280}
                      max={1420}
                      aria-invalid={mtuInvalid}
                      value={v}
                      disabled={controlsDisabled}
                      inputMode="numeric"
                      onChange={(e) => setFormField(k, e.target.value)}
                    />
                  </label>
                ))}
              </div>
              <p className="ov-note" role={mtuInvalid ? 'alert' : undefined}>
                {mtuInvalid
                  ? 'Введите целое число от 1280 до 1420.'
                  : 'Значения независимы. Изменённые службы перезапустятся.'}
              </p>
              <footer>
                <Button
                  variant="outline"
                  disabled={controlsDisabled || !mtuDirty || mtuInvalid}
                  onClick={askMtu}
                >
                  Применить MTU
                </Button>
              </footer>
            </section>
            <section className="ov-card">
              <header>
                <h2>Патч OpenVPN</h2>
                <span>{patch}</span>
              </header>
              <div className="ov-pad">
                <Select
                  disabled={controlsDisabled}
                  value={patchAlgorithm}
                  onValueChange={(v) => setFormField('patchAlgorithm', v)}
                >
                  <SelectTrigger aria-label="Вариант патча">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {PATCH_OPTIONS.map((o) => (
                      <SelectItem key={o.value} value={o.value}>
                        {o.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p>
                  Во время сборки OpenVPN будет недоступен. На рабочем узле операция может занять до 30 минут.
                </p>
                {state.patch.unit_exec && <p>{state.patch.unit_exec}</p>}
                {state.patch_output && <p>{state.patch_output}</p>}
              </div>
              <footer>
                <Button variant="outline" disabled={controlsDisabled} onClick={askPatch}>
                  {busyAction === 'patch'
                    ? 'Сборка…'
                    : patchAlgorithm === '1'
                      ? 'Снять патч'
                      : 'Запустить сборку'}
                </Button>
              </footer>
            </section>
            <Button
              variant="outline"
              disabled={controlsDisabled || !serverDirty}
              onClick={() =>
                syncFromState(
                  state,
                  ALL_OPENVPN_FORM_SCOPES.filter((x) => x !== 'toggles'),
                )
              }
            >
              Сбросить изменения сервера
            </Button>
          </div>
        </div>
      </div>
      <ConfirmDialogHost dialogProps={dialogProps} />
    </>
  )
}
