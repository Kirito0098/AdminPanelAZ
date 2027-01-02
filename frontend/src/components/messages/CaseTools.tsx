import { useCallback, useEffect, useRef, useState } from 'react'
import { Activity, ArrowUpRight, Ellipsis, LockKeyhole, Paperclip, X, Zap } from 'lucide-react'
import { Link } from 'react-router-dom'
import { ApiError, extendUserAccess, getProvisioning, getUserPortalLink } from '@/api/client'
import { addMessageNote, listMessageNotes } from '@/api/messages'
import { formatDate, formatDateTime } from '@/lib/datetime'
import { formatBytes } from '@/lib/trafficFormat'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'
import type { UserProvisioningCard, UserProvisionSummary } from '@/types'
import CaseDiagnosis, { Connections } from './CaseDiagnosis'

export const STAGES = ['Новое', 'В работе', 'Ждём ответа', 'Решено']

export function useCaseProfile(id?: number) {
  const [card, setCard] = useState<UserProvisioningCard>()
  const [error, setError] = useState('')
  const seq = useRef(0)
  const reload = useCallback(async () => {
    const current = ++seq.current
    if (!id) return
    try {
      const result = await getProvisioning(id)
      if (current !== seq.current) return
      setError('')
      setCard(result)
    } catch (e) {
      if (current === seq.current)
        setError(e instanceof ApiError ? e.message : 'Карточка абонента недоступна')
    }
  }, [id])
  useEffect(() => {
    setError('')
    setCard(undefined)
    void reload()
    return () => {
      seq.current += 1
    }
  }, [reload])
  useIntervalWhenVisible(reload, 60_000, { enabled: !!id })
  return { card: card?.user.id === id ? card : undefined, error, reload }
}

export interface Support {
  username: string
  profile: ReturnType<typeof useCaseProfile>
  profileEnabled: boolean
  portalEnabled: boolean
  monitoringEnabled: boolean
  trafficEnabled: boolean
}

function usage(user: UserProvisionSummary) {
  const used = user.traffic_consumed_bytes == null ? '—' : formatBytes(user.traffic_consumed_bytes)
  return (
    used +
    (user.traffic_limit_bytes == null ? ' · без лимита' : ' из ' + formatBytes(user.traffic_limit_bytes))
  )
}

export function CasePresence({ profile }: Pick<Support, 'profile'>) {
  const user = profile.card?.user
  if (!user) return null
  return (
    <div className="case-presence" data-live={user.online}>
      {user.online == null ? 'Статус неизвестен' : user.online ? 'Онлайн' : 'Офлайн'}
      {' · '}
      {user.suspended_at
        ? 'доступ приостановлен'
        : user.access_until
          ? 'до ' + formatDate(user.access_until)
          : 'без срока'}
      <span> · {usage(user)}</span>
    </div>
  )
}

interface ToolsProps {
  userId: number
  support?: Support
  busy: boolean
  attach: (file: File) => void
  insert: (text: string) => boolean
}

type Panel = 'Шаблоны' | 'Заметки' | 'Действия' | 'Подключения' | 'Продлить доступ'
type Notes = Awaited<ReturnType<typeof listMessageNotes>>
const advice =
  'Скачайте конфигурацию для вашего устройства. Импортируйте файл в приложение VPN и включите подключение.'

