import { useState, type KeyboardEvent } from 'react'
import { Check, ChevronDown, Copy, LogIn, Send, Smartphone, Bot, Bell, BarChart3, ImageIcon, Users, BellRing, Settings2, Cpu, Network, Database, Route } from 'lucide-react'
import { Link } from 'react-router-dom'
import SettingsAlert from '@/components/settings/SettingsAlert'
import TelegramBotAuthGuide from '@/components/telegram/TelegramBotAuthGuide'
import TelegramLinkedAccountsPanel from '@/components/telegram/TelegramLinkedAccountsPanel'
import TelegramMiniAppGuide from '@/components/telegram/TelegramMiniAppGuide'
import TelegramBotCommandsGuide from '@/components/telegram/TelegramBotCommandsGuide'
import TelegramBotRateLimitFields from '@/components/telegram/TelegramBotRateLimitFields'
import TelegramRecipientsPanel from '@/components/telegram/TelegramRecipientsPanel'
import TelegramRelayCard from '@/components/telegram/TelegramRelayCard'
import { formatDateTime } from '@/lib/datetime'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import ToggleRow from '@/components/settings/ToggleRow'
import { Switch } from '@/components/ui/switch'
import { useNotifications } from '@/context/NotificationContext'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { copyText } from '@/lib/clipboard'
import { cn } from '@/lib/utils'
import { applyGroupToggle, enabledCount, isIndeterminate, notifyGroupTitle } from './notifyGroups'
import type { AdminNotifyEventItem } from '@/types'
import {
  REMINDER_LIMITS,
  type ReminderForm,
  type TelegramAuthMethod,
  type TelegramSection,
  type TelegramSettingsHook,
} from './useTelegramSettings'

interface TelegramSettingsPanelProps {
  tg: TelegramSettingsHook
  activeTab: TelegramSection
  onNavigate?: (tab: TelegramSection) => void
}

function CopyReadonlyField({
  id,
  label,
  hint,
  value,
}: {
  id: string
  label: string
  hint: string
  value: string
}) {
  const { success, error: notifyError } = useNotifications()
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      <div className="flex flex-col gap-2 sm:flex-row">
        <Input id={id} readOnly value={value} className="w-full font-mono text-xs" placeholder="Загрузка..." />
        <Button
          type="button"
          variant="secondary"
          className="w-full shrink-0 sm:w-auto"
          disabled={!value}
          onClick={() => {
            if (!value) return
            void copyText(value).then((ok) => {
              if (ok) success('Скопировано в буфер обмена')
              else notifyError('Не удалось скопировать — выделите текст вручную')
            })
          }}
        >
          <Copy size={16} />
          Скопировать
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">{hint}</p>
    </div>
  )
}

function AuthMethodOption({
  method,
  active,
  title,
  description,
  onClick,
  onKeyDown,
  tabIndex,
}: {
  method: TelegramAuthMethod
  active: boolean
  title: string
  description: string
  onClick: () => void
  onKeyDown: (event: KeyboardEvent<HTMLButtonElement>) => void
  tabIndex: number
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={active}
      tabIndex={tabIndex}
      data-auth-method={method}
      onClick={onClick}
      onKeyDown={onKeyDown}
      className={cn(
        'rounded-lg border p-4 text-left transition-colors',
        active ? 'border-primary bg-primary/5 ring-1 ring-primary/30' : 'bg-muted/20 hover:bg-muted/40',
      )}
    >
      <span className="flex items-center gap-2">
        <span
          aria-hidden
          className={cn(
            'flex h-4 w-4 shrink-0 items-center justify-center rounded-full border',
            active ? 'border-primary bg-primary text-primary-foreground' : 'border-muted-foreground/50',
          )}
        >
          {active && <Check size={12} />}
        </span>
        <span className="font-medium">{title}</span>
      </span>
      <span className="mt-1 block text-xs text-muted-foreground">{description}</span>
    </button>
  )
}

const GROUP_ICONS: Record<string, typeof LogIn> = {
  login: LogIn,
  clients: Users,
  reminders: BellRing,
  owner_reminders: Bell,
  settings: Settings2,
  load: Cpu,
  nodes_ha: Network,
  cidr: Database,
  reports: BarChart3,
}

function NotifyEventRow({
  event,
  enabled,
  sending,
  testDisabled,
  onToggle,
  onTest,
}: {
  event: AdminNotifyEventItem
  enabled: boolean
  sending: boolean
  testDisabled: boolean
  onToggle: () => void
  onTest: () => void
}) {
  return (
    <div className="group/row flex items-center gap-3 border-b border-border/50 py-1.5 text-sm">
      <button
        type="button"
        onClick={onToggle}
        className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 text-left hover:opacity-90"
      >
        <Switch checked={enabled} tabIndex={-1} aria-hidden className="pointer-events-none" />
        <span className={cn('min-w-0 flex-1 truncate', !enabled && 'text-muted-foreground')}>{event.label}</span>
      </button>
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="size-7 shrink-0 text-muted-foreground/70 hover:text-foreground"
        title={`Отправить пример: ${event.label}`}
        disabled={testDisabled}
        onClick={onTest}
      >
        <Send size={14} aria-hidden />
        <span className="sr-only">{sending ? 'Отправка...' : 'Тест'}</span>
      </Button>
    </div>
  )
}

