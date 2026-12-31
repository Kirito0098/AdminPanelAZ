import NotifyDesk from './NotifyDesk'
import BotAccess from './BotAccess'
import { useState } from 'react'
import {
  ChevronDown,
  Copy,
  LogIn,
  Send,
  Smartphone,
  Bot,
  Bell,
  BarChart3,
  Users,
  BellRing,
  Settings2,
  Cpu,
  Network,
  Database,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import SettingsAlert from '@/components/settings/SettingsAlert'
import TelegramLinkedAccountsPanel from '@/components/telegram/TelegramLinkedAccountsPanel'
import TelegramMiniAppGuide from '@/components/telegram/TelegramMiniAppGuide'
import TelegramBotCommandsGuide from '@/components/telegram/TelegramBotCommandsGuide'
import TelegramBotRateLimitFields from '@/components/telegram/TelegramBotRateLimitFields'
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
  type TelegramSection,
  type TelegramSettingsHook,
} from './useTelegramSettings'

interface TelegramSettingsPanelProps {
  tg: TelegramSettingsHook
  activeTab: TelegramSection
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
        <Input
          id={id}
          readOnly
          value={value}
          className="w-full font-mono text-xs"
          placeholder="Загрузка..."
        />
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

const GROUP_ICONS: Record<string, typeof LogIn> = {
  login: LogIn,
  requests: Send,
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
        <span className={cn('min-w-0 flex-1 truncate', !enabled && 'text-muted-foreground')}>
          {event.label}
        </span>
      </button>
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="size-7 shrink-0 text-muted-foreground/70 hover:text-foreground"
        title={`Отправить пример · ${event.label}`}
        disabled={testDisabled}
        onClick={onTest}
      >
        <Send size={14} aria-hidden />
        <span className="sr-only">{sending ? 'Проверка...' : 'Тест'}</span>
      </Button>
    </div>
  )
}

