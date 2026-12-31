import { useCallback, useEffect, useState } from 'react'
import { Bell, RefreshCw } from 'lucide-react'
import SettingsAlert from '@/components/settings/SettingsAlert'
import './monitoring.css'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { CATEGORY_LABEL } from '@/components/notifications/labels'
import { useNotificationCenter } from '@/context/NotificationCenterContext'
import { useNotifications } from '@/context/NotificationContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import {
  fetchBellNotifyAdmins,
  saveBellNotifyAdmin,
  type BellNotifyAdmin,
  type NotificationCategory,
} from '@/api/notifications'

const CATEGORIES: NotificationCategory[] = ['requests', 'security', 'nodes', 'services', 'tasks']

const CATEGORY_TITLE: Record<NotificationCategory, string> = {
  ...CATEGORY_LABEL,
  nodes: 'Узлы',
}

export default function BellNotifyMatrix() {
  const { success, error: notifyError } = useNotifications()
  const { refetchAll } = useNotificationCenter()
  const readonly = useHaReplicaReadonly()
  const [admins, setAdmins] = useState<BellNotifyAdmin[]>([])
  const [loading, setLoading] = useState(true)
  const [savingId, setSavingId] = useState<number | null>(null)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      setAdmins(await fetchBellNotifyAdmins())
    } catch {
      setError('Не удалось загрузить подписки админов')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const toggle = async (admin: BellNotifyAdmin, key: NotificationCategory, value: boolean) => {
    if (readonly || savingId !== null) return
    const previous = admin.categories
    const next = { ...previous, [key]: value }
    setSavingId(admin.user_id)
    setError('')
    setAdmins((prev) =>
      prev.map((item) => (item.user_id === admin.user_id ? { ...item, categories: next } : item)),
    )
    try {
      const saved = await saveBellNotifyAdmin(admin.user_id, next)
      setAdmins((prev) => prev.map((item) => (item.user_id === saved.user_id ? saved : item)))
      success('Подписка сохранена')
      void refetchAll()
    } catch {
      setAdmins((prev) =>
        prev.map((item) => (item.user_id === admin.user_id ? { ...item, categories: previous } : item)),
      )
      const message = `Не удалось сохранить: ${admin.username}`
      setError(message)
      notifyError(message)
    } finally {
      setSavingId(null)
    }
  }

  const renderSwitch = (admin: BellNotifyAdmin, key: NotificationCategory) => (
    <Switch
      checked={admin.categories[key]}
      disabled={readonly || savingId !== null}
      onCheckedChange={(checked) => void toggle(admin, key, checked)}
      aria-label={`${admin.username}: ${CATEGORY_TITLE[key]}`}
    />
  )

  const empty = CATEGORIES.filter((k) => admins.length && !admins.some((a) => a.categories[k]))
  return (
    <div className="rnotify">
      <section>
        <div className="rnotify-bottom">
          <h2>
            <Bell />
            Получатели в панели
          </h2>
          <Button variant="outline" size="sm" onClick={load} disabled={loading || savingId !== null}>
            <RefreshCw size={14} />
            Обновить
          </Button>
        </div>
        {error && <SettingsAlert variant="danger">{error}</SettingsAlert>}
        {loading ? (
          <p role="status">Загрузка…</p>
        ) : (
          (!error || !!admins.length) && (
            <>
              {' '}
              <small>Выберите категории для колокольчика и ленты. У Telegram свои подписки.</small>
              {!!empty.length && (
                <p role="status" className="rnotify-warn">
                  Нет подписчиков в панели · {empty.map((k) => CATEGORY_TITLE[k]).join(', ')}
                </p>
              )}
              {!admins.length ? (
                <p>Нет администраторов.</p>
              ) : (
                <div className="rnotify-matrix" data-single={admins.length === 1}>
                  <div className="rnotify-mhead">
                    <span>Администратор</span>
                    {CATEGORIES.map((k) => (
                      <span key={k}>{CATEGORY_TITLE[k]}</span>
                    ))}
                  </div>
                  {admins.map((a) => (
                    <div key={a.user_id} className="rnotify-mrow">
                      <div>
                        <b>{a.username}</b>
                        <small>
                          {CATEGORIES.filter((k) => a.categories[k]).length} из {CATEGORIES.length} категорий
                        </small>
                      </div>
                      {CATEGORIES.map((k) => (
                        <label key={k}>
                          <span>{CATEGORY_TITLE[k]}</span>
                          {renderSwitch(a, k)}
                        </label>
                      ))}
                    </div>
                  ))}
                </div>
              )}
              <small role="status">
                {readonly
                  ? 'Резервный узел · только просмотр'
                  : savingId !== null
                    ? 'Сохранение…'
                    : 'Изменения сохраняются сразу.'}
              </small>
            </>
          )
        )}
      </section>
    </div>
  )
}
