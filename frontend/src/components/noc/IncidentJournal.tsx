import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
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

function Details({ id, refresh }: { id: number; refresh: () => void }) {
  const [note, setNote] = useState('')
  const [row, setRow] = useState<IncidentDetails>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [attempt, retry] = useState(0)
  useEffect(() => {
    let current = true
    setBusy(true)
    setError('')
    void getIncident(id)
      .then(data => { if (current) setRow(data) })
      .catch(() => { if (current) setError('Не удалось загрузить инцидент') })
      .finally(() => { if (current) setBusy(false) })
    return () => { current = false }
  }, [id, attempt])
  async function change(action: IncidentAction, text = '') {
    if (!row || busy) return
    setBusy(true)
    setError('')
    try {
      setRow(await changeIncident(row, action, text))
      if (action === 'comment') setNote('')
      refresh()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Изменение не сохранено')
    } finally {
      setBusy(false)
    }
  }

  return <div className="ij-detail">
    {error && <p role="alert">{error} <button type="button" onClick={() => retry(n => n + 1)}>Обновить</button></p>}
    {!row && !error && <p role="status">Загрузка…</p>}
    {row && <>
      <div className="ij-line"><Status row={row} /></div>
      <h2>{row.title}</h2><p>{row.detail}</p>
      <dl>
        <div><dt>Начало</dt><dd>{formatDateTime(row.opened_at)}</dd></div>
        <div><dt>{row.resolved_at ? 'Решён' : 'Статус'}</dt>
          <dd>{row.resolved_at ? formatDateTime(row.resolved_at) : ticketStatus(row)}</dd></div>
        <div><dt>{row.resolved_at ? 'До решения' : 'Прошло'}</dt><dd>{elapsed(row)}</dd></div>
      </dl>
      <fieldset disabled={busy} className="ij-actions">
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
        <button disabled={busy || !note.trim()}>Добавить</button>
      </form>
    </>}
  </div>
}

interface JournalProps {
  initial: number | null
  close: () => void
  refresh: () => void
}

export default function IncidentJournal({ initial, close, refresh }: JournalProps) {
  const ref = useRef<HTMLDialogElement>(null)
  const [id, pick] = useState(initial)
  const [filter, setFilter] = useState('all')
  const [query, search] = useState('')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<{items: IncidentTicket[]; total: number}>()
  const [failed, setFailed] = useState(false)
  const [attempt, retry] = useState(0)
  useEffect(() => {
    const el = ref.current!
    el.showModal()
    return () => el.close()
  }, [])
  useEffect(() => {
    if (id !== null) return
    let current = true
    setFailed(false)
    setPage(undefined)
    const timeout = setTimeout(() => {
      void getIncidentHistory(query, filter, offset)
        .then(data => { if (current) setPage(data) })
        .catch(() => { if (current) setFailed(true) })
    }, 180)
    return () => { current = false; clearTimeout(timeout) }
  }, [id, query, filter, offset, attempt])

  return createPortal(<dialog className="ij" ref={ref} aria-label="Журнал инцидентов" onCancel={close}
    onClick={e => { if (e.target === ref.current) close() }}>
    <section>
      <header>
        {id ? <button aria-label="Все инциденты" onClick={() => pick(null)}><ArrowLeft size={18}/></button> : <History size={19}/>}
        {id ? 'Инцидент №' + id : 'Журнал инцидентов'}
        <button aria-label="Закрыть журнал" onClick={close}><X size={19}/></button>
      </header>
      {id ? <Details id={id} refresh={refresh}/> : <>
        <div className="ij-tools">
          <label><Search size={16}/><input type="search" aria-label="Поиск инцидентов"
            placeholder="Узел, клиент, номер или ответственный" value={query} maxLength={128}
            onChange={e => { search(e.target.value); setOffset(0) }} /></label>
          <select aria-label="Статус инцидента" value={filter}
            onChange={e => { setFilter(e.target.value); setOffset(0) }}>
            <option value="all">Все статусы</option>
            <option value="new">Новые</option>
            <option value="assigned">В работе</option>
            <option value="resolved">Решённые</option>
          </select>
        </div>
        <div className="ij-list">
          {failed && <p role="alert">Не удалось загрузить журнал. <button onClick={() => retry(n => n + 1)}>Повторить</button></p>}
          {!failed && !page && <p role="status">Загрузка…</p>}
          {page?.items.map(r => <button key={r.id} onClick={() => pick(r.id)}>
            <div><small>№{r.id} · {formatDateTime(r.opened_at)}</small><b>{r.title}</b><small>{r.detail}</small></div>
            <div><Status row={r}/><small>{r.assignee || 'Не назначен'} · {elapsed(r)}</small></div>
            <ChevronRight size={16}/>
          </button>)}
          {page && !page.items.length && <p>{query || filter !== 'all' ? 'Совпадений нет. Измените запрос или статус.' : 'Инцидентов пока нет.'}</p>}
        </div>
        {page && (page.total > 30 || offset > 0) && <footer>
          <button disabled={!offset} onClick={() => setOffset(offset - 30)}>Назад</button>
          {offset + 1}–{offset + page.items.length} из {page.total}
          <button disabled={offset + page.items.length >= page.total} onClick={() => setOffset(offset + 30)}>Далее</button>
        </footer>}
      </>}
    </section>
  </dialog>, document.body)
}
