import { useNotificationCenter } from '@/context/NotificationCenterContext'
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { Activity, AlertTriangle, Bell, CalendarClock, ChevronRight, Clock, RefreshCw, Send } from 'lucide-react'
import {
  ApiError,
  getAdminNotifySettings,
  getAlertRules,
  getMonitorSettings,
  updateAdminNotifySettings,
} from '@/api/client'
import {
  fetchNotifications,
  fetchBellNotifyAdmins,
  type NotificationItem,
  type BellNotifyAdmin,
} from '@/api/notifications'
import { CATEGORY_LABEL } from '@/components/notifications/labels'
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogFooter } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { formatDateTime, parseTimestamp } from '@/lib/datetime'
import type { AdminNotifySettings } from '@/types'
import NocScheduleCard from './NocScheduleCard'
import DeliverySchedule from './DeliverySchedule'
import './monitoring.css'
import './alertHub.css'

const filters = [
  ['', 'События'],
  ['unread', 'Не прочитано'],
  ['error', 'Ошибки'],
  ['later', 'Отложено'],
]
const levels: Record<string, string> = { error: 'Ошибка', warning: 'Предупреждение', info: 'Информация' }
const signs: Record<string, string> = { gt: '>', gte: '≥', lt: '<', lte: '≤', eq: '=' }
const matches = (item: NotificationItem, id: string) =>
  id === 'unread'
    ? !item.state.read
    : id === 'later'
      ? (parseTimestamp(item.state.snoozed_until)?.getTime() ?? 0) > Date.now()
      : id === 'error'
        ? item.level === 'error'
        : true

type Rule = {
  name: string
  event: string
  operator: string
  threshold: number
  enabled: boolean
  cooldown: number
  last?: string | null
}
type Plan = { rules: Rule[]; admins: BellNotifyAdmin[]; tg: AdminNotifySettings | null }

