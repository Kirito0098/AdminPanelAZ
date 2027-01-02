import { useEffect, useState } from 'react'
import { History } from 'lucide-react'
import { getActionLogs } from '@/api/client'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { formatDateTime } from '@/lib/datetime'
import type { ActionLogEntry } from '@/types'

const labels: Record<string, string> = {
  system_update_queued: 'Обновление запрошено',
  system_rebuild_queued: 'Переустановка запрошена',
  system_restart: 'Перезапуск запрошен',
  server_config_queued: 'Настройка сервера запрошена',
  server_config_done: 'Настройка сервера завершена',
}

export default function ServiceHistory({ revision }: { revision: boolean }) {
  const { isEnabled } = useFeatureModules()
  const enabled = isEnabled('action_logs')
  const [history, setHistory] = useState<ActionLogEntry[] | null>()
  useEffect(() => {
    if (!enabled) return
    let current = true
    getActionLogs(200)
      .then((rows) => {
        if (current)
          setHistory(rows.filter((row) => Object.prototype.hasOwnProperty.call(labels, row.action)).slice(0, 8))
      })
      .catch(() => {
        if (current) setHistory(null)
      })
    return () => {
      current = false
    }
  }, [enabled, revision])
  if (!enabled) return null
  return (
    <section>
      <div className="st-line">
        <h2>
          <History />
          История операций
        </h2>
        <small>До 8 из последних 200 действий панели</small>
      </div>
      {history === undefined ? (
        <small>Загрузка…</small>
      ) : history === null ? (
        <small>Журнал недоступен</small>
      ) : !history.length ? (
        <small>Записей пока нет</small>
      ) : (
        history.map((entry) => (
          <div className="st-divider sv-event" key={entry.id}>
            <small>{formatDateTime(entry.created_at)}</small>
            <b>{labels[entry.action]}</b>
            <small>
              {entry.username} · {entry.details || '—'}
            </small>
          </div>
        ))
      )}
    </section>
  )
}
