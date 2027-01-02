import './storage.css'
import { useEffect, useState, type ReactNode } from 'react'
import { Activity, AlertTriangle, Check, Database, History, Lightbulb, RefreshCw, Search, Trash2 } from 'lucide-react'
import { cleanupStorage, getStorageReport, type StorageReport } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import { formatDateTime } from '@/lib/datetime'
import { formatBytes } from '@/lib/trafficFormat'
import type { RetentionSettings } from '@/types'

const operations: Record<string, [string, string]> = {
  storage_cleanup: ['Очистка', 'Ручная очистка'],
  storage_auto: ['Очистка', 'Автоочистка'],
  storage_policy: ['Настройки', 'Сроки и расписание'],
  geoip_schedule: ['GeoIP', 'Расписание GeoIP'],
  geoip_update: ['GeoIP', 'Обновление GeoIP'],
  geoip_check: ['GeoIP', 'Проверка GeoIP'],
}

const titles: Record<string, string> = {
  actions: 'Журнал действий',
  nodes: 'Метрики узлов',
  panel: 'Метрики панели',
  traffic: 'Трафик',
  sessions: 'Сессии VPN',
}
const tabs = ['Обзор', 'Хранение и очистка', 'GeoIP', 'История']
function size(n: number | null | undefined) {
  return n == null ? '—' : formatBytes(n)
}

function Trend({ report }: { report: StorageReport }) {
  const [period, setPeriod] = useState(30)
  const [metric, setMetric] = useState('disk')
  const [category, select] = useState('')
  const [index, setIndex] = useState<number>()
  const groups = report.groups.filter((g) => !category || category === g.key)
  const daily = new Map(report.daily.map((p) => [p.at.slice(0, 10), p]))
  const rows = metric === 'rows'
  const describe = (value: number | null) => value == null ? 'Нет замера' : rows ? value.toLocaleString('ru-RU') : size(value)
  const points = Array.from({ length: period }, (_, i) => {
    const day = new Date(Date.parse(report.at + 'Z') - (period - i - 1) * 86400000).toISOString().slice(0, 10)
    const sample = daily.get(day)
    const disk = i === period - 1 ? report : sample
    let value: number | null = null
    if (rows) value = groups.reduce((s, g) => s + (g.series[day] ?? 0), 0)
    else if (metric === 'disk' && disk?.disk_total && disk.disk_free != null) value = disk.disk_total - disk.disk_free
    else if (metric === 'database') value = disk?.database ?? null
    else if (metric === 'tables' && sample && groups.every((g) => sample.categories[g.key] != null)) {
      value = groups.reduce((sum, g) => sum + sample.categories[g.key], 0)
    }
    return { day, value }
  })
  const values = points.flatMap((p) => p.value == null ? [] : [p.value])
  const min = rows || !values.length ? 0 : Math.min(...values)
  const range = Math.max(1, Math.max(...values) - min)
  const selected = Math.min(index ?? period - 1, period - 1)
  const x = (i: number) => 6 + (588 * i) / (period - 1)
  const y = (v: number) => 142 - (134 * (v - min)) / range
  const line = points.map((p, i) => p.value == null ? '' :
    `${points[i - 1]?.value == null ? 'M' : 'L'}${x(i)},${y(p.value)}`).join(' ')
  return (
    <section className="st-trend">
      <div className="st-line">
        <h2>
          <Activity />
          Динамика данных
        </h2>
        <div className="st-picks">
          {[7, 30, 90].map((n) => (
            <button
              key={n}
              aria-pressed={period === n}
              onClick={() => {
                setPeriod(n)
                setIndex(undefined)
              }}
            >
              {n} дн.
            </button>
          ))}
        </div>
      </div>
      <div className="st-line">
        <select aria-label="Показатель графика" value={metric} onChange={(e) => setMetric(e.target.value)}>
          <option value="disk">Занято на разделе</option>
          <option value="database">Файл базы панели</option>
          <option value="tables">Размер таблиц</option>
          <option value="rows">Записи по дням</option>
        </select>
        {(rows || metric === 'tables') && <select aria-label="Категория данных" value={category} onChange={(e) => select(e.target.value)}>
          <option value="">Все категории</option>
          {report.groups.map((g) => (
            <option key={g.key} value={g.key}>
              {titles[g.key]}
            </option>
          ))}
        </select>}
        <small>{rows ? 'Сохранившиеся записи за день' : 'Объём по дням'} · UTC</small>
      </div>
      <div className="st-line">
        <b>{describe(points[selected].value)}</b>
        <small>{points[selected].day}</small>
      </div>
      <svg
        viewBox="0 0 600 150"
        preserveAspectRatio="none"
        className="st-chart"
        role="slider"
        tabIndex={0}
        aria-label={rows ? 'Записи по дням' : 'Объём по дням'}
        aria-valuenow={selected}
        aria-valuemin={0}
        aria-valuemax={period - 1}
        aria-valuetext={points[selected].day + ' · ' + describe(points[selected].value)}
        onKeyDown={(e) => {
          if (e.key === 'Home' || e.key === 'End') {
            e.preventDefault()
            setIndex(e.key === 'Home' ? 0 : period - 1)
          } else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
            e.preventDefault()
            setIndex(Math.max(0, Math.min(period - 1, selected + (e.key === 'ArrowRight' ? 1 : -1))))
          }
        }}
        onPointerMove={(e) => {
          const bounds = e.currentTarget.getBoundingClientRect()
          setIndex(Math.max(0, Math.round(((e.clientX - bounds.left) / bounds.width) * (period - 1))))
        }}
      >
        {[8, 75, 142].map((h) => <path key={h} d={`M0 ${h}h600`} stroke="currentColor" opacity=".15" />)}
        <path d={line} fill="none" stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke" />
        {points.map((p, i) => p.value != null && (
          <circle key={p.day} cx={x(i)} cy={y(p.value)} r={i === selected ? 5 : 2} fill="currentColor" />
        ))}
        <path d={`M${x(selected)} 0v150`} stroke="currentColor" strokeDasharray="4 4" />
      </svg>
      <div className="st-line">
        <small>{points[0].day}</small>
        <small>Сегодня</small>
      </div>
      {!rows && <small>Дней с замерами: {values.length} из {period}. Пропуски не считаются нулями.</small>}
    </section>
  )
}

