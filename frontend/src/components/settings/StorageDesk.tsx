import './storage.css'
import { useEffect, useState, type ReactNode } from 'react'
import { Activity, AlertTriangle, Check, Database, History, Lightbulb, RefreshCw, Search, Trash2 } from 'lucide-react'
import { cleanupStorage, getStorageReport, type StorageReport } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import { formatDateTime } from '@/lib/datetime'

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
function size(n: number) {
  return (n / 1048576).toLocaleString('ru-RU', { maximumFractionDigits: 2 }) + ' МБ'
}

function Trend({ report }: { report: StorageReport }) {
  const [period, setPeriod] = useState(7)
  const [category, select] = useState('')
  const [index, setIndex] = useState<number>()
  const groups = report.groups.filter((g) => !category || category === g.key)
  const points = Array.from({ length: period }, (_, i) => {
    const day = new Date(Date.parse(report.at + 'Z') - (period - i - 1) * 86400000).toISOString().slice(0, 10)
    return { day, count: groups.reduce((s, g) => s + (g.series[day] ?? 0), 0) }
  })
  const max = Math.max(...points.map((p) => p.count), 1)
  const selected = Math.min(index ?? period - 1, period - 1)
  const line = points.map((p, i) => [(600 * i) / (period - 1), 146 - (140 * p.count) / max].join(',')).join(' ')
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
        <select aria-label="Категория данных" value={category} onChange={(e) => select(e.target.value)}>
          <option value="">Все категории</option>
          {report.groups.map((g) => (
            <option key={g.key} value={g.key}>
              {titles[g.key]}
            </option>
          ))}
        </select>
        <small>Записей за день · UTC</small>
      </div>
      <div className="st-line">
        <b>{points[selected].count.toLocaleString('ru-RU')}</b>
        <small>{points[selected].day}</small>
      </div>
      <svg
        viewBox="0 0 600 150"
        preserveAspectRatio="none"
        className="st-chart"
        role="slider"
        tabIndex={0}
        aria-label="Записи по дням"
        aria-valuenow={selected}
        aria-valuemin={0}
        aria-valuemax={period - 1}
        aria-valuetext={points[selected].day + ' · ' + points[selected].count}
        onKeyDown={(e) => {
          if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
            e.preventDefault()
            setIndex(Math.max(0, Math.min(period - 1, selected + (e.key === 'ArrowRight' ? 1 : -1))))
          }
        }}
        onPointerMove={(e) => {
          const bounds = e.currentTarget.getBoundingClientRect()
          setIndex(Math.max(0, Math.round(((e.clientX - bounds.left) / bounds.width) * (period - 1))))
        }}
      >
        <polygon points={'0,150 ' + line + ' 600,150'} fill="currentColor" opacity=".12" />
        <polyline points={line} fill="none" stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke" />
        <path d={'M' + (600 * selected) / (period - 1) + ' 0v150'} stroke="currentColor" strokeDasharray="4 4" />
      </svg>
      <div className="st-line">
        <small>{points[0].day}</small>
        <small>Сегодня</small>
      </div>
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
}: {
  policy: ReactNode
  geo: ReactNode
  photos: ReactNode
  dirty: boolean
  locked: boolean
  revision: unknown
}) {
  const [tab, go] = useState(0)
  const [report, setReport] = useState<StorageReport>()
  const [run, refresh] = useState(0)
  const [message, tell] = useState('')
  const [error, fail] = useState('')
  const [chosen, pick] = useState<string[]>([])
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
    getStorageReport()
      .then((data) => {
        if (current) setReport(data)
      })
      .catch(() => {
        if (current) fail('Не удалось получить статистику хранения')
      })
    return () => {
      current = false
    }
  }, [run, revision])
  const selected = report?.groups.filter((g) => chosen.includes(g.key) && g.eligible > 0) ?? []
  const count = selected.reduce((s, g) => s + g.eligible, 0)
  const total = report?.groups.reduce((s, g) => s + g.eligible, 0) ?? 0
  async function cleanup() {
    if (!report || dirty || locked || busy || !count) return
    setBusy(true)
    try {
      const result = await cleanupStorage(report.at, Object.fromEntries(selected.map((g) => [g.key, g.eligible])))
      tell('Удалено записей · ' + result.removed)
      pick([])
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
              <b>{size(report.disk_free)} свободно</b>
            </div>
            <progress
              className="w-full accent-primary"
              aria-label="Занято на диске"
              max={report.disk_total}
              value={report.disk_total - report.disk_free}
            />
            <div className="st-line">
              <small>База панели · {report.database == null ? '—' : size(report.database)}</small>
              <small>Всего · {size(report.disk_total)}</small>
            </div>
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
                <Button
                  onClick={() => {
                    pick(report.groups.map((g) => g.key))
                    go(1)
                  }}
                >
                  Перейти к очистке
                </Button>
              </section>
              <section>
                {report.groups.map((g) => (
                  <div key={g.key} className="st-line">
                    <span>{titles[g.key]}</span>
                    <b>{g.total.toLocaleString('ru-RU')}</b>
                  </div>
                ))}
              </section>
            </aside>
          </div>
        </>
      )}
      {tab === 1 && (
        <div className="st-grid">
          <div className="st-stack">{policy}</div>
          <aside>
            <section>
              <h2>
                <Trash2 />
                Очистка вручную
              </h2>
              {report?.groups.map((g) => (
                <label key={g.key} className="st-line">
                  <Checkbox
                    checked={chosen.includes(g.key)}
                    disabled={busy || locked || !g.eligible || dirty}
                    onCheckedChange={(v) => pick((prev) => (v ? [...prev, g.key] : prev.filter((k) => k !== g.key)))}
                  />
                  <span>
                    {titles[g.key]} · старше {g.days} дн.
                  </span>
                  <b>{g.eligible}</b>
                </label>
              ))}
              <small>{dirty ? 'Сначала сохраните сроки.' : 'Активные сессии сохранятся.'}</small>
              <Button variant="outline" disabled={!count || dirty || busy || locked} onClick={() => open(true)}>
                Проверить выбор · {count}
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
        title="Удалить устаревшие записи?"
        destructive
        loading={busy}
        description="Восстановить данные можно только из резервной копии."
        confirmLabel="Удалить"
        onConfirm={cleanup}
      >
        {selected.map((g) => (
          <div key={g.key}>
            {titles[g.key]} · {g.eligible}
          </div>
        ))}
      </ConfirmDialog>
    </div>
  )
}