export default function CaseTools({ userId, support, busy, attach, insert }: ToolsProps) {
  const modal = useRef<HTMLDialogElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  const [panel, setPanel] = useState<Panel>()
  const [feedback, setFeedback] = useState('')
  const [working, setWorking] = useState(false)
  const [days, setDays] = useState(30)
  const [note, setNote] = useState('')
  const [notes, setNotes] = useState<Notes>()
  const [diagnosis, setDiagnosis] = useState(false)
  const user = support?.profile.card?.user
  const name = support?.username
  const until = user?.access_until
  const templates = [
    ['Приветствие', 'Здравствуйте' + (name ? ', ' + name : '') + '! Чем могу помочь?'],
    ...(user
      ? [
          [
            'Срок доступа',
            user.suspended_at
              ? 'Ваш доступ приостановлен.'
              : until
                ? 'Дата окончания доступа — ' + formatDate(until) + '.'
                : 'Доступ без ограничения по сроку.',
          ],
        ]
      : []),
    ['Подключение', advice],
    [
      'Диагностика',
      'Уточните модель устройства и пришлите снимок ошибки. Скройте ключи, QR-коды и личные данные.',
    ],
  ]
  const run = async (fn: () => Promise<void>) => {
    if (working) return
    setWorking(true)
    setFeedback('')
    try {
      await fn()
    } catch (e) {
      setFeedback(e instanceof ApiError ? e.message : 'Не удалось выполнить действие. Повторите попытку.')
    } finally {
      setWorking(false)
    }
  }
  const show = (next: Panel) => {
    setPanel(next)
    setFeedback('')
    if (!modal.current?.open) modal.current?.showModal()
    if (next === 'Заметки') void run(async () => setNotes(await listMessageNotes(userId)))
  }
  const paste = (text: string) => {
    if (!insert(text)) return setFeedback('Сократите черновик, чтобы вставить текст.')
    modal.current?.close()
  }
  const portal = support?.portalEnabled && (
    <button
      className="case-choice"
      type="button"
      disabled={working}
      onClick={() =>
        void run(async () => {
          const link = await getUserPortalLink(userId)
          if (link.kind !== 'user' || link.user_id !== userId || link.revoked || !link.url) {
            setFeedback('Создайте ссылку в карточке абонента.')
            return
          }
          paste('Ваш личный портал — ' + link.url)
        })
      }
    >
      Вставить ссылку на портал
    </button>
  )

  return (
    <div className="case-tools">
      <div className="case-bar">
        <input
          type="file"
          hidden
          ref={picker}
          onChange={(e) => {
            const file = e.target.files?.[0]
            e.target.value = ''
            if (!file) return
            if (!file.size || file.size > 10 * 1024 * 1024) {
              setFeedback(file.size ? 'Файл больше 10 МБ' : 'Выберите непустой файл')
              return
            }
            setFeedback('')
            attach(file)
          }}
        />
        <button
          type="button"
          disabled={busy}
          title="Прикрепить файл до 10 МБ"
          aria-label="Прикрепить файл"
          onClick={() => picker.current?.click()}
        >
          <Paperclip size={16} />
        </button>
        {support?.profileEnabled && (
          <button
            type="button"
            title="Диагностика"
            aria-label="Диагностика"
            onClick={() => setDiagnosis(true)}
          >
            <Activity size={16} />
            <span>Диагностика</span>
          </button>
        )}
        <button
          type="button"
          aria-label="Шаблоны"
          title="Шаблоны"
          disabled={busy}
          onClick={() => show('Шаблоны')}
        >
          <Zap size={15} />
          <span>Шаблоны</span>
        </button>
        <button
          type="button"
          aria-label="Заметки"
          title="Заметки"
          disabled={busy}
          onClick={() => show('Заметки')}
        >
          <LockKeyhole size={15} />
          <span>Заметки</span>
          {!!notes?.length && <b>{notes.length}</b>}
        </button>
        {support && (
          <button
            type="button"
            aria-label="Действия"
            title="Действия"
            disabled={busy}
            onClick={() => show('Действия')}
          >
            <Ellipsis size={18} />
            <span>Действия</span>
          </button>
        )}
      </div>
      {diagnosis && support && <CaseDiagnosis support={support} close={() => setDiagnosis(false)} />}
      {!panel && feedback && <p role="status">{feedback}</p>}
      <dialog
        className="case-modal"
        aria-label={panel}
        ref={modal}
        onClose={() => {
          setPanel(undefined)
          setFeedback('')
        }}
        onCancel={(event) => {
          if (working) event.preventDefault()
        }}
        onClick={(event) => {
          if (!working && event.target === modal.current) modal.current.close()
        }}
      >
        <div>
          <div className="case-title">
            <strong>
              {panel}
              {name && ' · ' + name}
            </strong>
            <button
              type="button"
              aria-label="Закрыть"
              disabled={working}
              onClick={() => modal.current?.close()}
            >
              <X size={18} />
            </button>
          </div>
          {panel === 'Шаблоны' && (
            <>
              {templates.map(([title, text]) => (
                <button
                  key={title}
                  type="button"
                  disabled={working}
                  className="case-choice"
                  onClick={() => paste(text)}
                >
                  <strong>{title}</strong>
                  {text}
                </button>
              ))}
              {portal}
            </>
          )}
          {panel === 'Заметки' && (
            <>
              <p>Только для администраторов. Абонент не увидит эти записи.</p>
              <textarea
                aria-label="Внутренняя заметка"
                placeholder="Что важно знать коллегам?"
                rows={3}
                maxLength={1500}
                value={note}
                disabled={working}
                onChange={(e) => setNote(e.target.value)}
              />
              <button
                type="button"
                className="case-save"
                disabled={working || !note.trim()}
                onClick={() =>
                  void run(async () => {
                    const result = await addMessageNote(userId, note.trim())
                    setNotes((prev) => [result, ...(prev ?? [])])
                    setNote('')
                  })
                }
              >
                Добавить заметку
              </button>
              {notes?.map((row) => (
                <article key={row.id}>
                  <small>
                    {row.author} · {formatDateTime(row.created_at)}
                  </small>
                  {row.text}
                </article>
              ))}
            </>
          )}
          {panel === 'Действия' && support && (
            <>
              {support.profile.error && <p role="status">{support.profile.error}</p>}
              {user && (
                <>
                  <p>
                    Доступ · {until ? formatDate(until) : 'без срока'}
                    <br />
                    Трафик · {usage(user)}
                  </p>
                  <button type="button" className="case-choice" onClick={() => show('Подключения')}>
                    Подключения
                  </button>
                  {until && (
                    <button type="button" className="case-choice" onClick={() => show('Продлить доступ')}>
                      Продлить доступ
                    </button>
                  )}
                </>
              )}
              <button type="button" className="case-choice" onClick={() => paste(advice)}>
                Вставить инструкцию
              </button>
              {portal}
              {support.profileEnabled && (
                <Link className="case-choice" to={'/users/' + userId} state={{ fromMessages: true }}>
                  Профиль абонента <ArrowUpRight size={14} />
                </Link>
              )}
            </>
          )}
          {panel === 'Продлить доступ' && support && (
            <>
              <p>Текущий срок · {formatDate(until)}</p>
              <select
                aria-label="Срок продления"
                value={days}
                disabled={working}
                onChange={(e) => setDays(Number(e.target.value))}
              >
                {[7, 14, 30, 90].map((n) => (
                  <option key={n} value={n}>
                    {n} дней
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="case-save"
                disabled={working || !until}
                onClick={() =>
                  void run(async () => {
                    const updated = await extendUserAccess(userId, days)
                    await support.profile.reload()
                    show('Действия')
                    setFeedback('Доступ продлён до ' + formatDate(updated.access_until))
                  })
                }
              >
                Продлить на {days} дней
              </button>
            </>
          )}
          {panel === 'Подключения' && support && <Connections support={support} />}
          {(panel === 'Подключения' || panel === 'Продлить доступ') && (
            <button type="button" disabled={working} onClick={() => show('Действия')}>
              Назад к действиям
            </button>
          )}
          {working && <p role="status">Загрузка…</p>}
          {feedback && <p role="status">{feedback}</p>}
        </div>
      </dialog>
    </div>
  )
}