export default function StorageDesk({
  policy,
  geo,
  photos,
  dirty,
  locked,
  revision,
  suggest,
}: {
  policy: ReactNode
  geo: ReactNode
  photos: ReactNode
  dirty: boolean
  locked: boolean
  revision: RetentionSettings | null
  suggest: (key: string, days: number) => void
}) {
  const [tab, go] = useState(0)
  const [report, setReport] = useState<StorageReport>()
  const [run, refresh] = useState(0)
  const [message, tell] = useState('')
  const [error, fail] = useState('')
  const [chosen, pick] = useState<string[]>([])
  const [age, setAge] = useState('')
  const override = tab === 1 && age ? Number(age) : undefined
  const [show, open] = useState(false)
  const [busy, setBusy] = useState(false)
  const [term, search] = useState('')
  const [type, filter] = useState('')
  const [status, result] = useState('')
  useEffect(() => {
    let current = true
    setReport(undefined)
    fail('')
    open(false)
    getStorageReport(override)
      .then((data) => {
        if (current) setReport(data)
      })
      .catch(() => {
        if (current) fail('Не удалось получить статистику хранения')
      })
    return () => {
      current = false
    }
  }, [run, revision, override])
  const selected = report?.groups.filter((g) => chosen.includes(g.key) && g.eligible > 0) ?? []
  const count = selected.reduce((s, g) => s + g.eligible, 0)
  const total = report?.groups.reduce((s, g) => s + g.eligible, 0) ?? 0
  const suggestion = report?.groups.filter((g) => g.extra > 0).sort((a, b) => b.extra - a.extra)[0]
  const used = report?.disk_total && report.disk_free != null ? report.disk_total - report.disk_free : null
  const percent = report?.disk_total && used != null ? used * 100 / report.disk_total : null
  const daily = report?.daily[report.daily.length - 1]
  const threshold = revision?.pressure && revision.enabled ? revision.threshold ?? 85 : 85
  const mismatch = (report?.days_override ?? undefined) !== override
  async function cleanup() {
    if (!report || dirty || locked || busy || !count || mismatch) return
    setBusy(true)
    try {
      const result = await cleanupStorage(report.at, Object.fromEntries(selected.map((g) => [g.key, g.eligible])), override)
      const delta = result.database_delta
      tell(`Удалено записей · ${result.removed}. Изменение размера файла БД: ${
        delta == null ? 'нет замера' : (delta > 0 ? '+' : delta < 0 ? '−' : '') + size(Math.abs(delta))}.`)
      pick([])
      setAge('')
    } catch (e) {
      tell(e instanceof Error ? e.message : 'Не удалось очистить данные')
    } finally {
      open(false)
      setBusy(false)
      refresh((v) => v + 1)
    }
  }
  const rows = (report?.history ?? [])
    .map((row) => {
      const action = row.action.replace(/_failed$/, '')
      const [type, title] = operations[action] ?? ['Другое', action]
      return {
        ...row,
        type,
        title,
        actor: row.actor || 'Планировщик',
        result: row.details,
        failed: row.action.endsWith('_failed'),
      }
    })
    .filter(
      (r) =>
        (!type || type === r.type) &&
        (!status || status === (r.failed ? 'error' : 'ok')) &&
        [r.title, r.result, r.actor].join(' ').toLowerCase().includes(term.trim().toLowerCase()),
    )
  return (
    <div className="st">
      <div className="st-line">
        <nav className="st-picks" aria-label="Хранение данных">
          {tabs.map((label, i) => (
            <button
              key={label}
              aria-pressed={tab === i}
              onClick={() => {
                go(i)
                if (i === 3) refresh((v) => v + 1)
              }}
            >
              {label}
              {i === 1 && dirty ? ' •' : ''}
            </button>
          ))}
        </nav>
        <Button variant="ghost" size="icon" aria-label="Обновить статистику" onClick={() => refresh((v) => v + 1)}>
          <RefreshCw size={16} />
        </Button>
      </div>
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}
      {!report && !error && tab !== 2 && <p role="status">Загрузка статистики…</p>}
      {tab === 0 && report && (
        <>
          <section>
            <div className="st-line">
              <h2>
                <Database />
                Диск панели
              </h2>
              <b>{percent == null ? 'Нет замера' : `${percent.toLocaleString('ru-RU', { maximumFractionDigits: 1 })} % занято`}</b>
            </div>
            <div className="st-stats">
              <div><small>Занято из {size(report.disk_total)}</small><strong>{size(used)}</strong></div>
              <div><small>Свободно</small><strong>{size(report.disk_free)}</strong></div>
              <div><small>Файл базы панели</small><strong>{size(report.database)}</strong></div>
              <div><small>До заполнения</small><strong>{report.forecast_days != null
                ? report.forecast_days === 0 ? 'Диск заполнен' : `≈ ${report.forecast_days.toLocaleString('ru-RU')} дн.`
                : report.growth_bytes_per_day == null ? 'Нет прогноза' : 'Нет роста'}</strong></div>
            </div>
            {used != null && report.disk_total != null && <progress
              className="w-full accent-primary"
              aria-label="Занято на диске"
              max={report.disk_total}
              value={used}
            />}
            {percent != null && percent >= threshold && <small className="st-alert">
              Раздел заполнен на {threshold} % или больше. Проверьте также файлы вне панели.
            </small>}
            <small>{report.growth_bytes_per_day == null
              ? 'Для прогноза нужны замеры раздела с интервалом не менее суток.'
              : `За ${report.growth_days} дн. среднее изменение занятого места: ${report.growth_bytes_per_day < 0 ? '−' : ''}${size(Math.round(Math.abs(report.growth_bytes_per_day)))} в сутки.`}
              {' '}Расчёт за последние 30 дней учитывает весь раздел и предполагает прежний темп роста.</small>
          </section>
          <div className="st-grid st-overview">
            <Trend report={report} />
            <aside>
              <section>
                <h2>
                  <Lightbulb />
                  Рекомендации
                </h2>
                <b>{total ? 'Просроченных записей · ' + total : 'Очистка не требуется'}</b>
                <small>Учитываются сохранённые сроки. Удалённые записи освободят место внутри базы.</small>
                {suggestion && <>
                  <small>{titles[suggestion.key]} · с {suggestion.days} до {suggestion.suggested_days} дн.
                    Дополнительно к удалению: {suggestion.extra.toLocaleString('ru-RU')} зап. Эта история станет недоступна.</small>
                  <Button disabled={dirty || locked || !revision} onClick={() => {
                    suggest(suggestion.key, suggestion.suggested_days)
                    go(1)
                  }}>Предпросмотр изменений</Button>
                </>}
                <Button
                  variant="outline"
                  onClick={() => {
                    setAge('')
                    pick(report.groups.map((g) => g.key))
                    go(1)
                  }}
                >
                  Перейти к очистке
                </Button>
              </section>
              <section>
                <h2>Данные панели</h2>
                <small>Записей сейчас · размер таблиц без индексов {daily ? `на ${daily.at.slice(0, 10)} UTC` : 'недоступен'}</small>
                {report.groups.map((g) => (
                  <div key={g.key} className="st-line">
                    <span>{titles[g.key]}</span>
                    <b>{g.total.toLocaleString('ru-RU')} зап. · {size(daily?.categories[g.key])}</b>
                  </div>
                ))}
              </section>
            </aside>
          </div>
        </>
      )}
      {tab === 1 && (
        <div className="st-grid">
          <div className="st-stack">
            {policy}
            {revision?.enabled && report && <small>
              Следующий плановый запуск · {report.next_run ? formatDateTime(report.next_run) : 'уточняется'}.
              {' '}Планировщик применяет изменения в течение минуты.
              {revision.pressure && percent != null && percent >= threshold && ' Порог уже достигнут.'}
            </small>}
          </div>
          <aside>
            <section>
              <h2>
                <Trash2 />
                Очистка вручную
              </h2>
              <label className="grid gap-1">
                Удалить записи старше
                <select disabled={dirty || locked || busy} value={age} onChange={(e) => {
                  setAge(e.target.value)
                  open(false)
                  tell('')
                }}>
                  <option value="">По сохранённым срокам</option>
                  {[1, 7, 14, 30, 60, 90].map((n) => <option key={n} value={n}>{n} дн.</option>)}
                </select>
              </label>
              {report?.groups.map((g) => (
                <label key={g.key} className="st-line">
                  <Checkbox
                    checked={chosen.includes(g.key)}
                    disabled={busy || locked || mismatch || dirty}
                    onCheckedChange={(v) => pick((prev) => (v ? [...prev, g.key] : prev.filter((k) => k !== g.key)))}
                  />
                  <span>
                    {titles[g.key]} · старше {override ?? g.days} дн.
                  </span>
                  <b>{g.eligible} зап.</b>
                </label>
              ))}
              <small>{dirty ? 'Сначала сохраните или отмените изменения.' : 'Разовая очистка не меняет сроки хранения. Активные сессии сохранятся.'}</small>
              {override && selected.some((g) => override < g.days) && <small className="st-alert">
                Разовый срок короче сохранённого. Будет удалена и более свежая история.
              </small>}
              <Button variant="outline" disabled={!count || dirty || busy || locked || mismatch} onClick={() => open(true)}>
                {report ? `Проверить выбор · ${count} зап.` : 'Нет расчёта'}
              </Button>
            </section>
            {photos}
          </aside>
        </div>
      )}
      {tab === 2 && <div className="st-grid st-geo">{geo}</div>}
      {tab === 3 && report && (
        <section>
          <div className="st-line">
            <h2>
              <History />
              История операций · {rows.length}
            </h2>
            {(type || status || term) && (
              <Button
                variant="outline"
                onClick={() => {
                  filter('')
                  result('')
                  search('')
                }}
              >
                Сбросить фильтры
              </Button>
            )}
          </div>
          <div className="st-filters">
            <label>
              Поиск
              <span>
                <Search size={16} />
                <input
                  aria-label="Поиск операций"
                  type="search"
                  placeholder="Действие, причина или автор"
                  value={term}
                  onChange={(e) => search(e.target.value)}
                />
              </span>
            </label>
            <label>
              Тип операции
              <select aria-label="Тип операции" value={type} onChange={(e) => filter(e.target.value)}>
                <option value="">Все операции</option>
                {['Очистка', 'Настройки', 'GeoIP'].map((t) => (
                  <option key={t}>{t}</option>
                ))}
              </select>
            </label>
            <label>
              Результат
              <select aria-label="Результат" value={status} onChange={(e) => result(e.target.value)}>
                <option value="">Все результаты</option>
                <option value="error">Ошибки</option>
                <option value="ok">Успешные</option>
              </select>
            </label>
          </div>
          {!rows.length ? (
            <div className="st-empty" role="status">
              <Search size={20} />
              <b>Операций не найдено</b>
              <small>
                {report.history.length
                  ? 'Измените запрос или сбросьте фильтры.'
                  : 'Здесь появятся операции очистки и обновления GeoIP.'}
              </small>
            </div>
          ) : (
            <div className="st-entry st-labels" aria-hidden="true">
              <span>Дата и время</span>
              <span>Операция</span>
              <span>Инициатор</span>
              <span>Результат</span>
            </div>
          )}
          {rows.map((r) => (
            <div className="st-entry" key={r.id}>
              <small>{formatDateTime(r.at)}</small>
              <div>
                <b>{r.title}</b>
                <small>{r.result}</small>
              </div>
              <span className="st-actor">{r.actor}</span>
              <span className={r.failed ? 'st-error' : 'st-ok'}>
                {r.failed ? (
                  <>
                    <AlertTriangle size={16} />
                    Ошибка
                  </>
                ) : (
                  <>
                    <Check size={16} />
                    Успешно
                  </>
                )}
              </span>
            </div>
          ))}
        </section>
      )}
      <ConfirmDialog
        open={show}
        onOpenChange={open}
        title={`Удалить записи · ${count}?`}
        destructive
        loading={busy}
        description="Сроки автоочистки не изменятся. Восстановить данные можно только из резервной копии. Файл базы может не уменьшиться."
        confirmLabel="Удалить"
        onConfirm={cleanup}
      >
        {selected.map((g) => (
          <div key={g.key}>
            {titles[g.key]} · старше {override ?? g.days} дн. · {g.eligible} зап.
          </div>
        ))}
      </ConfirmDialog>
    </div>
  )
}