function Probe({ close, monitoring }: { close: () => void; monitoring: boolean }) {
  const { isEnabled } = useFeatureModules()
  const [plan, setPlan] = useState<Plan>()
  const [error, fail] = useState('')
  const [index, select] = useState(0)
  const [reading, enter] = useState('')
  useEffect(() => {
    let current = true
    Promise.all([
      fetchBellNotifyAdmins(),
      isEnabled('telegram') ? getAdminNotifySettings() : null,
      monitoring ? getMonitorSettings() : null,
      monitoring && isEnabled('alert_rules') ? getAlertRules() : [],
    ])
      .then(([admins, tg, settings, extra]) => {
        if (!current) return
        const rules: Rule[] = extra.map((r) => ({
          name: r.name,
          event: 'alert_rule',
          operator: r.operator,
          threshold: r.threshold,
          enabled: r.enabled,
          cooldown: r.cooldown_minutes,
          last: r.last_triggered_at,
        }))
        if (settings)
          rules.unshift(
            {
              name: 'Процессор',
              event: 'high_cpu',
              threshold: settings.cpu_threshold,
              operator: 'gte',
              enabled: true,
              cooldown: settings.cooldown_minutes,
            },
            {
              name: 'Память',
              event: 'high_ram',
              threshold: settings.ram_threshold,
              operator: 'gte',
              enabled: true,
              cooldown: settings.cooldown_minutes,
            },
          )
        setPlan({ admins, tg, rules })
      })
      .catch((err) => {
        if (current) fail(err instanceof ApiError ? err.message : 'Не удалось получить условия доставки')
      })
    return () => {
      current = false
    }
  }, [monitoring, isEnabled])
  const rule = plan?.rules[index]
  const n = rule?.threshold ?? 0
  const op = rule?.operator || 'gte'
  const value = reading === '' ? Math.max(0, n + (op === 'gt' ? 1 : op === 'lt' ? -1 : 0)) : +reading
  const invalid = !Number.isFinite(value) || value < 0 || value > (rule?.event === 'alert_rule' ? 1e9 : 100)
  const matched = (
    { gt: value > n, gte: value >= n, lt: value < n, lte: value <= n, eq: value === n } as Record<string, boolean>
  )[op]
  const last = parseTimestamp(rule?.last)?.getTime()
  const reason = !rule?.enabled
    ? 'Правило выключено'
    : !matched
      ? 'Условие не выполнено'
      : last && Date.now() - last < rule.cooldown * 60000
        ? 'Пауза между повторами'
        : ''
  const tg = plan?.tg
  const tgReason = !tg
    ? 'Модуль выключен'
    : !tg.bot_token_set
      ? 'Не задан токен бота'
      : !tg.notify_enabled
        ? 'Уведомления выключены'
        : !tg.events.find((e) => e.key === rule?.event)?.enabled
          ? 'Событие выключено'
          : tg.recipient_user_ids_all
            ? 'Все привязанные администраторы'
            : tg.recipient_user_ids.length
              ? 'Выбрано получателей · ' + tg.recipient_user_ids.length
              : 'Нет получателей'
  return (
    <Dialog open onOpenChange={(v) => !v && close()}>
      <DialogContent className="rnotify-dialog ah-dialog">
        <DialogTitle>Проверка доставки</DialogTitle>
        <DialogDescription>
          Предпросмотр по сохранённым условиям и подпискам. Сообщения не отправляются.
        </DialogDescription>
        {error ||
          (!plan ? (
            'Загрузка…'
          ) : !rule ? (
            'Нет доступных правил'
          ) : (
            <>
              <label>
                Правило
                <select
                  value={index}
                  onChange={(e) => {
                    select(+e.target.value)
                    enter('')
                  }}
                >
                  {plan.rules.map((r, i) => (
                    <option key={i} value={i}>
                      {r.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Значение{rule.event !== 'alert_rule' && ', %'}
                <input
                  type="number"
                  min={0}
                  value={reading}
                  placeholder={String(value)}
                  aria-invalid={invalid}
                  onChange={(e) => enter(e.target.value)}
                />
              </label>
              {invalid ? (
                <p role="alert">Проверьте значение.</p>
              ) : (
                <>
                  <small>
                    {value} {signs[op]} {n} · пауза {rule.cooldown} мин
                  </small>
                  <b>{reason || 'Условие выполнено'}</b>
                  <div className="ah-line">
                    <span>Панель</span>
                    <b>
                      {reason ||
                        plan.admins
                          .filter((a) => a.categories.services)
                          .map((a) => a.username)
                          .join(', ') ||
                        'Нет подписок'}
                    </b>
                  </div>
                  <div className="ah-line">
                    <span>Telegram</span>
                    <b>{reason || tgReason}</b>
                  </div>
                  <small>
                    Фактическая отправка зависит от длительности превышения и личных настроек администраторов.
                  </small>
                </>
              )}
              <Link to="/settings/panel_notify" onClick={close}>
                Проверить подписки
              </Link>
              {tg && (
                <Link to="/telegram?tab=notify" onClick={close}>
                  Настроить Telegram
                </Link>
              )}
            </>
          ))}
        <DialogFooter>
          <Button variant="outline" onClick={close}>
            Закрыть
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function Schedule() {
  const readonly = useHaReplicaReadonly()
  const { isEnabled } = useFeatureModules()
  const [saved, save] = useState<number>()
  const [seconds, setSeconds] = useState('')
  const [error, fail] = useState('')
  const [busy, wait] = useState(false)
  const dirty = saved != null && +seconds !== saved
  useUnsavedGuard(dirty)
  const telegram = isEnabled('telegram')
  useEffect(() => {
    if (!telegram) return
    let current = true
    getAdminNotifySettings()
      .then((data) => {
        if (current) {
          save(data.node_offline_grace_seconds)
          setSeconds(String(data.node_offline_grace_seconds))
        }
      })
      .catch((err) => {
        if (current) fail(err instanceof ApiError ? err.message : 'Не удалось получить расписание')
      })
    return () => {
      current = false
    }
  }, [telegram])
  async function submit() {
    wait(true)
    fail('')
    try {
      const result = await updateAdminNotifySettings({ node_offline_grace_seconds: +seconds })
      save(result.node_offline_grace_seconds)
      setSeconds(String(result.node_offline_grace_seconds))
    } catch (err) {
      fail(err instanceof ApiError ? err.message : 'Не удалось сохранить задержку')
    } finally {
      wait(false)
    }
  }
  const invalid = !Number.isInteger(+seconds) || +seconds < 60 || +seconds > 86400
  return (
    <div className="ah-cols ah-schedule">
      <fieldset disabled={readonly}>
        <NocScheduleCard />
      </fieldset>
      {telegram && (
        <section>
          <h2>
            <CalendarClock />
            Недоступность узла
          </h2>
          <small>
            При кратковременном сбое уведомление не отправляется. Задайте время ожидания перед первым оповещением.
          </small>
          <fieldset disabled={readonly || busy || saved == null}>
            <label>
              Задержка, секунды
              <input type="number" min={60} max={86400} value={seconds} onChange={(e) => setSeconds(e.target.value)} />
            </label>
            <div className="rnotify-options">
              {[60, 180, 300, 600].map((n) => (
                <button key={n} aria-pressed={+seconds === n} onClick={() => setSeconds(String(n))}>
                  {n / 60} мин
                </button>
              ))}
            </div>
          </fieldset>
          {error && <p role="alert">{error}</p>}
          <div className="ah-line">
            <small>{saved == null ? '' : invalid ? 'От 60 до 86 400 секунд' : 'Сейчас · ' + saved + ' с'}</small>
            <Button disabled={readonly || !dirty || invalid || busy} onClick={() => void submit()}>
              Сохранить
            </Button>
          </div>
        </section>
      )}
    </div>
  )
}

function HistoryActions({
  item,
  changed,
}: {
  item: NotificationItem
  changed: (state: NotificationItem['state']) => void
}) {
  const { setState } = useNotificationCenter()
  const readonly = useHaReplicaReadonly()
  const [pending, setPending] = useState(false)
  const later = matches(item, 'later')
  async function apply(patch: Parameters<typeof setState>[1]) {
    setPending(true)
    try {
      await setState(item.id, patch, changed)
    } finally {
      setPending(false)
    }
  }
  if (readonly) return null
  return (
    <div className="flex flex-wrap gap-2">
      <Button size="sm" variant="outline" disabled={pending} onClick={() => void apply({ read: !item.state.read })}>
        {item.state.read ? 'Отметить непрочитанным' : 'Прочитано'}
      </Button>
      <Button
        size="sm"
        variant="outline"
        disabled={pending}
        onClick={() => void apply({ snoozed_until: later ? null : new Date(Date.now() + 3600000).toISOString() })}
      >
        {later ? 'Вернуть сейчас' : 'Отложить на час'}
      </Button>
    </div>
  )
}

export default function AlertHub({ children }: { children: ReactNode }) {
  const { isSettingsTabEnabled } = useFeatureModules()
  const monitoring = isSettingsTabEnabled('monitoring')
  const location = useLocation()
  const params = new URLSearchParams(location.search)
  const view = params.get('view')
  const tab =
    view === 'schedule' || view === 'history' ? view : location.pathname.endsWith('panel_notify') ? 'people' : 'rules'
  const home = monitoring ? '/settings/monitoring' : '/settings/panel_notify'
  const history = home + '?view=history'
  const filter = params.get('result') || ''
  const [rows, setRows] = useState<NotificationItem[]>()
  const [query, search] = useState('')
  const [category, select] = useState('')
  const [error, fail] = useState('')
  const [busy, wait] = useState(false)
  const [more, setMore] = useState(false)
  const [probe, show] = useState(false)
  const load = useCallback(async (before?: number) => {
    wait(true)
    fail('')
    try {
      const { items } = await fetchNotifications({ limit: 100, before_id: before })
      setRows((prev) => (before ? [...(prev || []), ...items] : items))
      setMore(items.length === 100)
    } catch (err) {
      fail(err instanceof ApiError ? err.message : 'Не удалось загрузить уведомления')
    } finally {
      wait(false)
    }
  }, [])
  useEffect(() => {
    void load()
  }, [load])
  const recent = rows?.filter((item) => (parseTimestamp(item.created_at)?.getTime() || 0) > Date.now() - 86400000)
  const visible = rows?.filter(
    (item) =>
      matches(item, filter) &&
      (!category || category === item.category) &&
      (item.title + ' ' + item.message).toLowerCase().includes(query.trim().toLowerCase()),
  )
  const tabs = [
    ...(monitoring ? [['rules', 'Правила', home]] : []),
    ['people', 'Получатели', '/settings/panel_notify'],
    ['schedule', 'Расписание', home + '?view=schedule'],
    ['history', 'История', history],
  ]
  return (
    <div className="rnotify ah">
      <section className="ah-overview">
        <div className="ah-line">
          <h2>
            <Activity />
            За последние 24 часа
          </h2>
          {monitoring && (
            <Button variant="outline" onClick={() => show(true)}>
              <Send size={14} />
              Проверить доставку
            </Button>
          )}
        </div>
        <div className="ah-summary">
          {filters.map(([id, text], i) => {
            const Icon = [Bell, Activity, AlertTriangle, Clock][i]
            return (
              <Link
                key={id}
                to={history + (id ? '&result=' + id : '')}
                aria-current={tab === 'history' && filter === id ? 'true' : undefined}
                onClick={() => {
                  search('')
                  select('')
                }}
              >
                <Icon size={18} data-result={id} />
                <span>{text}</span>
                <b>{recent?.filter((x) => matches(x, id)).length ?? '—'}</b>
              </Link>
            )
          })}
        </div>
        <small>
          Личная лента панели{more && recent?.length === rows?.length && ' · учтены только загруженные события'}
        </small>
        {error && (
          <div className="ah-line" role="alert">
            {error}
            <Button disabled={busy} variant="outline" onClick={() => void load()}>
              Повторить
            </Button>
          </div>
        )}
      </section>
      <nav aria-label="Уведомления">
        {tabs.map(([id, text, url]) => (
          <Link key={id} to={url} aria-current={tab === id ? 'page' : undefined}>
            {text}
          </Link>
        ))}
      </nav>
      {tab === 'schedule' ? (
        <>
          <DeliverySchedule />
          <Schedule />
        </>
      ) : tab === 'history' ? (
        <section>
          <div className="ah-line">
            <h2>
              <Bell />
              История уведомлений · {visible?.length ?? '—'}
            </h2>
            <Button variant="outline" disabled={busy} onClick={() => void load()}>
              <RefreshCw size={15} />
              Обновить
            </Button>
          </div>
          <div className="ah-filters">
            <input
              aria-label="Поиск по истории"
              placeholder="Заголовок или текст"
              value={query}
              onChange={(e) => search(e.target.value)}
            />
            <select aria-label="Категория" value={category} onChange={(e) => select(e.target.value)}>
              <option value="">Все категории</option>
              {Object.entries(CATEGORY_LABEL).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
            <small>{filters.find(([id]) => id === filter)?.[1] || 'Все события'}</small>
          </div>
          {visible?.map((item) => (
            <details className="ah-event" key={item.id}>
              <summary>
                <ChevronRight size={14} />
                <small>{formatDateTime(item.created_at)}</small>
                <b>{item.title}</b>
                <span>{CATEGORY_LABEL[item.category]}</span>
                <span data-result={item.level}>{levels[item.level] || item.level}</span>
              </summary>
              <p>{item.message}</p>
              {item.details?.map(({ label, value }, index) => (
                <div key={index} className="ah-detail">
                  <small>{label}</small>
                  <b>{value}</b>
                </div>
              ))}
              <small>
                {item.state.read ? 'Прочитано' : 'Не прочитано'}
                {matches(item, 'later') &&
                  item.state.snoozed_until &&
                  ' · Отложено до ' + formatDateTime(item.state.snoozed_until)}
              </small>
              <HistoryActions
                item={item}
                changed={(state) =>
                  setRows((prev) => prev?.map((row) => (row.id === item.id ? { ...row, state } : row)))
                }
              />
            </details>
          ))}
          {!busy && !visible?.length && !error && <small>Нет совпадений</small>}
          {busy && <small role="status">Загрузка…</small>}
          {more && rows?.length && (
            <Button variant="outline" disabled={busy} onClick={() => void load(rows[rows.length - 1].id)}>
              Показать ещё
            </Button>
          )}
        </section>
      ) : (
        children
      )}
      {probe && <Probe monitoring={monitoring} close={() => show(false)} />}
    </div>
  )
}
