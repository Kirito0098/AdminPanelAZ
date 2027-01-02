import { useEffect, useState } from 'react'
import { ApiError, applyOpenVpnSnapshot, getOpenVpnComparison, type OpenVpnComparison, type OpenVpnValues } from '@/api/client'
import { Button } from '@/components/ui/button'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useNotifications } from '@/context/NotificationContext'
import { formatDateTime } from '@/lib/datetime'

const fields = [['mtu_openvpn', 'MTU OpenVPN'], ['mtu_wireguard', 'MTU WireGuard'], ['dco', 'DCO']] as const
const fmt = (v: OpenVpnValues[keyof OpenVpnValues]) =>
  v === 'on' ? 'Вкл' : v === 'off' ? 'Выкл' : v === 'mixed' ? 'Разные' : !v || v === 'unknown' ? '—' : v
const restorable = (v: OpenVpnValues[keyof OpenVpnValues]) =>
  v === 'on' || v === 'off' || (typeof v === 'number' && v >= 1280 && v <= 1420)

export default function OpenVpnComparisonPanel({ id, disabled, dirty, reload, track, lock }: {
  id: number | null
  disabled: boolean
  dirty: boolean
  reload: () => Promise<void>
  track: (task: string) => void
  lock: (busy: boolean) => void
}) {
  const [open, setOpen] = useState(false)
  const [tick, retry] = useState(0)
  const [data, setData] = useState<OpenVpnComparison>()
  const [error, setError] = useState('')
  const { confirm, dialogProps } = useConfirmDialog()
  const { success, error: notify } = useNotifications()
  useEffect(() => {
    if (!open || id == null) return
    let current = true
    setError('')
    setData(undefined)
    void getOpenVpnComparison().then(value => {
      if (!current) return
      if (value.node_id === id) setData(value)
      else setError('Активный узел изменился. Обновите сравнение.')
    }).catch(e => { if (current) setError(e instanceof ApiError ? e.message : 'Не удалось получить состояние узлов') })
    return () => { current = false }
  }, [open, id, tick])

  const primary = data?.current
  const installed = data?.baseline_source === 'install'
  const baselineLabel = installed ? 'При установке' : 'Первое чтение'
  const rows = data ? [
    { name: data.name, values: data.current }, ...data.replicas,
    { name: 'Выбор панели', values: data.desired },
    ...(data.baseline ? [{ name: baselineLabel + ' · ' + formatDateTime(data.baseline_at), values: data.baseline }] : []),
    ...(data.snapshot ? [{ name: 'Снимок · ' + formatDateTime(data.captured_at), values: data.snapshot }] : []),
  ] : []
  const differs = (source: OpenVpnValues | null) => !!source &&
    fields.some(([k]) => restorable(source[k]) && source[k] !== primary?.[k])
  const drift = data?.replicas.some(r => r.values && fields.some(([k]) => r.values?.[k] !== primary?.[k]))
  const unavailable = data?.replicas.some(r => !r.values)
  const locked = disabled || dirty
  const restoreLocked = locked || (data?.auto && unavailable)
  function ask(source: 'snapshot' | 'desired' | 'capture' | 'align' | 'baseline', label: string) {
    if (!data || locked) return
    const target = source === 'align' || source === 'capture' ? data.current : data[source]
    if (!target) return
    const capture = source === 'capture'
    const affected = [
      ...(source === 'align' ? [] : [{ name: data.name, values: data.current }]),
      ...(!capture && data.auto ? data.replicas : []),
    ]
    confirm({
      title: label,
      description: <span className="ov-review">
        {affected.map((r, i) => <span className="block" key={i}>
          <strong>{r.name}</strong>
          {fields.filter(([k]) => restorable(target[k]) && (capture || r.values?.[k] !== target[k])).map(([k, title]) =>
            <span className="block" key={k}>{title} · {!capture && <>{fmt(r.values?.[k])} → </>}{fmt(target[k])}</span>)}
        </span>)}
        {source === 'baseline' && <small>{baselineLabel} · {formatDateTime(data.baseline_at)}. Изменится выбор панели. Ручной снимок сохранится.</small>}
        <small>{capture ? 'Снимок заменит только ручную контрольную точку. Службы продолжат работу.'
          : 'При смене MTU или DCO службы перезапустятся. Клиенты переподключатся.'}</small>
        {!capture && target.dco === 'on' && <small>Перед включением DCO проверьте поддержку модуля и шифров в профилях.</small>}
      </span>,
      confirmLabel: capture ? 'Сохранить снимок' : 'Подтвердить изменения',
      destructive: !capture,
      onConfirm: async () => {
        lock(true)
        try {
          const result = await applyOpenVpnSnapshot(data, source, target)
          result.tasks.forEach(track)
          success(capture ? 'Контрольный снимок сохранён' : result.tasks.length ? 'Запущена синхронизация реплик' : 'Настройки применены')
        } catch (e) {
          notify(e instanceof ApiError ? e.message : 'Не удалось выполнить операцию')
        } finally {
          lock(false)
          retry(n => n + 1)
          if (!capture) await reload()
        }
      },
    })
  }
  return <section className="ov-card ov-wide">
    <details className="ov-compare" open={open} onToggle={e => setOpen(e.currentTarget.open)}>
      <summary><strong>Сравнение и восстановление</strong>
        {open && data && <span className={drift || unavailable || differs(data.desired) || differs(data.baseline) ? 'ov-warn' : 'ov-ok'}>
          {unavailable ? 'Часть узлов недоступна' : drift ? 'Узлы различаются' : differs(data.desired) ? 'Есть отличия от панели' : differs(data.baseline) ? 'Есть отличия от исходных значений' : 'Нет известных отличий'}
        </span>}
      </summary>
      <div className="ov-pad">
        {error ? <p role="alert">{error}</p> : !data ? <p>Проверяем узлы…</p> : <>
          <div className="ov-matrix">
            <div><span>Источник</span>{fields.map(([k, label]) => <span key={k}>{label}</span>)}</div>
            {rows.map(({ name, values }, i) => <div key={i}><strong>{name}</strong>
              {fields.map(([k]) => <span key={k} className={values?.[k] != null && values[k] !== primary?.[k] ? 'ov-warn' : ''}>
                {fmt(values?.[k])}
              </span>)}
            </div>)}
          </div>
          {!installed && <p>{data.baseline
            ? 'Снимка установки нет. Первое чтение — настройки, которые панель увидела впервые, уже после установки.'
            : 'Нет исходных значений для восстановления.'}</p>}
          {data.auto && unavailable && <p>Восстановление требует связи со всеми репликами. Проверьте узлы и обновите сравнение.</p>}
          {dirty && <p>Сначала примените или сбросьте изменения формы.</p>}
          <p>Сохраняются известные значения DCO и MTU в диапазоне 1280–1420. Прочерк означает отсутствие данных.</p>
        </>}
      </div>
      <footer>
        <Button variant="outline" disabled={disabled} onClick={() => retry(n => n + 1)}>Обновить</Button>
        {data && <>
          <Button disabled={restoreLocked || !differs(data.desired)} onClick={() => ask('desired', 'Вернуть настройки панели?')}>Вернуть настройки панели</Button>
          {drift && data.auto && <Button variant="outline" disabled={restoreLocked} onClick={() => ask('align', 'Обновить реплики?')}>Как на основном узле</Button>}
          {data.baseline && <Button variant="outline" disabled={restoreLocked || !differs(data.baseline)}
            onClick={() => ask('baseline', installed ? 'Вернуть настройки установки?' : 'Вернуть значения первого чтения?')}>
            {installed ? 'Вернуть настройки установки' : 'Вернуть первое чтение'}
          </Button>}
          {data.snapshot && <Button variant="outline" disabled={restoreLocked || !differs(data.snapshot)} onClick={() => ask('snapshot', 'Вернуть контрольные значения?')}>Восстановить снимок</Button>}
          <Button variant="outline" disabled={locked || !fields.some(([k]) => restorable(data.current[k]))} onClick={() => ask('capture', 'Сохранить контрольный снимок?')}>Сохранить снимок</Button>
        </>}
      </footer>
    </details>
    <ConfirmDialogHost dialogProps={dialogProps}/>
  </section>
}