function NodeOfflineGraceBlock({ tg }: { tg: TelegramSettingsHook }) {
  return (
    <div className="flex flex-col gap-2 border-t border-dashed pt-3">
      <Label htmlFor="nodeOfflineGraceMinutes">Задержка уведомления о недоступности узла, мин</Label>
      <p className="text-xs text-muted-foreground">
        Сообщение появится, если узел не отвечает дольше указанного времени. Значение также показывается в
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
  { key: 'access_days', label: 'До конца доступа, дней' },
  { key: 'cert_days', label: 'До конца сертификата OpenVPN, дней' },
  { key: 'repeat_days', label: 'Интервал повтора, дней' },
  { key: 'traffic_percent', label: 'Лимит трафика клиента, %' },
]

function UserRemindersBlock({ tg }: { tg: TelegramSettingsHook }) {
  const form = tg.userReminders
  if (!form) return null
  return (
    <div className="space-y-3 border-t p-4">
      <h3><BellRing />Напоминания абонентам</h3>
      <p className="text-xs text-muted-foreground">
        Бот пишет абонентам с привязанным Telegram. Выключить всем — модуль «Напоминания
        self-service» в разделах панели, одному — в карточке абонента, вкладка «Права».
      </p>
      <div className="grid gap-3">
        {REMINDER_FIELDS.map(({ key, label }) => (
          <div key={key} className="flex items-center justify-between gap-3">
            <Label htmlFor={`reminder-${key}`}>{label}</Label>
            <Input
              id={`reminder-${key}`}
              type="number"
              min={REMINDER_LIMITS[key].min}
              max={REMINDER_LIMITS[key].max}
              className="w-20 shrink-0"
              disabled={tg.savingNotify}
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
  const { confirm, dialogProps } = useConfirmDialog()
  const [term, searchEvent] = useState('')
  const query = term.trim().toLowerCase()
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
    tg.dirty.notify ||
    tg.savingNotify ||
    !!tg.linkedUsersError

  return (
    <div className="tg-groups">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <input
        className="tg-find"
        type="search"
        aria-label="Поиск событий"
        placeholder="Найти событие или группу"
        value={term}
        onChange={(e) => searchEvent(e.target.value)}
      />
      {!groups.some(
        (g) =>
          notifyGroupTitle(g.group, g.title).toLowerCase().includes(query) ||
          g.keys.some((k) => eventsByKey[k]?.label.toLowerCase().includes(query)),
      ) && <p className="py-3">Нет совпадений</p>}
      {groups.map((group) => {
        const visibleKeys = group.keys.filter((key) => eventsByKey[key])
        const on = enabledCount(visibleKeys, tg.eventToggles)
        const total = visibleKeys.length
        const allOn = total > 0 && on === total
        const indeterminate = isIndeterminate(visibleKeys, tg.eventToggles)
        const isCollapsed = query ? false : collapsed[group.group] !== false
        const GroupIcon = GROUP_ICONS[group.group] ?? null
        const title = notifyGroupTitle(group.group, group.title)
        const shown = visibleKeys.filter(
          (k) => title.toLowerCase().includes(query) || eventsByKey[k].label.toLowerCase().includes(query),
        )
        if (!shown.length) return null
        return (
          <div key={group.group} className="py-1">
            <div className="flex items-center gap-2 py-1.5">
              <button
                type="button"
                disabled={!!query}
                aria-expanded={!isCollapsed}
                aria-label={`${title}: включено ${on} из ${total}`}
                onClick={() => setCollapsed((prev) => ({ ...prev, [group.group]: !isCollapsed }))}
                className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left hover:opacity-90"
              >
                <span aria-hidden className="shrink-0 text-muted-foreground">
                  {GroupIcon ? <GroupIcon size={16} aria-hidden /> : group.icon}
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
                disabled={shown.length !== total}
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
              <div className="grid grid-cols-1 gap-x-8 pb-1 pl-6 ">
                {shown.map((key) => {
                  const event = eventsByKey[key]
                  const enabled = tg.eventToggles[key] ?? false
                  return (
                    <NotifyEventRow
                      key={key}
                      event={event}
                      enabled={enabled}
                      sending={tg.testingNotifyEvent === key}
                      testDisabled={isTestDisabled}
                      onToggle={() => tg.setEventToggles((prev) => ({ ...prev, [key]: !enabled }))}
                      onTest={() =>
                        confirm({
                          title: 'Отправить пример события?',
                          description:
                            'Сообщение в Telegram получат выбранные администраторы: ' +
                            tg.linkedAdmins
                              .filter((a) => tg.recipientsAll || tg.notifyRecipientIds.includes(a.id))
                              .map((a) => a.username)
                              .join(', '),
                          confirmLabel: 'Отправить',
                          onConfirm: () => tg.handleTestNotifyEvent(key),
                        })
                      }
                    />
                  )
                })}
              </div>
            )}
            {!isCollapsed && group.group === 'nodes_ha' && (tg.eventToggles.node_offline ?? false) && (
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

export default function TelegramSettingsPanel({ tg, activeTab }: TelegramSettingsPanelProps) {
  const { confirm, dialogProps } = useConfirmDialog()
  const { success, error } = useNotifications()
  if (tg.loading) {
    return <Spinner label="Загрузка настроек..." className="py-12" />
  }

  const panelDomain = typeof window !== 'undefined' ? window.location.hostname : 'ваш-домен.example'

  const copyDomain = async () => {
    if (await copyText(panelDomain)) success('Домен скопирован')
    else error('Не удалось скопировать домен')
  }

  return (
    <div className="tg-pane" data-section={activeTab}>
      <ConfirmDialogHost dialogProps={dialogProps} />
      {activeTab === 'bot' && (
        <BotAccess
          tg={tg}
          domain={panelDomain}
          copyDomain={copyDomain}
          CopyField={CopyReadonlyField}
          submit={(e) => {
            e.preventDefault()
            if (tg.botToken && tg.settings?.bot_token_set)
              confirm({
                title: 'Заменить токен бота?',
                description:
                  'Telegram сбросит очередь. Бот не получит команды и сообщения, которые ещё не успел обработать.',
                confirmLabel: 'Заменить',
                onConfirm: () => tg.handleSaveBot(e),
              })
            else void tg.handleSaveBot(e)
          }}
        />
      )}
      {activeTab === 'miniapp' && (
        <Card>
          <CardHeader className="tg-header">
            <CardTitle className="flex items-center gap-2 text-base">
              <Smartphone size={18} />
              Приложение в Telegram
            </CardTitle>
            <CardDescription>
              Мобильная панель внутри Telegram — дашборд, конфиги и управление с телефона
            </CardDescription>
          </CardHeader>
          <CardContent className="tg-body space-y-4">
            {!tg.botConfigured && (
              <SettingsAlert variant="warning" title="Сначала настройте бота">
                Сохраните токен и имя на вкладке <strong>Бот и вход</strong>. Убедитесь, что модуль Telegram
                включён в{' '}
                <Link
                  to="/settings/modules"
                  className="font-medium text-primary underline-offset-4 hover:underline"
                >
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
                Используйте в BotFather или оставьте автонастройку при подключении webhook на вкладке «Команды
                и связь».
              </p>
            </div>

            <div className="tg-checks">
              <strong>Перед запуском Mini App</strong>
              <span>{tg.botConfigured ? '✓ Бот настроен' : 'Укажите имя и токен бота'}</span>
              <span>
                {tg.settings?.mini_app_url?.startsWith('https://')
                  ? '✓ Указан адрес HTTPS'
                  : 'Проверьте адрес HTTPS'}
              </span>
              <Link to="/settings/personal">Проверить привязку в профиле ↗</Link>
            </div>
            <TelegramMiniAppGuide miniAppUrl={tg.settings?.mini_app_url} botConfigured={tg.botConfigured} />
          </CardContent>
        </Card>
      )}

      {activeTab === 'interactive' && (
        <Card>
          <CardHeader className="tg-header">
            <CardTitle className="flex items-center gap-2 text-base">
              <Bot size={18} />
              Команды и связь
            </CardTitle>
            <CardDescription>
              Выберите способ получения команд, настройте лимиты и приём заявок.
            </CardDescription>
          </CardHeader>
          <CardContent className="tg-body space-y-4">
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
                Заполните данные на вкладке <strong>Бот и вход</strong>, затем включите команды ниже.
              </SettingsAlert>
            )}

            <ToggleRow
              id="interactiveEnabled"
              label="Отвечать на команды в Telegram"
              description="Бот будет реагировать на /start, /status, /configs и другие команды"
              checked={tg.interactiveEnabled}
              disabled={tg.savingInteractive || !tg.settings?.bot_token_set}
              onCheckedChange={(checked) =>
                checked || !tg.settings?.bot_token_set
                  ? void tg.handleSaveInteractive(checked)
                  : confirm({
                      title: 'Выключить команды?',
                      description:
                        'Telegram сбросит очередь. Бот не получит команды и сообщения, которые ещё не успел обработать.',
                      confirmLabel: 'Выключить',
                      onConfirm: () => tg.handleSaveInteractive(false),
                    })
              }
            />

            <section className="tg-connection" id="tg-connection">
              <div>
                <h3>Получение команд</h3>
                {tg.relayEnabled && tg.settings && (
                  <dl className="tg-facts">
                    <div>
                      <dt>Режим</dt>
                      <dd>Опрос через узлы</dd>
                    </div>
                    <div>
                      <dt>Последний ответ</dt>
                      <dd>{tg.settings.relay_last_node || 'Ожидается'}</dd>
                    </div>
                    <div>
                      <dt>Резервных узлов</dt>
                      <dd>{Math.max(0, tg.settings.relay_node_ids.length - 1)}</dd>
                    </div>
                  </dl>
                )}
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
                          {tg.settings?.webhook_set_at ? formatDateTime(tg.settings.webhook_set_at) : '—'}
                        </p>
                      </div>
                    </div>

                    <div className="flex flex-wrap gap-2">
                      <Button
                        type="button"
                        disabled={
                          tg.registeringWebhook || !tg.interactiveEnabled || !tg.settings?.bot_token_set
                        }
                        onClick={() =>
                          confirm({
                            title: tg.webhookReady ? 'Переподключить Webhook?' : 'Подключить Webhook?',
                            description:
                              'Telegram сбросит очередь. Бот не получит команды и сообщения, которые ещё не успел обработать.',
                            confirmLabel: 'Подключить',
                            onConfirm: () => tg.handleRegisterWebhook(),
                          })
                        }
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
                            description:
                              'Бот перестанет отвечать на команды и кнопки. Уведомления продолжат приходить. Telegram сбросит очередь. Бот не получит команды и сообщения, которые ещё не успел обработать.',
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
                      Для прямой связи панель должна быть доступна по HTTPS. Если Telegram недоступен с
                      сервера, настройте связь через узел.
                    </p>
                  </>
                )}

                {tg.relayEnabled && <p>Панель опрашивает Telegram через выбранные узлы. Webhook отключён.</p>}
              </div>
              <div>
                <h3>Связь через узел</h3>
                {tg.settings && (
                  <TelegramRelayCard
                    settings={tg.settings}
                    onSaved={tg.setSettings}
                    onDraft={tg.setRelayDraft}
                  />
                )}
              </div>
            </section>
            <TelegramBotCommandsGuide />
            <div className="tg-policies">
              <section>
                {tg.settings && (
                  <TelegramBotRateLimitFields
                    settings={tg.settings}
                    onSaved={tg.setSettings}
                    onDraft={tg.setLimitDraft}
                  />
                )}
              </section>
              <section>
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
                  <p className="basis-full text-xs text-muted-foreground">
                    Сколько заявок может ждать ответа. Укажите 0, чтобы снять лимит.
                  </p>
                </div>
              </section>
            </div>
            <TelegramLinkedAccountsPanel
              accounts={tg.linkedAccounts}
              unlinkingUserId={tg.unlinkingUserId}
              onUnlink={tg.handleUnlinkTelegram}
            />
          </CardContent>
        </Card>
      )}

      {activeTab === 'notify' && (!tg.adminNotify || !tg.settings) ? (
        <SettingsAlert variant="warning">
          Не удалось загрузить параметры доставки. Обновите настройки Telegram.
        </SettingsAlert>
      ) : (
        activeTab === 'notify' && (
          <NotifyDesk tg={tg}>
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
                          tg.dirty.notify ||
                          tg.savingNotify ||
                          !!tg.linkedUsersError
                        }
                        onToggle={() => tg.setEventToggles((prev) => ({ ...prev, [event.key]: !enabled }))}
                        onTest={() =>
                          confirm({
                            title: 'Отправить пример события?',
                            description:
                              'Сообщение в Telegram получат выбранные администраторы: ' +
                              tg.linkedAdmins
                                .filter((a) => tg.recipientsAll || tg.notifyRecipientIds.includes(a.id))
                                .map((a) => a.username)
                                .join(', '),
                            confirmLabel: 'Отправить',
                            onConfirm: () => tg.handleTestNotifyEvent(event.key),
                          })
                        }
                      />
                    )
                  })}
                </div>
                {(tg.eventToggles.node_offline ?? false) && <NodeOfflineGraceBlock tg={tg} />}
              </>
            )}
            <UserRemindersBlock tg={tg} />
          </NotifyDesk>
        )
      )}
    </div>
  )
}
