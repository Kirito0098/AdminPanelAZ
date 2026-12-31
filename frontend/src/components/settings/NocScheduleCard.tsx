import { useEffect, useState } from 'react'
import { CalendarClock } from 'lucide-react'
import { ApiError, updateSettings } from '@/api/client'

import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useAuth } from '@/context/AuthContext'
import { useNotifications } from '@/context/NotificationContext'
import { useTimezone } from '@/context/TimezoneContext'

const DEFAULT_DAILY = '11:00'
const DEFAULT_WEEKLY_DOW = '1'
const DEFAULT_WEEKLY_TIME = '12:00'

const DOW_OPTIONS = [
  { v: '1', l: 'Понедельник' },
  { v: '2', l: 'Вторник' },
  { v: '3', l: 'Среда' },
  { v: '4', l: 'Четверг' },
  { v: '5', l: 'Пятница' },
  { v: '6', l: 'Суббота' },
  { v: '0', l: 'Воскресенье' },
] as const

function orDefault(value: string | null | undefined, fallback: string): string {
  const trimmed = (value ?? '').trim()
  return trimmed || fallback
}

export default function NocScheduleCard() {
  const { user, refreshUser } = useAuth()
  const { timeZone, effectiveTimeZone } = useTimezone()
  const { success, warning, error: notifyError } = useNotifications()

  const [dailyTime, setDailyTime] = useState(DEFAULT_DAILY)
  const [weeklyDow, setWeeklyDow] = useState(DEFAULT_WEEKLY_DOW)
  const [weeklyTime, setWeeklyTime] = useState(DEFAULT_WEEKLY_TIME)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!user || user.role !== 'admin') return
    setDailyTime(orDefault(user.noc_daily_time, DEFAULT_DAILY))
    setWeeklyDow(orDefault(user.noc_weekly_dow, DEFAULT_WEEKLY_DOW))
    setWeeklyTime(orDefault(user.noc_weekly_time, DEFAULT_WEEKLY_TIME))
  }, [user])

  if (!user || user.role !== 'admin') return null

  const timezoneUnset = !timeZone.trim()

  const userDaily = orDefault(user.noc_daily_time, DEFAULT_DAILY)
  const userDow = orDefault(user.noc_weekly_dow, DEFAULT_WEEKLY_DOW)
  const userWeekly = orDefault(user.noc_weekly_time, DEFAULT_WEEKLY_TIME)

  const saveField = async (
    patch: {
      noc_daily_time?: string
      noc_weekly_dow?: string
      noc_weekly_time?: string
    },
    rollback: { daily?: string; dow?: string; weekly?: string },
  ) => {
    setSaving(true)
    try {
      await updateSettings(patch)
    } catch (err) {
      if (rollback.daily !== undefined) setDailyTime(rollback.daily)
      if (rollback.dow !== undefined) setWeeklyDow(rollback.dow)
      if (rollback.weekly !== undefined) setWeeklyTime(rollback.weekly)
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить расписание')
      setSaving(false)
      return
    }
    success('Расписание NOC сохранено')
    try {
      await refreshUser()
    } catch {
      warning('Расписание сохранено, но профиль не обновился — обновите страницу')
    }
    setSaving(false)
  }

  const commitDaily = () => {
    if (dailyTime === userDaily) return
    void saveField({ noc_daily_time: dailyTime }, { daily: userDaily })
  }

  const handleWeeklyDowChange = (value: string) => {
    setWeeklyDow(value)
    void saveField({ noc_weekly_dow: value, noc_weekly_time: weeklyTime }, { dow: userDow, weekly: userWeekly })
  }

  const commitWeeklyTime = () => {
    if (weeklyTime === userWeekly) return
    void saveField({ noc_weekly_dow: userDow, noc_weekly_time: weeklyTime }, { dow: userDow, weekly: userWeekly })
  }

  return (
    <section>
      <header>
        <CalendarClock size={17} />
        <h2>Сводки NOC</h2>
        <small>{effectiveTimeZone}</small>
      </header>
      <div className="pf-body">
        <div className="pf-fields">
          {timezoneUnset ? (
            <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-100">
              Часовой пояс профиля не задан (сейчас {effectiveTimeZone}). Укажите пояс в блоке «Часовой пояс» выше —
              иначе сводки могут приходить не в ожидаемое локальное время.
            </div>
          ) : null}

          <div className="grid gap-3 pf-schedule">
            <div className="space-y-2">
              <Label htmlFor="noc-daily-time">Ежедневно</Label>
              <Input
                id="noc-daily-time"
                type="time"
                value={dailyTime}
                disabled={saving}
                onChange={(e) => setDailyTime(e.target.value)}
                onBlur={commitDaily}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="noc-weekly-dow">День недели</Label>
              <Select value={weeklyDow} onValueChange={handleWeeklyDowChange} disabled={saving}>
                <SelectTrigger id="noc-weekly-dow">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {DOW_OPTIONS.map((opt) => (
                    <SelectItem key={opt.v} value={opt.v}>
                      {opt.l}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label htmlFor="noc-weekly-time">Еженедельно</Label>
              <Input
                id="noc-weekly-time"
                type="time"
                value={weeklyTime}
                disabled={saving}
                onChange={(e) => setWeeklyTime(e.target.value)}
                onBlur={commitWeeklyTime}
              />
            </div>
          </div>

          <p className="text-xs text-muted-foreground">
            Пока значения не сохранены, действует системное расписание. Ежедневное время сохраняется отдельно.
            Персональное еженедельное включается при изменении дня или времени недели (сохраняются оба поля сразу).
          </p>
        </div>
      </div>
    </section>
  )
}
