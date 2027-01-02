import { useEffect, useState } from 'react'
import { ChevronDown, History, RefreshCw } from 'lucide-react'
import { getMaintenanceHistory, type MaintenanceEvent } from '@/api/client'
import { formatDateTime } from '@/lib/datetime'
import { Button } from '@/components/ui/button'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'
import './vpn-maintenance.css'

const kinds = {
  service: 'Перезапуск службы',
  reboot: 'Перезагрузка ОС',
  run_doall: 'Обновление VPN',
  recreate_profiles: 'Профили клиентов',
}
const states: Record<string, string> = {
  pending: 'Запланировано',
  queued: 'В очереди',
  running: 'Выполняется',
  executing: 'Запускается',
  failed: 'Ошибка',
  executed: 'Команда отправлена',
  completed: 'Завершено',
  cancelled: 'Отменено',
  abandoned: 'Прервано',
  interrupted: 'Прервано',
}

export default function MaintenanceHistory({ revision }: { revision: string }) {
  const [rows, setRows] = useState<MaintenanceEvent[]>([])
  const [error, setError] = useState(false)
  const [version, refresh] = useState(0)
  const [operation, filter] = useState('')
  const [node, target] = useState('')
  const [state, result] = useState('')
  const [all, expand] = useState(false)
  useEffect(() => {
    let active = true
    getMaintenanceHistory()
      .then((data) => {
        if (active) {
          setRows(data)
          setError(false)
        }
      })
      .catch(() => {
        if (active) setError(true)
      })
    return () => {
      active = false
    }
  }, [version, revision])
  useIntervalWhenVisible(() => refresh((n) => n + 1), 15000, {
    enabled: rows.some((r) => ['pending', 'queued', 'executing', 'running'].includes(r.state)),
  })
  const filtered = rows.filter(
    (r) => (!node || r.node === node) && (!operation || r.kind === operation) && (!state || r.state === state),
  )
  const nodes = Array.from(new Set(rows.flatMap((r) => (r.node ? [r.node] : []))))
  return (
    <div className="st vm">
      <section>
        <div className="st-line">
          <h2>
            <History />
            История операций · {filtered.length}
          </h2>
          <Button
            size="icon"
            variant="ghost"
            aria-label="Обновить историю операций"
            onClick={() => refresh((n) => n + 1)}
          >
            <RefreshCw size={16} />
          </Button>
        </div>
        {error && <p role="alert">Не удалось обновить историю.</p>}
        {rows.length > 0 && (
          <div className="flex flex-wrap gap-2">
            <select value={node} aria-label="Узел в истории" onChange={(e) => target(e.target.value)}>
              <option value="">Все узлы</option>
              {nodes.map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
            <select value={operation} aria-label="Операция" onChange={(e) => filter(e.target.value)}>
              <option value="">Все операции</option>
              {Object.entries(kinds).map(([id, title]) => (
                <option key={id} value={id}>
                  {title}
                </option>
              ))}
            </select>
            <select value={state} aria-label="Результат" onChange={(e) => result(e.target.value)}>
              <option value="">Все результаты</option>
              {Array.from(new Set(rows.map((r) => r.state))).map((s) => (
                <option key={s} value={s}>
                  {states[s] ?? s}
                </option>
              ))}
            </select>
            {(node || operation || state) && (
              <Button
                variant="ghost"
                onClick={() => {
                  target('')
                  result('')
                  filter('')
                }}
              >
                Сбросить
              </Button>
            )}
          </div>
        )}
        {!error && !filtered.length && (
          <small>
            {rows.length ? 'Нет подходящих операций' : 'Здесь появятся запуски и результаты операций на узлах.'}
          </small>
        )}
        <div>
          {filtered.slice(0, all ? undefined : 4).map((r) => (
            <details key={r.kind + r.id} className="vm-log">
              <summary className="vm-entry">
                <small>{formatDateTime(r.at)}</small>
                <b>{r.node ?? 'Узел не указан'}</b>
                <div>{kinds[r.kind]}</div>
                <span data-state={r.state === 'completed' ? 'done' : r.state === 'failed' ? 'error' : r.state}>
                  {states[r.state] ?? r.state}
                  <ChevronDown size={14} />
                </span>
              </summary>
              <div className="vm-details">
                <small>Инициатор · {r.actor ?? 'Система'}</small>
                {r.detail && <p>{r.detail}</p>}
                {r.due && <small>Назначено на {formatDateTime(r.due)}</small>}
                {r.finished && <small>Завершено {formatDateTime(r.finished)}</small>}
              </div>
            </details>
          ))}
        </div>
        {filtered.length > 4 && (
          <Button variant="ghost" onClick={() => expand(!all)}>
            {all ? 'Свернуть' : 'Показать все'}
          </Button>
        )}
      </section>
    </div>
  )
}
