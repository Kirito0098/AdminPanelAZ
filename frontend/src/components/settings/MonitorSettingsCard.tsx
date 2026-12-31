import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Activity, Cpu, MemoryStick, Clock } from 'lucide-react'
import { ApiError, getMonitorSettings, updateMonitorSettings } from '@/api/client'
import SettingsAlert from './SettingsAlert'
import Spinner from '@/components/ui/Spinner'
import { Button } from '@/components/ui/button'
import { useNotifications } from '@/context/NotificationContext'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import type { MonitorSettings } from '@/types'
const fields = [
  ['cpu_threshold', 'Процессор (CPU)', 1, 100, [70, 80, 90, 95], Cpu],
  ['ram_threshold', 'Память (RAM)', 1, 100, [70, 80, 90, 95], MemoryStick],
  ['interval_seconds', 'Как часто проверять, сек', 10, 3600, [30, 60, 120, 300], null],
  ['sustained_seconds', 'Длительность превышения, сек', 0, 3600, [0, 60, 180, 300, 600], null],
  ['cooldown_minutes', 'Пауза повтора, мин', 1, 1440, [15, 30, 60, 120], null],
] as const
const dur = (n: number) => (n === 0 ? 'Сразу' : n % 60 === 0 ? n / 60 + ' мин' : n + ' с')
const valid = (v: string | number, min: number, max: number) =>
  String(v).trim() !== '' && Number.isInteger(+v) && +v >= min && +v <= max
export default function MonitorSettingsCard({
  readonly = false,
  children,
}: {
  readonly?: boolean
  children?: ReactNode
}) {
  const { success, error: notifyError } = useNotifications()
  const [saved, save] = useState<MonitorSettings | null>(null)
  const [draft, set] = useState<Record<keyof MonitorSettings, string | number> | null>(null)
  const [error, fail] = useState('')
  const [busy, wait] = useState(false)
  const load = useCallback(() => {
    fail('')
    getMonitorSettings()
      .then((x) => {
        save(x)
        set(x)
      })
      .catch((e) => fail(e instanceof ApiError ? e.message : 'Не удалось загрузить пороги нагрузки'))
  }, [])
  useEffect(load, [load])
  const dirty = !!draft && !!saved && fields.some(([k]) => String(draft[k]) !== String(saved[k]))
  useUnsavedGuard(dirty)
  if (!draft || !saved)
    return error ? (
      <SettingsAlert variant="danger">
        <p>{error}</p>
        <Button variant="outline" onClick={load}>
          Повторить
        </Button>
      </SettingsAlert>
    ) : (
      <Spinner label="Загрузка настроек мониторинга…" className="py-12" />
    )
  const invalid = fields.find(([k, , min, max]) => !valid(draft[k], min, max))
  async function submit() {
    if (!draft || invalid || readonly || busy || !dirty) return
    wait(true)
    try {
      const res = await updateMonitorSettings(Object.fromEntries(fields.map(([k]) => [k, +draft[k]])))
      save(res)
      set(res)
      success('Настройки мониторинга сохранены')
    } catch (e) {
      notifyError(e instanceof ApiError ? e.message : 'Не удалось сохранить пороги')
    } finally {
      wait(false)
    }
  }
  return (
    <div className="rnotify">
      {readonly && <p>Резервный узел · только просмотр</p>}
      <div className="rnotify-grid">
        <section>
          <h2>
            <Activity />
            Пороги нагрузки
          </h2>
          <small>Панель и VPN-узлы · достаточно превышения одного порога.</small>
          <fieldset disabled={busy || readonly} className="rnotify-fields">
            {fields.map(([k, label, min, max, options, Icon]) => {
              const unit = Icon ? '%' : k === 'cooldown_minutes' ? 'мин' : 'с'
              const patch = (value: string | number) => set({ ...draft, [k]: value })
              return (
                <div className={Icon ? 'rnotify-meter' : 'rnotify-time'} key={k}>
                  <label htmlFor={'rnotify-' + k}>
                    {Icon && <Icon size={16} />}
                    {label}
                  </label>
                  <div className="rnotify-number">
                    <input
                      id={'rnotify-' + k}
                      type="number"
                      min={min}
                      max={max}
                      value={draft[k]}
                      onChange={(e) => patch(e.target.value)}
                      aria-invalid={!valid(draft[k], min, max)}
                    />
                    {unit}
                  </div>
                  {Icon && (
                    <input
                      type="range"
                      min={min}
                      max={max}
                      value={+draft[k]}
                      aria-label={label + ' в процентах'}
                      onChange={(e) => patch(+e.target.value)}
                    />
                  )}
                  <fieldset aria-label={'Пресеты: ' + label} className="rnotify-options">
                    {options.map((n) => (
                      <button
                        key={n}
                        aria-pressed={+draft[k] === n && draft[k] !== ''}
                        onClick={() => patch(n)}
                      >
                        {unit === 'с' ? dur(n) : n + (unit === 'мин' ? ' мин' : unit)}
                      </button>
                    ))}
                  </fieldset>
                </div>
              )
            })}
          </fieldset>
          <div className="rnotify-bottom">
            <small role="status">
              {invalid
                ? invalid[1] + ' · от ' + invalid[2] + ' до ' + invalid[3]
                : dirty
                  ? 'Есть несохранённые изменения'
                  : 'Пороги сохраняются отдельно от правил.'}
            </small>
            {dirty && (
              <Button
                variant="outline"
                disabled={busy}
                onClick={() => {
                  set(saved)
                }}
              >
                Отменить
              </Button>
            )}
            <Button disabled={!dirty || !!invalid || busy || readonly} onClick={submit}>
              Сохранить
            </Button>
          </div>
        </section>
        <div className="rnotify-side">
          <section>
            <h2>
              <Clock />
              Когда сработает правило
            </h2>
            {invalid ? (
              <small>Проверьте значения порогов.</small>
            ) : (
              <div className="rnotify-flow">
                <div>
                  <b>
                    CPU ≥ {draft.cpu_threshold}% или RAM ≥ {draft.ram_threshold}%
                  </b>
                  <small>Интервал проверки · {dur(+draft.interval_seconds)}</small>
                </div>
                <div>
                  <b>
                    {+draft.sustained_seconds
                      ? 'Превышение в течение ' + dur(+draft.sustained_seconds)
                      : 'При первой проверке'}
                  </b>
                  <small>Повтор не раньше чем через {draft.cooldown_minutes} мин</small>
                </div>
              </div>
            )}
            {dirty && <small>Предпросмотр черновика</small>}
          </section>
          {children}
        </div>
      </div>
    </div>
  )
}
