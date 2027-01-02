import { useEffect, useMemo, useState } from 'react'
import { CalendarClock, Save, Server, GitBranch } from 'lucide-react'
import { ApiError, getCidrDbSchedule, updateCidrDbSchedule } from '@/api/client'
import LoadError from '@/components/shared/LoadError'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { useNotifications } from '@/context/NotificationContext'
import { formatDateTime } from '@/lib/datetime'
import { cn } from '@/lib/utils'
import type { CidrDbSchedule } from '@/types'

const INTERVAL_PRESETS = [1, 3, 7, 14] as const

function intervalLabel(days: number): string {
  if (days === 1) return 'Каждый день'
  if (days === 7) return 'раз в неделю'
  if (days === 14) return 'раз в 2 недели'
  return `каждые ${days} дн.`
}

export default function CidrScheduleCard() {
  const { success, error: notifyError } = useNotifications()
  const [schedule, setSchedule] = useState<CidrDbSchedule | null>(null)
  const [draft, setDraft] = useState<CidrDbSchedule | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let cancelled = false
    void (async () => {
      setLoading(true)
      setLoadError(null)
      try {
        const data = await getCidrDbSchedule()
        if (cancelled) return
        setSchedule(data)
        setDraft(data)
      } catch (err) {
        if (!cancelled) {
          const message = err instanceof ApiError ? err.message : 'Не удалось загрузить расписание CIDR'
          setLoadError(message)
          notifyError(message)
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- load on mount and on retry
  }, [reloadKey])

  const dirty = useMemo(() => {
    if (!schedule || !draft) return false
    return (
      schedule.notify !== draft.notify ||
      schedule.retry !== draft.retry ||
      schedule.source !== draft.source ||
      schedule.enabled !== draft.enabled ||
      schedule.refresh_time !== draft.refresh_time ||
      schedule.interval_days !== draft.interval_days
    )
  }, [schedule, draft])

  const patchDraft = (patch: Partial<CidrDbSchedule>) => {
    setDraft((prev) => (prev ? { ...prev, ...patch } : prev))
  }

  const save = async () => {
    if (!draft || (draft.enabled && !draft.refresh_time)) return
    setSaving(true)
    try {
      const updated = await updateCidrDbSchedule({
        enabled: draft.enabled,
        source: draft.source,
        retry: draft.retry,
        notify: draft.notify,
        refresh_time: draft.refresh_time || schedule?.refresh_time,
        interval_days: draft.interval_days,
      })
      setSchedule(updated)
      setDraft(updated)
      success('Расписание автообновления CIDR сохранено')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить расписание')
    } finally {
      setSaving(false)
    }
  }

  if (loading && !draft) {
    return (
      <Card className="overflow-hidden shadow-sm">
        <CardHeader className="pb-3">
          <CardTitle className="flex items-center gap-2 text-base">
            <CalendarClock size={18} />
            Обновление базы провайдеров
          </CardTitle>
          <CardDescription>Загрузка расписания…</CardDescription>
        </CardHeader>
      </Card>
    )
  }

  if (!draft) {
    return (
      <LoadError
        title="Не удалось загрузить расписание автообновления CIDR"
        message={loadError ?? 'Панель не ответила'}
        onRetry={() => setReloadKey((key) => key + 1)}
      />
    )
  }

  return (
    <Card className="overflow-hidden shadow-sm">
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-base">
          <CalendarClock size={18} />
          Обновление базы провайдеров
        </CardTitle>
        <CardDescription>Расписание действует для контроллера. Время указано по UTC.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="rt-settings-grid">
          <div className="rt-settings-fields">
            <div className="rt-plan">
              <CalendarClock size={23} />
              <div>
                <span>{dirty ? 'После сохранения' : 'Текущее расписание'}</span>
                <strong>
                  {draft.enabled
                    ? intervalLabel(draft.interval_days) + ' в ' + (draft.refresh_time || '—') + ' UTC'
                    : 'Только ручная загрузка'}
                </strong>
              </div>
            </div>
            <div
              className={cn(
                'flex items-start justify-between gap-4 rounded-xl border bg-card/50 p-4 transition-colors',
                draft.enabled && 'border-primary/20 bg-primary/5',
              )}
            >
              <div className="min-w-0 space-y-1">
                <Label htmlFor="cidr-auto-refresh" className="cursor-pointer font-medium">
                  Включить автообновление
                </Label>
                <p className="text-xs leading-relaxed text-muted-foreground">
                  Загружать свежие данные по расписанию
                </p>
              </div>
              <Switch
                id="cidr-auto-refresh"
                checked={draft.enabled}
                onCheckedChange={(checked) => patchDraft({ enabled: checked })}
              />
            </div>

            {draft.enabled && (
              <div className="grid gap-4 rounded-xl border bg-muted/20 p-4 md:grid-cols-2">
                <div className="space-y-3">
                  <Label htmlFor="cidr-refresh-time" className="text-xs text-muted-foreground">
                    Время запуска (UTC)
                  </Label>
                  <Input
                    id="cidr-refresh-time"
                    type="time"
                    className="h-9 w-36"
                    value={draft.refresh_time}
                    onChange={(e) => patchDraft({ refresh_time: e.target.value })}
                  />
                  <p className="text-xs text-muted-foreground">Время указано по UTC</p>
                </div>

                <div className="space-y-3">
                  <Label className="text-xs text-muted-foreground">Интервал, дней</Label>
                  <div className="flex flex-wrap gap-2">
                    {INTERVAL_PRESETS.map((d) => (
                      <button
                        key={d}
                        type="button"
                        onClick={() => patchDraft({ interval_days: d })}
                        className={cn(
                          'rounded-lg border px-3 py-1.5 text-sm font-medium transition-all',
                          draft.interval_days === d
                            ? 'border-primary bg-primary/10 text-primary ring-1 ring-primary'
                            : 'hover:border-muted-foreground/30 hover:bg-muted/50',
                        )}
                      >
                        {d} дн.
                      </button>
                    ))}
                  </div>
                  <div className="flex items-center gap-2">
                    <Input
                      id="cidr-interval-days"
                      type="number"
                      min={1}
                      max={90}
                      className="h-9 w-20"
                      value={draft.interval_days}
                      onChange={(e) =>
                        patchDraft({ interval_days: Math.max(1, Math.min(90, Number(e.target.value) || 1)) })
                      }
                    />
                    <span className="text-xs text-muted-foreground">дней между запусками</span>
                  </div>
                </div>
              </div>
            )}
          </div>
          <section className="rt-source">
            <div>
              {draft.source === 'github' ? <GitBranch size={19} /> : <Server size={19} />}
              <strong>Источник обновлений</strong>
            </div>
            <div className="mt-4">
              {(['github', 'server'] as const).map((source) => (
                <Button
                  key={source}
                  size="sm"
                  disabled={saving}
                  variant={(draft.source ?? 'server') === source ? 'default' : 'outline'}
                  aria-pressed={(draft.source ?? 'server') === source}
                  onClick={() => patchDraft({ source })}
                >
                  {source === 'github' ? 'GitHub' : 'Сбор на сервере'}
                </Button>
              ))}
            </div>
            {draft.source === 'github' ? (
              <>
                <p>Панель загрузит готовую базу. Сборка начинается ежедневно в 03:37 UTC.</p>
                {draft.enabled && draft.refresh_time <= '03:37' && (
                  <p role="status" className="!text-primary">
                    К этому времени новый снимок обычно ещё не готов. Выберите более позднее время.
                  </p>
                )}
                {draft.enabled && (
                  <>
                    <div className="rt-retry">
                      <Label htmlFor="rt-retry">Повторить один раз через час при ошибке</Label>
                      <Switch
                        id="rt-retry"
                        checked={Boolean(draft.retry)}
                        onCheckedChange={(retry) => patchDraft({ retry })}
                      />
                    </div>
                    {draft.retry && schedule?.retry_at && (
                      <p>Повторная загрузка · {formatDateTime(schedule.retry_at)}</p>
                    )}
                    <div className="rt-retry">
                      <Label htmlFor="rt-notify">Уведомлять об ошибках загрузки с GitHub</Label>
                      <Switch
                        id="rt-notify"
                        checked={Boolean(draft.notify)}
                        onCheckedChange={(notify) => patchDraft({ notify })}
                      />
                    </div>
                  </>
                )}
              </>
            ) : (
              <p>Панель опросит источники провайдеров на сервере.</p>
            )}
            <p>Сборка и отправка файлов зависят от настроек сервера.</p>
          </section>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-4 text-xs text-muted-foreground">
          <div className="space-y-0.5">
            <p>
              Последний автозапуск:{' '}
              <span className="text-foreground">
                {schedule?.last_run_at ? formatDateTime(schedule.last_run_at) : 'ещё не было'}
              </span>
            </p>
            {draft.enabled && schedule?.next_run_at && (
              <p>
                Следующая проверка:{' '}
                <span className="text-foreground">{formatDateTime(schedule.next_run_at)}</span>
              </p>
            )}
          </div>
          <Button
            disabled={!dirty || saving || (draft.enabled && !draft.refresh_time)}
            onClick={() => void save()}
            className="gap-1.5"
          >
            <Save size={16} />
            {saving ? 'Сохранение…' : 'Сохранить'}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}
