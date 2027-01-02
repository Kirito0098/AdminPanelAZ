import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useNavigate } from 'react-router-dom'
import { ArrowLeft, ChevronRight, History, Search, X } from 'lucide-react'
import {
  ApiError, changeIncident, getIncident, getIncidentHistory,
  type IncidentAction, type IncidentDetails, type IncidentTicket,
} from '@/api/client'
import { formatDateTime, parseTimestamp } from '@/lib/datetime'
import './IncidentJournal.css'

export function ticketStatus(row: IncidentTicket) {
  return row.resolved_at ? 'Решён' : row.assignee ? 'В работе' : 'Новый'
}

function elapsed(row: IncidentTicket) {
  const end = parseTimestamp(row.resolved_at)?.getTime() ?? Date.now()
  const start = parseTimestamp(row.opened_at)?.getTime() ?? end
  const minutes = Math.max(0, Math.floor((end - start) / 60000))
  if (!minutes) return 'меньше минуты'
  return (minutes >= 60 ? Math.floor(minutes / 60) + ' ч ' : '') + (minutes % 60) + ' мин'
}

function Status({ row }: { row: IncidentTicket }) {
  return <span className="ij-status" data-status={ticketStatus(row)}>{ticketStatus(row)}</span>
}

function Details({ id, refresh, note, setNote, writing, setWriting, close }: {
  id: number
  refresh: () => void
  note: string
  setNote: (value: string) => void
  writing: boolean
  setWriting: (value: boolean) => void
  close: () => void
}) {
  const [row, setRow] = useState<IncidentDetails>()
  const [loading, setLoading] = useState(false)
  const busy = loading || writing
  const [conflict, setConflict] = useState<'stale' | 'refreshed'>()
  const blocked = busy || conflict === 'stale'
  const [error, setError] = useState('')
  const notice = useRef<HTMLDivElement>(null)
  const [attempt, retry] = useState(0)
  useLayoutEffect(() => {
    if (busy) return
    const target = notice.current
    if (!target) return
    const dialog = target.closest('dialog')
    if (dialog) dialog.scrollTop = 0
    target.focus({ preventScroll: true })
  }, [busy, error, conflict])
  useEffect(() => {
    let current = true
    setLoading(true)
    setError('')
    void getIncident(id)
      .then(data => {
        if (!current) return
        setRow(data)
        setConflict(previous => previous === 'stale' ? 'refreshed' : undefined)
      })
      .catch(() => { if (current) setError('Не удалось загрузить инцидент') })
      .finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [id, attempt])
  async function change(action: IncidentAction, text = '') {
    if (!row || blocked) return
    setWriting(true)
    setConflict(undefined)
    setError('')
    try {
      setRow(await changeIncident(row, action, text))
      if (action === 'comment') setNote('')
      refresh()
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setConflict('stale')
      setError(e instanceof ApiError ? e.message : 'Изменение не сохранено')
    } finally {
      setWriting(false)
    }
  }

  return <div className="ij-detail">
    {error && <div ref={notice} tabIndex={-1} role="alert" className="ij-notice">
      {error} {note.trim() && 'Черновик сохранён в карточке.'}
      <button type="button" disabled={busy} onClick={() => retry(n => n + 1)}>Обновить</button>
    </div>}
    {conflict === 'refreshed' && <div ref={notice} tabIndex={-1} role="status" className="ij-notice">
      Карточка обновлена. Проверьте историю и при необходимости повторите действие.
    </div>}
    {(!row || loading) && !error && <p role="status">Загрузка…</p>}
    {row && <>
      <div className="ij-line"><Status row={row} /></div>
      <h2>{row.title}</h2><p>{row.detail}</p>
      {row.kind === 'service_down' && row.href?.startsWith('/monitoring?tab=services&node=') && (
        <ServiceLink href={row.href} disabled={blocked || !!note.trim()} close={close} />
      )}
      <dl>
        <div><dt>Начало</dt><dd>{formatDateTime(row.opened_at)}</dd></div>
        <div><dt>{row.resolved_at ? 'Решён' : 'Статус'}</dt>
          <dd>{row.resolved_at ? formatDateTime(row.resolved_at) : ticketStatus(row)}</dd></div>
        <div><dt>{row.resolved_at ? 'До решения' : 'Прошло'}</dt><dd>{elapsed(row)}</dd></div>
      </dl>
      <fieldset disabled={blocked} className="ij-actions">
        <label>Ответственный
          <select value={row.assignee ?? ''} disabled={!!row.resolved_at} onChange={e => void change('assign', e.target.value)}>
            <option value="">Не назначен</option>
            {row.assignee && !row.admins.includes(row.assignee) && <option disabled>{row.assignee}</option>}
            {row.admins.map(a => <option key={a}>{a}</option>)}
          </select>
        </label>
        {row.resolved_at ? <button onClick={() => void change('reopen')}>Открыть снова</button> : <>
          {!row.assignee && <button onClick={() => void change('claim')}>Взять в работу</button>}
          <button className="ij-primary" onClick={() => void change('resolve')}>Отметить решённым</button>
        </>}
      </fieldset>
      <h3>История</h3>
      <ol>{row.history.map((e, i) => <li key={i}>
        <time>{formatDateTime(e.at)}</time><span>{e.actor && <b>{e.actor} · </b>}{e.message}</span>
      </li>)}</ol>
      <form onSubmit={e => { e.preventDefault(); void change('comment', note) }}>
        <input placeholder="Добавить комментарий" aria-label="Комментарий" value={note} maxLength={1000}
          disabled={busy} onChange={e => setNote(e.target.value)} />
        <button disabled={blocked || !note.trim()}>Добавить</button>
      </form>
    </>}
  </div>
}

function ServiceLink({ href, disabled, close }: { href: string; disabled: boolean; close: () => void }) {
  const navigate = useNavigate()
  return <button type="button" className="ij-primary" disabled={disabled} onClick={() => {
    close()
    navigate(href, { state: { fromMonitoring: true } })
  }}>Проверить службу</button>
}

interface JournalProps {
  initial: number | null
  close: () => void
  refresh: () => void
}

export default function IncidentJournal({ initial, close, refresh }: JournalProps) {
  const ref = useRef<HTMLDialogElement>(null)
  const [id, pick] = useState(initial)
  const [note, setNote] = useState('')
  const [writing, setWriting] = useState(false)
  const [leaving, setLeaving] = useState<'list' | 'close'>()
  const listTop = useRef(0)
  const returnId = useRef<number | null>(null)
  const resumeDraft = useRef(false)
  function leave(target: 'list' | 'close', discard = false) {
    if (writing) return
    if (!discard && note.trim()) {
      setLeaving(target)
      return
    }
    setLeaving(undefined)
    setNote('')
    if (target === 'list') {
      returnId.current = id
      setPage(undefined)
      pick(null)
    } else close()
  }
  const [filter, setFilter] = useState('all')
  const [query, search] = useState('')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<{items: IncidentTicket[]; total: number}>()
  const [failed, setFailed] = useState(false)
  const [attempt, retry] = useState(0)
  useLayoutEffect(() => {
    const el = ref.current!
    el.showModal()
    return () => el.close()
  }, [])
  useLayoutEffect(() => {
    const el = ref.current!
    if (leaving) {
      resumeDraft.current = true
      el.scrollTop = 0
      el.querySelector<HTMLButtonElement>('.ij-continue')?.focus()
    } else if (id !== null) {
      if (!resumeDraft.current) el.scrollTop = 0
      el.querySelector<HTMLElement>(resumeDraft.current ? 'form input' : 'header button')?.focus()
      resumeDraft.current = false
    } else {
      resumeDraft.current = false
      if (returnId.current !== null && (page || failed)) {
        const row = el.querySelector<HTMLButtonElement>(`[data-incident="${returnId.current}"]`)
        const fallback = el.querySelector<HTMLElement>(failed ? '.ij-list button' : '.ij-tools input')
        el.scrollTop = listTop.current
        const target = row ?? fallback
        target?.focus()
        returnId.current = null
      }
    }
  }, [id, leaving, page, failed])
  useEffect(() => {
    if (id !== null) return
    let current = true
    setFailed(false)
    setPage(undefined)
    const timeout = setTimeout(() => {
      void getIncidentHistory(query, filter, offset)
        .then(data => {
          if (!current) return
          if (!data.items.length && offset > 0) setOffset(Math.max(0, Math.ceil(data.total / 30) - 1) * 30)
          else setPage(data)
        })
        .catch(() => { if (current) setFailed(true) })
    }, 180)
    return () => { current = false; clearTimeout(timeout) }
  }, [id, query, filter, offset, attempt])

  function dismiss() {
    if (leaving) setLeaving(undefined)
    else leave('close')
  }

  return createPortal(<dialog className="ij" ref={ref} aria-label="Журнал инцидентов"
    onCancel={event => { event.preventDefault(); dismiss() }}
    onKeyDown={event => {
      // Repeated native dialog cancel events need not be cancelable in Chrome.
      if (event.key !== 'Escape' || event.nativeEvent.isComposing || event.defaultPrevented) return
      if (event.target instanceof HTMLInputElement && event.target.type === 'search' && event.target.value) return
      event.preventDefault()
      event.stopPropagation()
      if (!event.repeat) dismiss()
    }}
    onClick={e => { if (e.target === ref.current && !leaving) leave('close') }}>
    <section>
      <header>
        {id ? <button aria-label="Все инциденты" disabled={writing} onClick={() => leave('list')}><ArrowLeft size={18}/></button> : <History size={19}/>}
        {id ? 'Инцидент №' + id : 'Журнал инцидентов'}
        <button aria-label="Закрыть журнал" disabled={writing} onClick={() => leave('close')}><X size={19}/></button>
      </header>
      {leaving && <div className="ij-discard" role="alert">
        <p>Комментарий ещё не отправлен. Удалить черновик?</p>
        <button type="button" className="ij-continue" onClick={() => setLeaving(undefined)}>Продолжить ввод</button>
        <button type="button" onClick={() => leave(leaving, true)}>Удалить черновик</button>
      </div>}
      {id ? <div hidden={!!leaving}><Details id={id} refresh={refresh} note={note} setNote={setNote}
        writing={writing} setWriting={setWriting} close={close}/></div> : <>
        <div className="ij-tools">
          <label><Search size={16}/><input type="search" aria-label="Поиск инцидентов"
            placeholder="Узел, клиент, номер или ответственный" value={query} maxLength={128}
            onChange={e => { listTop.current = 0; search(e.target.value); setOffset(0) }} /></label>
          <select aria-label="Статус инцидента" value={filter}
            onChange={e => { listTop.current = 0; setFilter(e.target.value); setOffset(0) }}>
            <option value="all">Все статусы</option>
            <option value="new">Новые</option>
            <option value="assigned">В работе</option>
            <option value="resolved">Решённые</option>
          </select>
        </div>
        <div className="ij-list">
          {failed && <p role="alert">Не удалось загрузить журнал. <button onClick={() => retry(n => n + 1)}>Повторить</button></p>}
          {!failed && !page && <p role="status">Загрузка…</p>}
          {page?.items.map(r => <button key={r.id} data-incident={r.id} onClick={() => { listTop.current = ref.current?.scrollTop ?? 0; pick(r.id) }}>
            <div><small>№{r.id} · {formatDateTime(r.opened_at)}</small><b>{r.title}</b><small>{r.detail}</small></div>
            <div><Status row={r}/><small>{r.assignee || 'Не назначен'} · {elapsed(r)}</small></div>
            <ChevronRight size={16}/>
          </button>)}
          {page && !page.items.length && <p>{query || filter !== 'all' ? 'Совпадений нет. Измените запрос или статус.' : 'Инцидентов пока нет.'}</p>}
        </div>
        {page && (page.total > 30 || offset > 0) && <footer>
          <button disabled={!offset} onClick={() => { listTop.current = 0; setOffset(offset - 30) }}>Назад</button>
          {offset + 1}–{offset + page.items.length} из {page.total}
          <button disabled={offset + page.items.length >= page.total} onClick={() => { listTop.current = 0; setOffset(offset + 30) }}>Далее</button>
        </footer>}
      </>}
    </section>
  </dialog>, document.body)
}
