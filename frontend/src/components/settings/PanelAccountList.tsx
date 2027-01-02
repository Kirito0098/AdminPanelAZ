import { useEffect, useMemo, useState, type CSSProperties, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  ArrowDownUp,
  ChevronLeft,
  ChevronRight,
  Columns3,
  History,
  KeyRound,
  Monitor,
  MoreHorizontal,
  Pencil,
  Plus,
  Search,
  ShieldCheck,
  Trash2,
} from 'lucide-react'
import { getUserHistory, getActiveWebSessions, revokeActiveWebSession, ApiError } from '@/api/client'
import AppDialog from '@/components/shared/AppDialog'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { webSessionRevokeConfirm } from '@/lib/webSessionConfirm'
import { formatDateTime } from '@/lib/datetime'
import { createStorage } from '@/lib/safeStorage'
import { apiBase } from '@/lib/panelBase'
import { actionLogLabel } from '@/lib/actionLogLabels'
import type { User, UserHistoryEntry, ActiveWebSession } from '@/types'
import { ROLE_LABELS } from './settingsLabels'
import PasswordChangePolicyRow from './PasswordChangePolicyRow'
import './panelAccounts.css'

const fields = [
  ['role', 'Роль'],
  ['state', 'Состояние'],
  ['created', 'Создана'],
  ['sessions', 'Сессии'],
  ['totp', '2FA'],
  ['telegram', 'Telegram'],
] as const
type Column = (typeof fields)[number][0]
const size = 15
type Props = {
  users: User[]
  loading: boolean
  error?: string | null
  reload?: () => void
  current?: number
  create: () => void
  edit: (user: User) => void
  remove: (id: number, name: string) => void
  subscribers: boolean
}
function status(user: User) {
  return !user.is_active
    ? 'Отключена'
    : user.panel_login_enabled === false
      ? 'Вход закрыт'
      : user.must_change_password
        ? 'Смена пароля'
        : 'Активна'
}

function AccountHistory({ id }: { id: number }) {
  const [rows, setRows] = useState<UserHistoryEntry[] | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let live = true
    getUserHistory(id)
      .then((list) => {
        if (live) setRows(list)
      })
      .catch(() => {
        if (live) setFailed(true)
      })
    return () => {
      live = false
    }
  }, [id])
  if (failed) return <p role="alert">Не удалось загрузить историю.</p>
  if (!rows) return <p role="status">Загрузка…</p>
  return (
    <div className="pa-history">
      {!rows.length
        ? 'Нет записей'
        : rows.map((row) => (
            <div key={row.id}>
              <History size={15} />
              <span>
                {actionLogLabel(row.action)}
                <small>
                  {formatDateTime(row.created_at)} · {row.actor_username || 'Система'}
                </small>
                {row.details && <small>{row.details}</small>}
              </span>
            </div>
          ))}
    </div>
  )
}