function NodeOfflineGraceBlock({ tg }: { tg: TelegramSettingsHook }) {
  return (
    <div className="flex flex-col gap-2 border-t border-dashed pt-3">
      <Label htmlFor="nodeOfflineGraceMinutes">Не уведомлять, пока узел offline меньше (мин)</Label>
      <p className="text-xs text-muted-foreground">
        Алерт уйдёт только после непрерывного offline дольше порога. Значение также показывается в
        карточке на странице Узлы.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          id="nodeOfflineGraceMinutes"
          type="number"
          min={1}
          max={1440}
          className="w-24"
          value={tg.nodeOfflineGraceMinutes}
          onChange={(e) => tg.setNodeOfflineGraceMinutes(e.target.value)}
        />
        {[1, 3, 5, 10].map((mins) => (
          <Button
            key={mins}
            type="button"
            size="sm"
            variant={tg.nodeOfflineGraceMinutes === String(mins) ? 'default' : 'outline'}
            onClick={() => tg.setNodeOfflineGraceMinutes(String(mins))}
          >
            {mins} мин
          </Button>
        ))}
      </div>
    </div>
  )
}

const REMINDER_FIELDS: { key: keyof ReminderForm; label: string }[] = [
  { key: 'access_days', label: 'Срок доступа: за сколько дней' },
  { key: 'cert_days', label: 'Сертификат OpenVPN: за сколько дней' },
  { key: 'repeat_days', label: 'Повторять раз в N дней' },
  { key: 'traffic_percent', label: 'Лимит трафика клиента, %' },
]

