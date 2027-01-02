import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { Bell, Bot, CheckCircle2, ChevronDown, Copy, Gauge, Loader2, Send, User } from 'lucide-react'
import { ApiError } from '@/api/client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import '../styles/conversation.css'
import {
  applyGroupToggle,
  enabledCount,
  isIndeterminate,
  shouldShowGroupToggle,
} from '@/components/telegram/notifyGroups'
import { LABEL_AUTH_MAX_AGE, LABEL_BOT_USERNAME, LABEL_CHAT_ID, LABEL_TELEGRAM_ID } from '@/lib/uiLabels'
import { copyText } from '@/lib/clipboard'
import { cn } from '@/lib/utils'
import MiniLimitsForm from '@/tg-mini/components/MiniLimitsForm'
import MiniPageHeader from '@/tg-mini/components/MiniPageHeader'
import MiniSettingToggle from '@/tg-mini/components/MiniSettingToggle'
import {
  getTgAdminNotify,
  getTgTelegramSettings,
  testTgAdminNotify,
  testTgTelegram,
  updateTgAdminNotify,
  updateTgTelegramSettings,
} from '@/tg-mini/api'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import { miniRoleLabel } from '@/tg-mini/lib/settingsMini'
import type {
  AdminNotifyEventItem,
  AdminNotifyGroupInfo,
  AdminNotifySettings,
  TelegramSettings,
} from '@/types'

type Feedback = { tone: 'success' | 'error' | 'info'; text: string }

function SettingsSkeleton() {
  return (
    <div className="tg-mini-dashboard space-y-4" aria-busy="true" aria-label="Загрузка настроек">
      <div className="tg-mini-skeleton" style={{ height: '2.5rem' }} />
      <div className="tg-mini-skeleton tg-mini-skeleton-summary" />
      <div className="tg-mini-cards">
        <div className="tg-mini-skeleton tg-mini-skeleton-card" />
        <div className="tg-mini-skeleton tg-mini-skeleton-card" />
      </div>
      <div className="tg-mini-skeleton tg-mini-skeleton-section" />
      <div className="tg-mini-skeleton tg-mini-skeleton-section" />
    </div>
  )
}

function SectionTitle({ icon: Icon, children }: { icon: typeof User; children: ReactNode }) {
  return (
    <div className="flex items-center gap-2">
      <div className="text-primary">
        <Icon size={15} aria-hidden />
      </div>
      <p className="text-sm font-semibold">{children}</p>
    </div>
  )
}

function FeedbackBanner({ feedback }: { feedback: Feedback }) {
  return (
    <div
      className={cn(
        'tg-mini-feedback',
        feedback.tone === 'success' && 'is-success',
        feedback.tone === 'error' && 'is-error',
        feedback.tone === 'info' && 'is-info',
      )}
      role="status"
    >
      {feedback.tone === 'success' ? (
        <CheckCircle2 size={18} className="shrink-0" aria-hidden />
      ) : (
        <Bell size={18} className="shrink-0 opacity-70" aria-hidden />
      )}
      <p className="text-sm leading-snug">{feedback.text}</p>
    </div>
  )
}

function CopyableValue({ value, label }: { value: string; label: string }) {
  const [hint, setHint] = useState<string | null>(null)

  const copy = async () => {
    try {
      if (!(await copyText(value))) throw new Error('copy')
      window.Telegram?.WebApp.HapticFeedback?.notificationOccurred('success')
      setHint('Скопировано')
      window.setTimeout(() => setHint(null), 1600)
    } catch {
      setHint('Ошибка')
      window.setTimeout(() => setHint(null), 1600)
    }
  }

  return (
    <button
      type="button"
      className="tg-mini-copy-ip tg-mini-copy-ip--inline"
      onClick={() => void copy()}
      title={`Скопировать ${label}`}
    >
      <span className="mono truncate">{value}</span>
      <Copy size={13} className="shrink-0 opacity-60" aria-hidden />
      {hint && <span className="tg-mini-copy-hint">{hint}</span>}
    </button>
  )
}