export default function PanelAccountList({
  users,
  loading,
  error,
  reload,
  current,
  create,
  edit,
  remove,
  subscribers,
}: Props) {
  const prefs = useMemo(() => {
    if (current == null) return null
    const key = `panel-accounts:${apiBase}:${current}`
    return { local: createStorage(key), tab: createStorage(key, 'sessionStorage') }
  }, [current])
  const [query, search] = useState(() => prefs?.tab.read('query') ?? '')
  const [role, setRole] = useState('')
  const [state, setState] = useState('')
  const [order, sort] = useState('id')
  const [reverse, flip] = useState(false)
  const [page, move] = useState(0)
  const [columns, show] = useState<Column[]>(() => {
    const saved = prefs?.local.read('columns')?.split(',')
    const valid = fields.map(([id]) => id).filter((id) => saved?.includes(id))
    return valid.length ? valid : ['role', 'state', 'created', 'sessions']
  })
  const [view, setView] = useState<{ type: 'sessions' | 'history'; user: User } | null>(null)
  const [policy, setPolicy] = useState(false)
  const [sessions, setSessions] = useState<ActiveWebSession[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [refresh, request] = useState(0)
  const { confirm, dialogProps } = useConfirmDialog()
  const { success, error: notifyError } = useNotifications()
  useEffect(() => {
    let live = true
    setFailed(false)
    setSessions(null)
    getActiveWebSessions()
      .then((data) => {
        if (live) setSessions(data)
      })
      .catch(() => {
        if (live) setFailed(true)
      })
    return () => {
      live = false
    }
  }, [refresh, users])
  const byName = useMemo(() => {
    const grouped = new Map<string, ActiveWebSession[]>()
    for (const session of sessions ?? []) {
      const group = grouped.get(session.username) ?? []
      group.push(session)
      grouped.set(session.username, group)
    }
    return grouped
  }, [sessions])
  const active = (u: User) => byName.get(u.username) ?? []
  const accounts = users.filter((u) =>
    state === 'hidden' ? u.panel_login_enabled === false : u.role === 'admin' || u.panel_login_enabled,
  )
  const q = query.toLowerCase().trim()
  const matches = accounts.filter(
    (u) =>
      (!role || u.role === role) &&
      (!state || state === 'hidden' || status(u) === state) &&
      [u.id, u.username, ROLE_LABELS[u.role], u.telegram_id].join(' ').toLowerCase().includes(q),
  )
  matches.sort((a, b) => {
    const dir = reverse ? -1 : 1
    const diff =
      order === 'name'
        ? a.username.localeCompare(b.username, 'ru', { numeric: true })
        : order === 'created'
          ? Date.parse(b.created_at) - Date.parse(a.created_at)
          : order === 'sessions'
            ? active(b).length - active(a).length
            : order === 'role'
              ? a.role.localeCompare(b.role)
              : order === 'state'
                ? status(a).localeCompare(status(b))
                : a.id - b.id
    return dir * (diff || a.id - b.id)
  })
  const index = Math.min(page, Math.max(0, Math.ceil(matches.length / size) - 1))
  const start = index * size
  const shown = fields.filter(([k]) => columns.includes(k))
  const inspect = (user: User, type: 'history' | 'sessions') => {
    if (type === 'sessions') request((x) => x + 1)
    setView({ user, type })
  }
  const revoke = (session: ActiveWebSession) =>
    confirm({
      ...webSessionRevokeConfirm(session),
      destructive: true,
      onConfirm: async () => {
        try {
          await revokeActiveWebSession(session.session_id)
          success('Сессия завершена')
          request((x) => x + 1)
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Не удалось завершить сессию')
        }
      },
    })
  return (
    <div className="pa">
      <div className="pa-top">
        <span>
          Учётных записей <b>{accounts.length}</b> <i /> Администраторов{' '}
          <b>{accounts.filter((u) => u.role === 'admin').length}</b>
        </span>
        <Button variant="outline" onClick={() => setPolicy(true)}>
          <KeyRound size={15} />
          Правило пароля
        </Button>
        <Button onClick={create}>
          <Plus size={16} />
          Создать
        </Button>
      </div>
      <section
        style={
          { '--pa-cols': 'minmax(135px,1.35fr) repeat(' + shown.length + ', minmax(0,1fr)) 36px' } as CSSProperties
        }
      >
        <div className="pa-tools">
          <label className="sh-search relative">
            <Search className="absolute left-3 top-3" size={16} />
            <Input
              type="search"
              className="pl-9"
              aria-label="Поиск пользователей"
              placeholder="Логин, ID или Telegram"
              value={query}
              onChange={(e) => {
                search(e.target.value)
                prefs?.tab.write('query', e.target.value)
                move(0)
              }}
            />
          </label>
          <select
            aria-label="Роль"
            value={role}
            onChange={(e) => {
              setRole(e.target.value)
              move(0)
            }}
          >
            <option value="">Все роли</option>
            <option value="admin">Администратор</option>
            <option value="user">Пользователь</option>
          </select>
          <select
            aria-label="Состояние"
            value={state}
            onChange={(e) => {
              setState(e.target.value)
              move(0)
            }}
          >
            <option value="">В панели</option>
            <option>Активна</option>
            <option>Отключена</option>
            <option value="hidden">Вход отключён</option>
            <option>Смена пароля</option>
          </select>
          <div className="pa-sort">
            <select
              aria-label="Сортировка"
              value={order}
              onChange={(e) => {
                sort(e.target.value)
                move(0)
              }}
            >
              <option value="id">По умолчанию</option>
              <option value="name">По логину</option>
              <option value="role">По роли</option>
              <option value="state">По состоянию</option>
              <option value="created">По созданию</option>
              <option disabled={!sessions} value="sessions">
                По сессиям
              </option>
            </select>
            <button
              aria-label="Обратить сортировку"
              aria-pressed={reverse}
              onClick={() => {
                flip(!reverse)
                move(0)
              }}
            >
              <ArrowDownUp size={16} />
            </button>
          </div>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button className="pa-columns" title="Столбцы" aria-label="Столбцы">
                <Columns3 size={16} />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="pa-menu">
              {fields.map(([id, label]) => (
                <DropdownMenuItem
                  key={id}
                  disabled={columns.length === 1 && columns.includes(id)}
                  onSelect={(e) => {
                    e.preventDefault()
                    const next = columns.includes(id) ? columns.filter((x) => x !== id) : [...columns, id]
                    show(next)
                    prefs?.local.write('columns', next.join(','))
                  }}
                >
                  <input readOnly tabIndex={-1} type="checkbox" checked={columns.includes(id)} />
                  {label}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        {error ? (
          <div className="pa-empty" role="alert">
            {error}
            <Button variant="outline" onClick={reload}>
              Повторить
            </Button>
          </div>
        ) : loading ? (
          <div className="pa-empty" role="status">
            Загрузка…
          </div>
        ) : !matches.length ? (
          <div className="pa-empty">Нет подходящих записей</div>
        ) : (
          <>
            <div className="pa-line pa-head">
              <span>Учётная запись</span>
              {shown.map(([k, label]) => (
                <span key={k}>{label}</span>
              ))}
            </div>
            {matches.slice(start, start + size).map((u) => {
              const me = u.id === current,
                admin = u.role === 'admin'
              const values: Record<Column, ReactNode> = {
                role: ROLE_LABELS[u.role],
                created: formatDateTime(u.created_at),
                sessions: (
                  <button
                    className="pa-session"
                    aria-label={'Сессии ' + u.username}
                    onClick={() => inspect(u, 'sessions')}
                  >
                    <Monitor size={14} />
                    {sessions ? active(u).length : '—'}
                  </button>
                ),
                totp: (
                  <span className="pa-2fa" data-on={u.totp_enabled}>
                    {u.totp_enabled == null ? '—' : u.totp_enabled ? 'Включена' : 'Выключена'}
                  </span>
                ),
                telegram: u.telegram_id || '—',
                state: (
                  <span className="pa-badge" data-status={status(u)}>
                    {status(u)}
                  </span>
                ),
              }
              return (
                <div className="pa-line pa-account" key={u.id}>
                  <button className="pa-name" aria-label={`Изменить ${u.username}`} onClick={() => edit(u)}>
                    <span className="pa-avatar" data-admin={admin}>
                      {admin ? <ShieldCheck size={18} /> : u.username[0]?.toUpperCase()}
                    </span>
                    <span>
                      <b>{u.username}</b>
                      <small>
                        ID {u.id}
                        {me ? ' · Вы' : ''}
                      </small>
                    </span>
                  </button>
                  {shown.map(([id, label]) => (
                    <div className={'pa-value pa-v-' + id} key={id}>
                      <small>{label}</small>
                      {values[id]}
                    </div>
                  ))}
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <button className="pa-more" aria-label={'Действия · ' + u.username}>
                        <MoreHorizontal size={17} />
                      </button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent className="pa-menu" align="end">
                      <DropdownMenuItem onSelect={() => edit(u)}>
                        <Pencil />
                        Изменить
                      </DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => inspect(u, 'sessions')}>
                        <Monitor />
                        Веб-сессии
                      </DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => inspect(u, 'history')}>
                        <History />
                        История
                      </DropdownMenuItem>
                      {me && (
                        <DropdownMenuItem asChild>
                          <Link to="/settings/personal">
                            <KeyRound />
                            Мой профиль
                          </Link>
                        </DropdownMenuItem>
                      )}
                      {subscribers && !admin && (
                        <DropdownMenuItem asChild>
                          <Link to={'/users/' + u.id}>Открыть абонента</Link>
                        </DropdownMenuItem>
                      )}
                      {!me && current != null && (
                        <DropdownMenuItem className="text-destructive" onSelect={() => remove(u.id, u.username)}>
                          <Trash2 />
                          Удалить
                        </DropdownMenuItem>
                      )}
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>
              )
            })}
            <footer>
              <span>
                {start + 1}–{Math.min(start + size, matches.length)} из {matches.length}
              </span>
              <button aria-label="Предыдущая страница" disabled={!index} onClick={() => move(index - 1)}>
                <ChevronLeft size={16} />
              </button>
              <button
                aria-label="Следующая страница"
                disabled={start + size >= matches.length}
                onClick={() => move(index + 1)}
              >
                <ChevronRight size={16} />
              </button>
            </footer>
          </>
        )}
      </section>
      {subscribers && (
        <p className="pa-link">
          Конфигурации и квоты VPN <Link to="/users">Абоненты →</Link>
        </p>
      )}
      {policy && (
        <AppDialog open onOpenChange={setPolicy} title="Правило пароля">
          <PasswordChangePolicyRow />
        </AppDialog>
      )}
      {view && (
        <AppDialog
          open
          title={(view.type === 'history' ? 'История · ' : 'Веб-сессии · ') + view.user.username}
          className="pa-dialog"
          onOpenChange={(v) => {
            if (!v) setView(null)
          }}
        >
          {view.type === 'history' ? (
            <AccountHistory id={view.user.id} />
          ) : failed ? (
            <p role="alert">
              Сессии недоступны.{' '}
              <Button variant="outline" onClick={() => request((x) => x + 1)}>
                Повторить
              </Button>
            </p>
          ) : !sessions ? (
            <p>Загрузка…</p>
          ) : !active(view.user).length ? (
            <p>Нет активных сессий</p>
          ) : (
            <div className="pa-sessions">
              {active(view.user).map((row) => (
                <div key={row.session_id}>
                  <span>
                    {row.user_agent || 'Устройство неизвестно'}
                    <small>
                      {row.remote_addr} · {formatDateTime(row.last_seen_at)}
                    </small>
                  </span>
                  {row.is_current ? (
                    <small>Текущая</small>
                  ) : (
                    <Button variant="outline" size="sm" onClick={() => revoke(row)}>
                      Завершить
                    </Button>
                  )}
                </div>
              ))}
            </div>
          )}
        </AppDialog>
      )}
      <ConfirmDialogHost dialogProps={dialogProps} />
    </div>
  )
}
