import { useCallback, useEffect, useState } from 'react'
import { Bell, ChevronRight, RefreshCw } from 'lucide-react'
import { Link } from 'react-router-dom'
import { ApiError, getAdminNotifySettings } from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { useNotifications } from '@/context/NotificationContext'

export default function NodeOfflineNotifyCard() {
  const { error: notifyError } = useNotifications()
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [eventEnabled, setEventEnabled] = useState(false)
  const [graceMinutes, setGraceMinutes] = useState(3)
  const [notifyGlobalEnabled, setNotifyGlobalEnabled] = useState(false)
  const [botTokenSet, setBotTokenSet] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await getAdminNotifySettings()
      setEventEnabled(data.events.find((item) => item.key === 'node_offline')?.enabled ?? false)
      setGraceMinutes(Math.max(1, Math.round((data.node_offline_grace_seconds ?? 180) / 60)))
      setNotifyGlobalEnabled(data.notify_enabled)
      setBotTokenSet(data.bot_token_set)
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Не удалось загрузить настройки уведомлений'
      setError(message)
      notifyError(message)
    } finally {
      setLoading(false)
    }
  }, [notifyError])

  useEffect(() => {
    void load()
  }, [load])

  const active = eventEnabled && notifyGlobalEnabled && botTokenSet

  return (
    <Card className="border-border/70">
      <CardContent className="p-4">
        {loading ? (
          <div className="flex justify-center py-4">
            <Spinner />
          </div>
        ) : error ? (
          <SettingsAlert variant="danger" title="Не удалось загрузить настройки уведомлений">
            <div className="space-y-3">
              <p>{error}</p>
              <Button type="button" variant="outline" size="sm" onClick={() => void load()}>
                <RefreshCw size={14} aria-hidden />
                Повторить
              </Button>
            </div>
          </SettingsAlert>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex min-w-0 items-center gap-2.5">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
                  <Bell size={16} />
                </div>
                <div className="min-w-0">
                  <p className="text-sm font-semibold tracking-tight">Telegram: узел недоступен</p>
                  <p className="text-xs text-muted-foreground">
                    Алерт после порога {graceMinutes} мин · настраивается на вкладке Telegram → Уведомления
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2 sm:gap-3">
                <Badge variant={active ? 'success' : 'secondary'}>
                  {active ? 'Включены' : 'Выключены'}
                </Badge>
                <Button variant="outline" size="sm" asChild>
                  <Link to="/telegram?tab=notify">
                    Настроить
                    <ChevronRight size={14} aria-hidden />
                  </Link>
                </Button>
              </div>
            </div>

            {!botTokenSet && (
              <SettingsAlert variant="warning" className="py-2.5">
                Задайте токен бота в разделе Telegram.
              </SettingsAlert>
            )}
            {botTokenSet && !notifyGlobalEnabled && (
              <SettingsAlert variant="warning" className="py-2.5">
                Включите отправку уведомлений администратору в Telegram.
              </SettingsAlert>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