function MiniNotifyGroupsAccordion({
  groups,
  events,
  eventToggles,
  onToggleEvent,
  onToggleGroup,
}: {
  groups: AdminNotifyGroupInfo[]
  events: AdminNotifyEventItem[]
  eventToggles: Record<string, boolean>
  onToggleEvent: (key: string, checked: boolean) => void
  onToggleGroup: (keys: string[], checked: boolean) => void
}) {
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({})
  const eventsByKey: Record<string, AdminNotifyEventItem> = {}
  for (const event of events) eventsByKey[event.key] = event

  // Single group (non-admin `my_reminders`) or legacy payload without
  // groups: flat list, no group-level switch — render unchanged.
  if (!shouldShowGroupToggle(groups.length)) {
    return (
      <>
        {events.map((event) => (
          <MiniSettingToggle
            key={event.key}
            label={event.label}
            checked={Boolean(eventToggles[event.key])}
            onCheckedChange={(checked) => onToggleEvent(event.key, checked)}
          />
        ))}
      </>
    )
  }

  return (
    <div className="space-y-2">
      {groups.map((group) => {
        const visibleKeys = group.keys.filter((key) => eventsByKey[key])
        const on = enabledCount(visibleKeys, eventToggles)
        const total = visibleKeys.length
        const allOn = total > 0 && on === total
        const indeterminate = isIndeterminate(visibleKeys, eventToggles)
        const isCollapsed = collapsed[group.group] !== false
        return (
          <div key={group.group} className="rounded-lg border">
            <div className="flex items-center gap-2 px-3 py-1">
              <button
                type="button"
                aria-expanded={!isCollapsed}
                aria-label={`${group.title}: включено ${on} из ${total}`}
                onClick={() => setCollapsed((prev) => ({ ...prev, [group.group]: !isCollapsed }))}
                className="flex min-h-11 min-w-0 flex-1 cursor-pointer items-center gap-2 text-left hover:opacity-90"
              >
                <span aria-hidden className="shrink-0">
                  {group.icon}
                </span>
                <span className="min-w-0 flex-1 text-sm font-medium">{group.title}</span>
                <span className="shrink-0 text-xs text-muted-foreground">
                  {on}/{total}
                </span>
                <ChevronDown
                  size={16}
                  aria-hidden
                  className={cn(
                    'shrink-0 text-muted-foreground transition-transform',
                    !isCollapsed && 'rotate-180',
                  )}
                />
              </button>
              <Switch
                checked={allOn}
                aria-checked={indeterminate ? 'mixed' : allOn}
                aria-label={`${group.title}: все события группы`}
                data-indeterminate={indeterminate || undefined}
                onCheckedChange={(next) => onToggleGroup(visibleKeys, next)}
                className={cn(indeterminate && 'bg-primary/50')}
              />
            </div>
            {!isCollapsed && (
              <div className="space-y-1 border-t p-1">
                {visibleKeys.map((key) => {
                  const event = eventsByKey[key]
                  return (
                    <MiniSettingToggle
                      key={key}
                      label={event.label}
                      checked={Boolean(eventToggles[key])}
                      onCheckedChange={(checked) => onToggleEvent(key, checked)}
                    />
                  )
                })}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

export default function Settings() {
  const { settings, isAdmin } = useTgAuth()
  const [notify, setNotify] = useState<AdminNotifySettings | null>(null)
  const [telegram, setTelegram] = useState<TelegramSettings | null>(null)
  const [eventToggles, setEventToggles] = useState<Record<string, boolean>>({})
  const [botToken, setBotToken] = useState('')
  const [botUsername, setBotUsername] = useState('')
  const [authMaxAge, setAuthMaxAge] = useState('300')
  const [chatId, setChatId] = useState('')
  const [notifyEnabled, setNotifyEnabled] = useState(false)
  const [notifyOnBackup, setNotifyOnBackup] = useState(false)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [savingNotify, setSavingNotify] = useState(false)
  const [testingNotify, setTestingNotify] = useState(false)
  const [savingTelegram, setSavingTelegram] = useState(false)
  const [testingTelegram, setTestingTelegram] = useState(false)
  const [section, setSection] = useState<'events' | 'bot' | 'limits'>('events')
  const [eventsFeedback, setEventsFeedback] = useState<Feedback | null>(null)
  const [botFeedback, setBotFeedback] = useState<Feedback | null>(null)
  const [limitsFeedback, setLimitsFeedback] = useState<Feedback | null>(null)
  const [error, setError] = useState<string | null>(null)

  const applyNotify = (data: AdminNotifySettings) => {
    setNotify(data)
    setEventToggles(Object.fromEntries(data.events.map((event) => [event.key, event.enabled])))
  }

  const applyTelegram = (data: TelegramSettings) => {
    setTelegram(data)
    setBotUsername(data.bot_username)
    setAuthMaxAge(String(data.auth_max_age_seconds || 300))
    setChatId(data.chat_id)
    setNotifyEnabled(data.notify_enabled)
    setNotifyOnBackup(data.notify_on_backup)
  }

  const load = useCallback(
    async (options?: { silent?: boolean }) => {
      const silent = options?.silent ?? false
      if (silent) {
        setRefreshing(true)
      } else {
        setLoading(true)
      }
      setError(null)
      try {
        const notifyPromise = getTgAdminNotify()
        const telegramPromise = isAdmin ? getTgTelegramSettings() : Promise.resolve(null)
        const [notifyData, telegramData] = await Promise.all([notifyPromise, telegramPromise])
        applyNotify(notifyData)
        if (telegramData) applyTelegram(telegramData)
      } catch (err) {
        setError(err instanceof ApiError ? err.message : 'Ошибка загрузки')
      } finally {
        setLoading(false)
        setRefreshing(false)
      }
    },
    [isAdmin],
  )

  useEffect(() => {
    void load()
  }, [load])

  const handleSaveNotify = async (e: FormEvent) => {
    e.preventDefault()
    setSavingNotify(true)
    setEventsFeedback(null)
    try {
      const updated = await updateTgAdminNotify({ events: eventToggles })
      applyNotify(updated)
      window.Telegram?.WebApp.HapticFeedback?.notificationOccurred('success')
      setEventsFeedback({ tone: 'success', text: 'Настройки уведомлений сохранены' })
    } catch (err) {
      setEventsFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Ошибка сохранения',
      })
    } finally {
      setSavingNotify(false)
    }
  }

  const handleTestNotify = async () => {
    setTestingNotify(true)
    setEventsFeedback(null)
    try {
      const result = await testTgAdminNotify()
      window.Telegram?.WebApp.HapticFeedback?.notificationOccurred('success')
      setEventsFeedback({ tone: 'success', text: result.message })
    } catch (err) {
      setEventsFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Ошибка теста',
      })
    } finally {
      setTestingNotify(false)
    }
  }

  const handleSaveTelegram = async (e: FormEvent) => {
    e.preventDefault()
    setSavingTelegram(true)
    setBotFeedback(null)
    try {
      const maxAge = Number.parseInt(authMaxAge, 10)
      const updated = await updateTgTelegramSettings({
        bot_token: botToken || undefined,
        bot_username: botUsername.trim() || undefined,
        auth_max_age_seconds: Number.isFinite(maxAge) ? maxAge : undefined,
        chat_id: chatId,
        notify_enabled: notifyEnabled,
        notify_on_backup: notifyOnBackup,
      })
      applyTelegram(updated)
      setBotToken('')
      if (updated.webhook_error) {
        setBotFeedback({ tone: 'error', text: updated.webhook_error })
      } else {
        window.Telegram?.WebApp.HapticFeedback?.notificationOccurred('success')
        setBotFeedback({ tone: 'success', text: 'Настройки Telegram сохранены' })
      }
    } catch (err) {
      setBotFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Ошибка сохранения',
      })
    } finally {
      setSavingTelegram(false)
    }
  }

  const handleTestTelegram = async () => {
    setTestingTelegram(true)
    setBotFeedback(null)
    try {
      const result = await testTgTelegram()
      window.Telegram?.WebApp.HapticFeedback?.notificationOccurred('success')
      setBotFeedback({ tone: 'success', text: result.message })
    } catch (err) {
      setBotFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Ошибка теста бота',
      })
    } finally {
      setTestingTelegram(false)
    }
  }

  if (loading) {
    return <SettingsSkeleton />
  }

  const themeLabel = settings?.theme === 'dark' ? 'тёмная' : 'светлая'

  const eventsDirty = !!notify?.events.some((event) => eventToggles[event.key] !== event.enabled)
  const botDirty =
    !!telegram &&
    !!(
      botToken ||
      botUsername !== telegram.bot_username ||
      authMaxAge !== String(telegram.auth_max_age_seconds || 300) ||
      chatId !== telegram.chat_id ||
      notifyEnabled !== telegram.notify_enabled ||
      notifyOnBackup !== telegram.notify_on_backup
    )
  const busy = savingNotify || testingNotify || savingTelegram || testingTelegram || refreshing
  const labels = { events: 'Уведомления', bot: 'Бот', limits: 'Лимиты' }
  const refresh = () => {
    if (busy) return
    if (
      (eventsDirty || botDirty) &&
      !window.confirm('Сбросить изменения уведомлений и бота и загрузить настройки заново?')
    )
      return
    setBotToken('')
    setEventsFeedback(null)
    setBotFeedback(null)
    void load({ silent: true })
  }
  return (
    <div className="tg-mini-dashboard space-y-3">
      <MiniPageHeader title={isAdmin ? "Настройки" : "Профиль"} onRefresh={refresh} refreshing={refreshing} />
      {error && (
        <div className="tg-mini-inline-alert" role="alert">
          {error}
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="mt-2"
            onClick={refresh}
            disabled={busy}
          >
            Повторить
          </Button>
        </div>
      )}
      <Card>
        <CardContent className="space-y-3 p-4">
          <div className="flex items-center gap-3">
            <span className="mini-initials" aria-hidden>
              {settings?.username?.slice(0, 2).toUpperCase() || <User size={18} />}
            </span>
            <div className="min-w-0 flex-1">
              <h3 className="truncate text-base font-semibold">{settings?.username ?? '—'}</h3>
              <p className="text-xs text-muted-foreground">
                {miniRoleLabel(settings?.role)}{settings?.theme && <> · Тема панели — {themeLabel}</>}
              </p>
            </div>
          </div>
          <div className="mini-account">
              <div>
                <span>{LABEL_TELEGRAM_ID}</span>
                {notify?.telegram_id ? (
                  <CopyableValue value={notify.telegram_id} label={LABEL_TELEGRAM_ID} />
                ) : (
                  <span>{notify ? 'Не привязан' : '—'}</span>
                )}
              </div>
            {isAdmin && <>
              <div>
                <span>IP сервера</span>
                {settings?.server_ip ? (
                  <CopyableValue value={settings.server_ip} label="IP сервера" />
                ) : (
                  <span>Не задан</span>
                )}
              </div>
              <div>
                <span>Telegram-бот</span>
                <span>
                  {(telegram?.bot_token_set ?? settings?.bot_configured) ? 'Настроен' : 'Нет токена'}
                </span>
              </div>
            </>}
          </div>
          {notify && !notify.telegram_id && (
            <p className="text-xs text-muted-foreground">
              Отправьте боту команду /link с кодом из раздела «Мой профиль» в веб-панели.
            </p>
          )}
        </CardContent>
      </Card>
      {isAdmin && telegram && (
        <div className="mini-sections" role="group" aria-label="Разделы настроек">
          {(['events', 'bot', 'limits'] as const).map((key) => (
            <button type="button" key={key} aria-pressed={section === key} onClick={() => setSection(key)}>
              {labels[key]}
              {((key === 'events' && eventsDirty) || (key === 'bot' && botDirty)) && (
                <span aria-label="Не сохранено"> •</span>
              )}
            </button>
          ))}
        </div>
      )}
      {notify && (
        <div hidden={isAdmin && section !== 'events' && !!telegram}>
          <Card>
            <CardContent className="space-y-4 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <SectionTitle icon={Bell}>{isAdmin ? 'Личные уведомления' : 'Напоминания'}</SectionTitle>
                <span className="text-xs text-muted-foreground">
                  {notify.events.filter((e) => eventToggles[e.key]).length} из {notify.events.length}
                </span>
              </div>
              <form onSubmit={(e) => void handleSaveNotify(e)}>
                <fieldset disabled={busy} className="min-w-0">
                  {notify.events.length ? (
                    <MiniNotifyGroupsAccordion
                      groups={notify.groups ?? []}
                      events={notify.events}
                      eventToggles={eventToggles}
                      onToggleEvent={(key, checked) =>
                        setEventToggles((prev) => ({ ...prev, [key]: checked }))
                      }
                      onToggleGroup={(keys, checked) =>
                        setEventToggles((prev) => applyGroupToggle(prev, keys, checked))
                      }
                    />
                  ) : (
                    <p className="text-sm text-muted-foreground">Доступных событий нет</p>
                  )}
                  {eventsFeedback && <FeedbackBanner feedback={eventsFeedback} />}
                  <div className="mini-form-actions">
                    {eventsDirty ? (
                      <>
                        <Button
                          type="button"
                          variant="outline"
                          onClick={() => {
                            applyNotify(notify)
                            setEventsFeedback(null)
                          }}
                        >
                          Отменить
                        </Button>
                        <Button type="submit">
                          {savingNotify && <Loader2 size={16} className="animate-spin" aria-hidden />}
                          Сохранить
                        </Button>
                      </>
                    ) : (
                      <Button
                        type="button"
                        variant="outline"
                        disabled={!notify.telegram_id}
                        onClick={() => void handleTestNotify()}
                      >
                        {testingNotify ? (
                          <Loader2 size={16} className="animate-spin" aria-hidden />
                        ) : (
                          <Send size={16} aria-hidden />
                        )}
                        Отправить тест
                      </Button>
                    )}
                  </div>
                </fieldset>
              </form>
            </CardContent>
          </Card>
        </div>
      )}
      {isAdmin && telegram && (
        <div hidden={section !== 'bot'}>
          <Card>
            <CardContent className="space-y-4 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <SectionTitle icon={Bot}>Telegram-бот</SectionTitle>
                <div className="flex flex-wrap gap-1.5">
                  {telegram.bot_token_set && (
                    <Badge variant="outline" className="text-[10px] font-normal">
                      Токен задан
                    </Badge>
                  )}
                  {telegram.webhook_registered && (
                    <Badge variant="outline" className="text-[10px] font-normal">
                      Webhook
                    </Badge>
                  )}
                </div>
              </div>

              {telegram.webhook_error && !botFeedback && (
                <FeedbackBanner feedback={{ tone: 'error', text: telegram.webhook_error }} />
              )}
              <form onSubmit={(e) => void handleSaveTelegram(e)}>
                <fieldset className="min-w-0 space-y-4" disabled={busy}>
                  <div className="space-y-2">
                    <Label htmlFor="bot-token">Токен бота</Label>
                    <Input
                      id="bot-token"
                      type="password"
                      className="h-11"
                      value={botToken}
                      onChange={(e) => setBotToken(e.target.value)}
                      placeholder={telegram.bot_token_set ? '••••••••' : 'Введите токен'}
                      autoComplete="off"
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="bot-username">{LABEL_BOT_USERNAME}</Label>
                    <Input
                      id="bot-username"
                      className="h-11"
                      value={botUsername}
                      onChange={(e) => setBotUsername(e.target.value)}
                      placeholder="@mybot"
                    />
                  </div>
                  <div className="grid grid-cols-1 gap-3 min-[380px]:grid-cols-2">
                    <div className="space-y-2">
                      <Label htmlFor="auth-max-age">{LABEL_AUTH_MAX_AGE}</Label>
                      <Input
                        id="auth-max-age"
                        className="h-11"
                        inputMode="numeric"
                        type="number"
                        min={30}
                        max={86400}
                        required
                        value={authMaxAge}
                        onChange={(e) => setAuthMaxAge(e.target.value)}
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="chat-id">{LABEL_CHAT_ID}</Label>
                      <Input
                        id="chat-id"
                        className="h-11"
                        value={chatId}
                        onChange={(e) => setChatId(e.target.value)}
                      />
                    </div>
                  </div>

                  <div className="space-y-1 rounded-lg border bg-muted/15 p-1">
                    <MiniSettingToggle
                      label="Уведомления включены"
                      checked={notifyEnabled}
                      onCheckedChange={setNotifyEnabled}
                    />
                    <MiniSettingToggle
                      label="Уведомлять о резервных копиях"
                      checked={notifyOnBackup}
                      onCheckedChange={setNotifyOnBackup}
                    />
                  </div>

                  {telegram.mini_app_url && (
                    <div className="space-y-2">
                      <p className="text-xs font-medium text-muted-foreground">URL мини-приложения</p>
                      <CopyableValue value={telegram.mini_app_url} label="URL мини-приложения" />
                    </div>
                  )}

                  {botFeedback && <FeedbackBanner feedback={botFeedback} />}
                  <div className="mini-form-actions">
                    {botDirty ? (
                      <>
                        <Button
                          type="button"
                          variant="outline"
                          onClick={() => {
                            applyTelegram(telegram)
                            setBotToken('')
                            setBotFeedback(null)
                          }}
                        >
                          Отменить
                        </Button>
                        <Button type="submit">
                          {savingTelegram && <Loader2 size={16} className="animate-spin" aria-hidden />}
                          Сохранить
                        </Button>
                      </>
                    ) : (
                      <Button
                        type="button"
                        variant="outline"
                        disabled={!telegram.bot_token_set}
                        onClick={() => void handleTestTelegram()}
                      >
                        {testingTelegram ? (
                          <Loader2 size={16} className="animate-spin" aria-hidden />
                        ) : (
                          <Send size={16} aria-hidden />
                        )}
                        Тест бота
                      </Button>
                    )}
                  </div>
                </fieldset>
              </form>
            </CardContent>
          </Card>
        </div>
      )}
      {isAdmin && telegram && (
        <div hidden={section !== 'limits'}>
          <Card>
            <CardContent className="space-y-4 p-4">
              <SectionTitle icon={Gauge}>Лимиты</SectionTitle>
              <MiniLimitsForm
                telegram={telegram}
                onTelegramSaved={setTelegram}
                onFeedback={setLimitsFeedback}
              />
              {limitsFeedback && <FeedbackBanner feedback={limitsFeedback} />}
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  )
}