function UserRemindersBlock({ tg }: { tg: TelegramSettingsHook }) {
  const form = tg.userReminders
  if (!form) return null
  return (
    <div className="space-y-3 border-t pt-4">
      <p className="text-sm font-medium">Напоминания абонентам</p>
      <p className="text-xs text-muted-foreground">
        Бот пишет абонентам с привязанным Telegram. Выключить всем — модуль «Напоминания
        self-service» в разделах панели, одному — в карточке абонента, вкладка «Права».
      </p>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {REMINDER_FIELDS.map(({ key, label }) => (
          <div key={key} className="space-y-1">
            <Label htmlFor={`reminder-${key}`}>{label}</Label>
            <Input
              id={`reminder-${key}`}
              type="number"
              min={REMINDER_LIMITS[key].min}
              max={REMINDER_LIMITS[key].max}
              className="w-24"
              value={form[key]}
              onChange={(e) => tg.setUserReminders({ ...form, [key]: e.target.value })}
            />
          </div>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">
        О 80% и 95% общего лимита трафика абонента бот пишет один раз, эти поля на них не влияют.
      </p>
    </div>
  )
}

function NotifyGroupsAccordion({ tg }: { tg: TelegramSettingsHook }) {
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({})
  const groups = tg.adminNotify?.groups ?? []
  const eventsByKey: Record<string, AdminNotifyEventItem> = {}
  for (const event of tg.adminNotify?.events ?? []) eventsByKey[event.key] = event

  const isTestDisabled =
    tg.testingNotifyEvent !== null ||
    tg.testingNocReport !== null ||
    tg.testingNotify ||
    !tg.adminNotify?.bot_token_set ||
    !tg.hasNotifyRecipients ||
    tg.notifySettingsDirty

  return (
    <div className="divide-y divide-border/60">
      {groups.map((group) => {
        const visibleKeys = group.keys.filter((key) => eventsByKey[key])
        const on = enabledCount(visibleKeys, tg.eventToggles)
        const total = visibleKeys.length
        const allOn = total > 0 && on === total
        const indeterminate = isIndeterminate(visibleKeys, tg.eventToggles)
        const isCollapsed = collapsed[group.group] === true
        const GroupIcon = GROUP_ICONS[group.group] ?? null
        const title = notifyGroupTitle(group.group, group.title)
        return (
          <div key={group.group} className="py-1">
            <div className="flex items-center gap-2 py-1.5">
              <button
                type="button"
                aria-expanded={!isCollapsed}
                aria-label={`${title}: включено ${on} из ${total}`}
                onClick={() =>
                  setCollapsed((prev) => ({ ...prev, [group.group]: !isCollapsed }))
                }
                className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left hover:opacity-90"
              >
                <span aria-hidden className="shrink-0 text-muted-foreground">
                  {GroupIcon ? (
                    <GroupIcon size={16} aria-hidden />
                  ) : (
                    group.icon
                  )}
                </span>
                <span className="min-w-0 flex-1 truncate text-sm font-medium">{title}</span>
                <Badge variant="secondary" className="shrink-0 tabular-nums">
                  {on}/{total}
                </Badge>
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
                aria-label={`${title}: все события группы`}
                data-indeterminate={indeterminate || undefined}
                onCheckedChange={(next) =>
                  tg.setEventToggles((prev) => applyGroupToggle(prev, group.keys, next))
                }
                className={cn(indeterminate && 'bg-primary/50')}
              />
            </div>
            {!isCollapsed && (
              <div className="grid grid-cols-1 gap-x-8 pb-1 pl-6 md:grid-cols-2 2xl:grid-cols-3">
                {visibleKeys.map((key) => {
                  const event = eventsByKey[key]
                  const enabled = tg.eventToggles[key] ?? false
                  return (
                    <NotifyEventRow
                      key={key}
                      event={event}
                      enabled={enabled}
                      sending={tg.testingNotifyEvent === key}
                      testDisabled={isTestDisabled}
                      onToggle={() =>
                        tg.setEventToggles((prev) => ({ ...prev, [key]: !enabled }))
                      }
                      onTest={() => void tg.handleTestNotifyEvent(key)}
                    />
                  )
                })}
              </div>
            )}
            {group.group === 'nodes_ha' && (tg.eventToggles.node_offline ?? false) && (
              <div className="pb-2 pl-6">
                <NodeOfflineGraceBlock tg={tg} />
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

export default function TelegramSettingsPanel({ tg, activeTab, onNavigate }: TelegramSettingsPanelProps) {
  const { confirm, dialogProps } = useConfirmDialog()
  if (tg.loading) {
    return <Spinner label="Загрузка настроек..." className="py-12" />
  }

  const panelDomain = typeof window !== 'undefined' ? window.location.hostname : 'ваш-домен.example'

  // Стрелки внутри группы «Способ входа» переключают выбор (role=radiogroup).
  const handleAuthMethodKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowRight' && event.key !== 'ArrowUp' && event.key !== 'ArrowLeft') {
      return
    }
    event.preventDefault()
    const next = event.key === 'ArrowDown' || event.key === 'ArrowRight' ? 'oidc' : 'legacy'
    if (next === tg.authMethod) return
    tg.setAuthMethod(next)
    event.currentTarget.parentElement
      ?.querySelector<HTMLButtonElement>(`[data-auth-method="${next}"]`)
      ?.focus()
  }

  const copyDomain = async () => {
    await copyText(panelDomain)
  }

  return (
    <div className="space-y-4">
      <ConfirmDialogHost dialogProps={dialogProps} />
      {activeTab === 'bot' && (
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Send size={18} />
                  Бот и авторизация
                </CardTitle>
                <CardDescription className="mt-1.5">
                  Токен и имя из BotFather, способ входа через Telegram и проверка настройки
                </CardDescription>
              </div>
              <div className="flex flex-wrap gap-2">
                {tg.settings?.bot_token_set && <Badge variant="success">Токен сохранён</Badge>}
                {tg.botUsername && <Badge variant="outline">@{tg.botUsername.replace(/^@/, '')}</Badge>}
                {tg.authMethod === 'oidc' && tg.oidcLoginReady && <Badge variant="success">OIDC готов</Badge>}
                {tg.authMethod === 'legacy' && tg.legacyLoginReady && (
                  <Badge variant="success">Классический виджет готов</Badge>
                )}
                {tg.authMethod === 'oidc' && !tg.oidcLoginReady && <Badge variant="warning">OIDC не завершён</Badge>}
                {tg.authMethod === 'legacy' && !tg.legacyLoginReady && (
                  <Badge variant="warning">Классический виджет не завершён</Badge>
                )}
                {tg.authMethod === 'none' && <Badge variant="outline">Вход через Telegram выключен</Badge>}
              </div>
            </div>
          </CardHeader>
          <CardContent>
            <InlineProgressBar
              active={tg.saving || tg.testing}
              label={tg.testing ? 'Отправка сообщения...' : tg.saving ? 'Сохранение...' : undefined}
            />

            <TelegramBotAuthGuide
              panelDomain={panelDomain}
              authMethod={tg.authMethod}
              loginConfigured={tg.loginConfigured}
              legacyLoginReady={tg.legacyLoginReady}
              oidcLoginReady={tg.oidcLoginReady}
              botTokenSet={tg.settings?.bot_token_set}
              botUsername={tg.botUsername}
              oidcCallbackUrl={tg.settings?.oidc_callback_url}
              oidcTrustedOrigin={tg.settings?.oidc_trusted_origin}
            />

            <form onSubmit={(e) => void tg.handleSaveBot(e)} className="space-y-6">
              <div className="space-y-4">
                <p className="text-sm font-medium">Данные бота</p>
                <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
                    <Label htmlFor="botToken" className="shrink-0 sm:w-36 sm:pt-2">
                      Токен бота
                    </Label>
                    <div className="min-w-0 flex-1 space-y-2">
                    <Input
                      id="botToken"
                      type="password"
                      value={tg.botToken}
                      onChange={(e) => tg.setBotToken(e.target.value)}
                      placeholder={tg.settings?.bot_token_set ? '•••••••• (оставьте пустым)' : '123456:ABC...'}
                      className="w-full"
                    />
                    <p className="text-xs text-muted-foreground">
                      {tg.settings?.bot_token_set
                        ? 'Оставьте пустым, если менять не нужно'
                        : 'BotFather выдаёт его при создании бота'}
                    </p>
                    </div>
                  </div>
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
                    <Label htmlFor="botUsername" className="shrink-0 sm:w-36 sm:pt-2">
                      Имя бота (username)
                    </Label>
                    <div className="min-w-0 flex-1 space-y-2">
                    <Input
                      id="botUsername"
                      value={tg.botUsername}
                      onChange={(e) => tg.setBotUsername(e.target.value)}
                      placeholder="mybot"
                      className="w-full"
                    />
                    <p className="text-xs text-muted-foreground">Латиницей, без символа @ — как в ссылке t.me/mybot</p>
                    </div>
                  </div>
                </div>
              </div>

              <div className="space-y-6 border-t pt-6">
                <div>
                  <p className="text-sm font-medium">Вход через Telegram</p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    Одновременно активен только один способ — классический виджет или OpenID Connect.
                  </p>
                </div>
                <div className="space-y-2">
                  <Label id="authMethodLabel">Способ входа</Label>
                  <div
                    role="radiogroup"
                    aria-labelledby="authMethodLabel"
                    className="grid grid-cols-1 gap-3 sm:grid-cols-3"
                  >
                    <AuthMethodOption
                      method="legacy"
                      active={tg.authMethod === 'legacy'}
                      tabIndex={tg.authMethod === 'legacy' ? 0 : -1}
                      onKeyDown={handleAuthMethodKeyDown}
                      title="Классический виджет"
                      description="telegram.org + /setdomain в BotFather. Подходит для старых настроек бота."
                      onClick={() => tg.setAuthMethod('legacy')}
                    />
                    <AuthMethodOption
                      method="oidc"
                      active={tg.authMethod === 'oidc'}
                      tabIndex={tg.authMethod === 'oidc' ? 0 : -1}
                      onKeyDown={handleAuthMethodKeyDown}
                      title="OpenID Connect"
                      description="oauth.telegram.org — рекомендуемый способ с 2025 года (PKCE + JWT)."
                      onClick={() => tg.setAuthMethod('oidc')}
                    />
                    <AuthMethodOption
                      method="none"
                      active={tg.authMethod === 'none'}
                      tabIndex={tg.authMethod === 'none' ? 0 : -1}
                      onKeyDown={handleAuthMethodKeyDown}
                      title="Без входа через Telegram"
                      description="Виджет Telegram на странице входа скрыт; вход по логину и паролю."
                      onClick={() => tg.setAuthMethod('none')}
                    />
                  </div>
                </div>

                {tg.authMethod === 'none' ? (
                  <div className="space-y-2 rounded-lg border bg-muted/20 p-4">
                    <p className="text-sm font-medium">Вход через Telegram выключен</p>
                    <p className="text-xs text-muted-foreground">
                      На странице входа остаётся только логин и пароль. Чтобы включить вход снова, выберите способ
                      выше.
                    </p>
                  </div>
                ) : tg.authMethod === 'legacy' ? (
                  <div className="space-y-4 rounded-lg border bg-muted/20 p-4">
                    <p className="text-sm font-medium">Настройка классического входа</p>
                    <SettingsAlert variant="info" title="BotFather: привязка домена">
                      Откройте @BotFather → ваш бот → команда <code>/setdomain</code> → укажите домен панели{' '}
                      <code>{panelDomain}</code> (без <code>https://</code>).
                    </SettingsAlert>
                    <div className="flex flex-wrap gap-2">
                      <Button type="button" variant="secondary" size="sm" onClick={() => void copyDomain()}>
                        <Copy className="mr-1.5 h-3.5 w-3.5" />
                        Скопировать домен
                      </Button>
                    </div>
                    <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
                      <Label htmlFor="authMaxAge" className="shrink-0 sm:w-48 sm:pt-2">
                        Срок действия входа (секунды)
                      </Label>
                      <div className="min-w-0 flex-1 space-y-2">
                      <Input
                        id="authMaxAge"
                        type="number"
                        min={30}
                        max={86400}
                        value={tg.authMaxAge}
                        onChange={(e) => tg.setAuthMaxAge(e.target.value)}
                        className="w-full"
                      />
                      <p className="text-xs text-muted-foreground">
                        Сколько секунд действует кнопка «Войти через Telegram». Обычно хватает 300.
                      </p>
                      </div>
                    </div>
                    <p className="text-xs text-muted-foreground">
                      Сохраните <strong>токен</strong> и <strong>username</strong> бота выше. На странице входа
                      появится виджет telegram.org.
                    </p>
                  </div>
                ) : (
                  <div className="space-y-4 rounded-lg border bg-muted/20 p-4">
                    <p className="text-sm font-medium">Настройка OpenID Connect</p>
                    <SettingsAlert variant="info" title="BotFather: Web Login">
                      @BotFather → ваш бот → <strong>Bot Settings → Web Login</strong> →{' '}
                      <strong>Switch to OpenID Connect Login</strong>. Добавьте значения ниже и скопируйте Client ID /
                      Client Secret.
                    </SettingsAlert>
                    <CopyReadonlyField
                      id="oidcRedirectUri"
                      label="Адрес возврата (Redirect URI)"
                      value={tg.settings?.oidc_callback_url || ''}
                      hint="Куда Telegram вернёт пользователя после входа. Должно совпадать символ в символ."
                    />
                    <CopyReadonlyField
                      id="oidcTrustedOrigin"
                      label="Доверенные источники (Trusted Origins)"
                      value={tg.settings?.oidc_trusted_origin || ''}
                      hint="Только схема и домен (https://ваш-домен), без /login и /api."
                    />
                    {!tg.settings?.oidc_trusted_origin?.startsWith('https://') && tg.settings?.oidc_trusted_origin && (
                      <SettingsAlert variant="warning" title="Нужен HTTPS">
                        Telegram OIDC обычно не работает по HTTP. Откройте панель по <code>https://</code>.
                      </SettingsAlert>
                    )}
                    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                      <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
                        <Label htmlFor="oidcClientId" className="shrink-0 sm:w-36 sm:pt-2">
                          ID клиента
                        </Label>
                        <div className="min-w-0 flex-1 space-y-2">
                        <Input
                          id="oidcClientId"
                          value={tg.oidcClientId}
                          onChange={(e) => tg.setOidcClientId(e.target.value)}
                          placeholder="123456789"
                          className="w-full"
                        />
                        <p className="text-xs text-muted-foreground">Числовой ID из BotFather → Web Login</p>
                        </div>
                      </div>
                      <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
                        <Label htmlFor="oidcClientSecret" className="shrink-0 sm:w-36 sm:pt-2">
                          Секрет клиента
                        </Label>
                        <div className="min-w-0 flex-1">
                        <Input
                          id="oidcClientSecret"
                          type="password"
                          value={tg.oidcClientSecret}
                          onChange={(e) => tg.setOidcClientSecret(e.target.value)}
                          placeholder={
                            tg.settings?.oidc_client_secret_set ? '•••••••• (оставьте пустым)' : 'секрет из BotFather'
                          }
                          className="w-full"
                        />
                        </div>
                      </div>
                    </div>
                    <p className="text-xs text-muted-foreground">
                      На странице входа будет кнопка «Войти через Telegram» через oauth.telegram.org.
                    </p>
                  </div>
                )}
              </div>

              <div className="flex flex-wrap gap-2 border-t pt-4">
                <Button type="submit" disabled={tg.saving}>
                  {tg.saving ? 'Сохранение...' : 'Сохранить'}
                </Button>
                {tg.loginConfigured && (
                  <Button type="button" variant="secondary" asChild>
                    <Link
                      to="/login"
                      target="_blank"
                      rel="noreferrer"
                      title="Откроется в новой вкладке — там можно проверить вход"
                    >
                      Открыть страницу входа
                    </Link>
                  </Button>
                )}
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => void tg.handleTest()}
                  disabled={tg.testing || !tg.settings?.bot_token_set}
                >
                  {tg.testing ? 'Отправка...' : 'Отправить тестовое сообщение'}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      )}

      {activeTab === 'miniapp' && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <Smartphone size={18} />
              Приложение в Telegram
            </CardTitle>
            <CardDescription>
              Мобильная панель внутри Telegram — дашборд, конфиги и управление с телефона
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {!tg.botConfigured && (
              <SettingsAlert variant="warning" title="Сначала настройте бота">
                Сохраните токен и имя на вкладке <strong>Бот и авторизация</strong>. Убедитесь, что модуль Telegram
                включён в{' '}
                <Link to="/settings/modules" className="font-medium text-primary underline-offset-4 hover:underline">
                  Настройки → Разделы панели
                </Link>
                .
              </SettingsAlert>
            )}

            <div className="space-y-2">
              <Label htmlFor="miniAppUrl">Ссылка на Mini App</Label>
              <div className="flex flex-col gap-2 sm:flex-row">
                <Input
                  id="miniAppUrl"
                  readOnly
                  value={tg.settings?.mini_app_url || ''}
                  className="w-full font-mono text-xs"
                  placeholder={tg.botConfigured ? 'Загрузка ссылки...' : 'Появится после настройки бота'}
                />
                <Button
                  type="button"
                  variant="secondary"
                  className="w-full shrink-0 sm:w-auto"
                  onClick={() => void tg.handleCopyMiniAppUrl()}
                  disabled={!tg.settings?.mini_app_url}
                >
                  <Copy size={16} />
                  Копировать
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">
                Используйте в BotFather или оставьте автонастройку при подключении webhook на вкладке «Команды бота».
              </p>
            </div>

            <TelegramMiniAppGuide
              miniAppUrl={tg.settings?.mini_app_url}
              botConfigured={tg.botConfigured}
            />
          </CardContent>
        </Card>
      )}

      {activeTab === 'interactive' && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <Bot size={18} />
              Команды бота
            </CardTitle>
            <CardDescription>
              Интерактивный бот в личных сообщениях: команды, меню, заявки на доступ и inline-поиск конфигов
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <InlineProgressBar
              active={tg.savingInteractive || tg.registeringWebhook || tg.deletingWebhook}
              label={
                tg.registeringWebhook
                  ? 'Подключение...'
                  : tg.deletingWebhook
                    ? 'Отключение...'
                    : tg.savingInteractive
                      ? 'Сохранение...'
                      : undefined
              }
            />

            {!tg.settings?.bot_token_set && (
              <SettingsAlert variant="warning" title="Сначала укажите токен бота">
                Заполните данные на вкладке <strong>Бот и авторизация</strong>, затем включите команды ниже.
              </SettingsAlert>
            )}

            <ToggleRow
              id="interactiveEnabled"
              label="Отвечать на команды в Telegram"
              description="Бот будет реагировать на /start, /status, /configs и другие команды"
              checked={tg.interactiveEnabled}
              disabled={tg.savingInteractive || !tg.settings?.bot_token_set}
              onCheckedChange={(checked) => void tg.handleSaveInteractive(checked)}
            />

            {!tg.settings?.relay_node_ids.length && (
              <>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                <div className="rounded-lg border p-3">
                  <p className="text-xs text-muted-foreground">Связь с панелью</p>
                  <Badge variant={tg.webhookReady ? 'success' : 'secondary'} className="mt-1">
                    {tg.webhookReady ? 'Подключено' : 'Не подключено'}
                  </Badge>
                </div>
                <div className="rounded-lg border p-3">
                  <p className="text-xs text-muted-foreground">Защита соединения</p>
                  <p className="mt-1 text-sm font-medium">
                    {tg.settings?.webhook_secret_set ? 'Настроена' : '—'}
                  </p>
                </div>
                <div className="rounded-lg border p-3">
                  <p className="text-xs text-muted-foreground">Последнее подключение</p>
                  <p className="mt-1 text-sm font-medium">
                    {tg.settings?.webhook_set_at
                      ? formatDateTime(tg.settings.webhook_set_at)
                      : '—'}
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  disabled={tg.registeringWebhook || !tg.interactiveEnabled || !tg.settings?.bot_token_set}
                  onClick={() => void tg.handleRegisterWebhook()}
                >
                  {tg.registeringWebhook
                    ? 'Подключение...'
                    : tg.webhookReady
                      ? 'Переподключить'
                      : 'Подключить бота к панели'}
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  disabled={tg.deletingWebhook || !tg.webhookReady}
                  onClick={() =>
                    confirm({
                      title: 'Отключить бота от панели?',
                      description: 'Бот перестанет отвечать на команды и кнопки. Уведомления продолжат приходить.',
                      confirmLabel: 'Отключить',
                      destructive: true,
                      onConfirm: () => tg.handleDeleteWebhook(),
                    })
                  }
                >
                  {tg.deletingWebhook ? 'Отключение...' : 'Отключить'}
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">
                После подключения webhook Telegram передаёт сообщения на панель — бот отвечает в личке. Нужен HTTPS и
                доступ сервера из интернета. При ошибке «сеть недоступна» проверьте исходящий доступ сервера к
                api.telegram.org (команда на сервере: curl -4 https://api.telegram.org/).
              </p>
              </>
            )}

            {tg.settings?.relay_node_ids.length ? (
              <p className="text-sm text-muted-foreground">
                Связь с Telegram идёт через узлы — настройки на вкладке{' '}
                <button type="button" className="font-medium text-foreground underline underline-offset-4" onClick={() => onNavigate?.('relay')}>
                  Связь через узел
                </button>
              </p>
            ) : null}

            {tg.settings ? <TelegramBotRateLimitFields settings={tg.settings} onSaved={tg.setSettings} /> : null}

            <TelegramBotCommandsGuide />

            <ToggleRow
              id="acceptAccessRequests"
              label="Принимать заявки на доступ из Telegram"
              description="Новые пользователи могут присылать заявки на доступ боту в личные сообщения. Выкл. — приём закрыт по умолчанию."
              checked={tg.acceptAccessRequests}
              disabled={tg.savingAccessRequests || !tg.settings?.bot_token_set}
              onCheckedChange={(checked) => void tg.handleSaveAcceptRequests(checked)}
            />
            <div className="flex flex-wrap items-center gap-2">
              <Label htmlFor="pendingRequestCap">Лимит ожидающих заявок</Label>
              <Input
                id="pendingRequestCap"
                type="number"
                min={0}
                max={10000}
                value={String(tg.pendingRequestCap)}
                onChange={(e) => {
                  const v = Number.parseInt(e.target.value, 10)
                  if (Number.isFinite(v) && v >= 0) tg.setPendingRequestCap(v)
                }}
                onBlur={() => void tg.handleSavePendingRequestCap(tg.pendingRequestCap)}
                className="w-24"
                disabled={tg.savingAccessRequests || !tg.acceptAccessRequests}
              />
              <p className="basis-full text-xs text-muted-foreground">Сколько заявок может ждать ответа (0 — без лимита).</p>
            </div>

            <TelegramLinkedAccountsPanel
              accounts={tg.linkedAccounts}
              unlinkingUserId={tg.unlinkingUserId}
              onUnlink={tg.handleUnlinkTelegram}
            />
          </CardContent>
        </Card>
      )}

      {activeTab === 'relay' && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <Route size={18} />
              Связь через узел
            </CardTitle>
            <CardDescription>
              Если сервер панели в РФ и бот молчит, запросы к Telegram можно пустить через ваш зарубежный VPN-сервер.
              Остальным эта функция не нужна — оставьте её выключенной.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {tg.settings ? <TelegramRelayCard settings={tg.settings} onSaved={tg.setSettings} /> : null}
          </CardContent>
        </Card>
      )}

      {activeTab === 'notify' && (
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Bell size={18} />
                  Telegram
                </CardTitle>
                <CardDescription className="mt-1.5">
                  Кому уходят сообщения бота: получатели, типы событий и NOC-сводки
                </CardDescription>
              </div>
              {tg.notifyEnabled && (
                <Badge variant="outline">
                  {tg.notifyEventsEnabled} из {tg.adminNotify?.events.length ?? 0}
                </Badge>
              )}
            </div>
          </CardHeader>
          <CardContent>
            {!tg.notifyEnabled && (
              <SettingsAlert variant="warning" title="Уведомления выключены" className="mb-4">
                Включите общий переключатель ниже — иначе сообщения не отправляются.
              </SettingsAlert>
            )}

            <InlineProgressBar
              active={
                tg.savingNotify ||
                tg.testingNotify ||
                tg.testingNotifyEvent !== null ||
                tg.testingNocReport !== null
              }
              label={
                tg.testingNotifyEvent
                  ? 'Отправка примера...'
                  : tg.testingNocReport === 'image'
                    ? 'Отправка изображения...'
                    : tg.testingNocReport
                      ? 'Отправка NOC...'
                      : tg.testingNotify
                        ? 'Отправка...'
                        : tg.savingNotify
                          ? 'Сохранение...'
                          : undefined
              }
            />
            <form onSubmit={(e) => void tg.handleSaveAdminNotify(e)} className="space-y-5">
              <div className="space-y-3">
                <p className="text-sm font-medium">Сообщения от бота</p>
                <ToggleRow
                  id="notifyEnabled"
                  label="Отправлять уведомления администратору"
                  description="Общий переключатель — без него события не приходят в Telegram"
                  checked={tg.notifyEnabled}
                  onCheckedChange={tg.setNotifyEnabled}
                />
                <ToggleRow
                  id="notifyOnBackup"
                  label="Присылать резервные копии в Telegram"
                  description="Архивы панели отправляются получателям, выбранным ниже"
                  checked={tg.notifyOnBackup}
                  onCheckedChange={tg.setNotifyOnBackup}
                />
              </div>

              <TelegramRecipientsPanel
                admins={tg.linkedAdmins}
                notifyRecipientIds={tg.notifyRecipientIds}
                onNotifyRecipientIdsChange={tg.setNotifyRecipientIds}
                onRecipientsAllChange={tg.setNotifyRecipientsAll}
                recipientsAll={tg.recipientsAll}
                chatIds={tg.chatIds}
                onChatIdsChange={tg.setChatIds}
                linkedUsersError={tg.linkedUsersError}
                onRetryLinkedUsers={() => void tg.loadUsers()}
              />

              <div className="space-y-3 border-t pt-4">
                <Label>О чём сообщать</Label>
                <p className="text-xs text-muted-foreground">
                  Строка — вкл/выкл, тумблер группы — всё сразу,{' '}
                  <Send size={12} className="inline align-text-bottom" aria-hidden /> — пример в
                  Telegram.
                </p>
                {(tg.adminNotify?.groups?.length ?? 0) > 0 ? (
                  <NotifyGroupsAccordion tg={tg} />
                ) : (
                  <>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {(tg.adminNotify?.events ?? []).map((event) => {
                        const enabled = tg.eventToggles[event.key] ?? false
                        return (
                          <NotifyEventRow
                            key={event.key}
                            event={event}
                            enabled={enabled}
                            sending={tg.testingNotifyEvent === event.key}
                            testDisabled={
                              tg.testingNotifyEvent !== null ||
                              tg.testingNocReport !== null ||
                              tg.testingNotify ||
                              !tg.adminNotify?.bot_token_set ||
                              !tg.hasNotifyRecipients ||
                              tg.notifySettingsDirty
                            }
                            onToggle={() =>
                              tg.setEventToggles((prev) => ({ ...prev, [event.key]: !enabled }))
                            }
                            onTest={() => void tg.handleTestNotifyEvent(event.key)}
                          />
                        )
                      })}
                    </div>
                    {(tg.eventToggles.node_offline ?? false) && <NodeOfflineGraceBlock tg={tg} />}
                  </>
                )}
              </div>

              <UserRemindersBlock tg={tg} />

              <div className="space-y-3 rounded-lg border bg-muted/20 p-4">
                <div className="flex items-start gap-2">
                  <BarChart3 size={18} className="mt-0.5 shrink-0 text-muted-foreground" />
                  <div className="space-y-1">
                    <p className="text-sm font-medium">NOC сводка — предпросмотр</p>
                    <p className="text-xs text-muted-foreground">
                      Текстовая сводка — ежедневно или еженедельно по расписанию из профиля.
                      Еженедельный отчёт также приходит одной картинкой-дашбордом. Предпросмотр
                      отправляется выбранным получателям.
                    </p>
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => void tg.handleTestNocReport('daily')}
                    disabled={
                      tg.testingNocReport !== null ||
                      !tg.adminNotify?.bot_token_set ||
                      !tg.hasNotifyRecipients ||
                      tg.notifySettingsDirty
                    }
                  >
                    {tg.testingNocReport === 'daily' ? 'Отправка...' : 'Ежедневная сводка'}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => void tg.handleTestNocReport('weekly')}
                    disabled={
                      tg.testingNocReport !== null ||
                      !tg.adminNotify?.bot_token_set ||
                      !tg.hasNotifyRecipients ||
                      tg.notifySettingsDirty
                    }
                  >
                    {tg.testingNocReport === 'weekly' ? 'Отправка...' : 'Еженедельная сводка'}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => void tg.handleTestNocWeeklyImage()}
                    disabled={
                      tg.testingNocReport !== null ||
                      !tg.adminNotify?.bot_token_set ||
                      !tg.hasNotifyRecipients ||
                      tg.notifySettingsDirty
                    }
                  >
                    {tg.testingNocReport === 'image' ? 'Отправка...' : 'Еженедельная картинка'}
                  </Button>
                </div>
                <p className="text-xs text-muted-foreground flex items-center gap-1.5">
                  <ImageIcon size={14} />
                  Дашборд: KPI, узлы, топ клиентов, инциденты и CIDR
                </p>
              </div>

              <div className="sticky bottom-0 z-10 -mx-1 flex flex-wrap items-center gap-2 border-t bg-card px-1 py-3">
                {tg.hasUnsavedChanges && (
                  <p className="basis-full text-xs text-amber-700 dark:text-amber-400">
                    Сохраните изменения: до этого они не действуют, а проверочное сообщение недоступно.
                  </p>
                )}
                <Button type="submit" disabled={tg.savingNotify}>
                  {tg.savingNotify ? 'Сохранение...' : 'Сохранить настройки'}
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => void tg.handleTestAdminNotify()}
                  disabled={
                    tg.testingNotify ||
                    !tg.adminNotify?.bot_token_set ||
                    !tg.hasNotifyRecipients ||
                    tg.notifySettingsDirty
                  }
                >
                  {tg.testingNotify ? 'Отправка...' : 'Проверить — отправить тест'}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      )}
    </div>
  )
}

