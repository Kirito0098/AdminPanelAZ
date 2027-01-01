import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, CircleHelp, History } from 'lucide-react'
import { ApiError, changeIncident, type IncidentTicket } from '@/api/client'
import IncidentJournal, { ticketStatus } from './IncidentJournal'
import ConnectionDiagnosis from '@/components/monitoring/ConnectionDiagnosis'
import type { NocIncidentItem } from '@/types'

interface Props {
  items: NocIncidentItem[]
  failed: boolean
  tickets: Record<string, IncidentTicket>
  refresh: () => void
}

export default function NocIncidentFeed({ items, tickets, failed, refresh }: Props) {
  const [journal, setJournal] = useState<number | null>()
  const [expanded, toggle] = useState(true)
  const [showReviewed, setReviewed] = useState(false)
  const [busy, setBusy] = useState<number>()
  const [error, setError] = useState('')
  const active = items.filter(item => !item.resolved)
  const issues = active.filter(item => !tickets[item.id]?.reviewed)
  const reviewed = active.length - issues.length
  const rows = active.filter(item => tickets[item.id]?.reviewed ? showReviewed : expanded)

  async function review(ticket: IncidentTicket) {
    setBusy(ticket.id)
    setError('')
    try {
      await changeIncident(ticket, ticket.reviewed ? 'unreview' : 'review')
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Не удалось сохранить отметку')
    } finally {
      setBusy(undefined)
      refresh()
    }
  }

  return <section className="care-center" aria-label="Центр проблем">
    <div data-tone={failed ? 'muted' : issues.length ? 'bad' : 'good'}>
      {failed ? <button onClick={refresh}><CircleHelp size={16}/>Нет свежих данных · повторить</button>
        : issues.length ? <button aria-expanded={expanded} onClick={() => toggle(!expanded)}>
          <AlertTriangle size={16}/>Центр проблем · {issues.length}<ChevronDown size={15}/>
        </button>
        : <span><CheckCircle2 size={16}/>{reviewed ? 'Все сигналы проверены' : 'Активных сигналов нет'}</span>}
      {reviewed > 0 && <button aria-expanded={showReviewed} onClick={() => setReviewed(!showReviewed)}>
        {showReviewed ? 'Скрыть проверенные' : 'Проверено · ' + reviewed}
      </button>}
      <button className="ij-open" onClick={() => setJournal(null)}><History size={15}/>Журнал инцидентов</button>
    </div>
    {error && <p role="alert" className="px-4 pb-3">{error}</p>}
    {rows.map(item => {
      const row = tickets[item.id]
      const client = item.kind.startsWith('client_')
      const target = new URLSearchParams(item.href?.split('?')[1])
      const protocol = target.get('protocol')
      const name = target.get('client')
      return <article key={item.id}>
        <div>
          <b>{item.title}</b>
          {row && <button className="ij-link" onClick={() => setJournal(row.id)}>
            №{row.id} · {ticketStatus(row)}{row.assignee && ' · ' + row.assignee}<ChevronRight size={13}/>
          </button>}
          {item.detail && <p>{item.detail}</p>}
        </div>
        <aside>
          {client && name && (protocol === 'openvpn' || protocol === 'wireguard' || protocol === 'amneziawg2') &&
            <ConnectionDiagnosis name={name} protocol={protocol} nodeId={Number(target.get('node'))} />}
          {item.href && <Link to={item.href} state={{ fromMonitoring: true }}>
            {client ? 'Трафик' : item.kind === 'service_down' ? 'Службы' : 'Открыть'}
          </Link>}
          {client && row && <button disabled={busy != null} onClick={() => void review(row)}>
            {row.reviewed ? 'Вернуть в работу' : 'Проверено'}
          </button>}
        </aside>
      </article>
    })}
    {journal !== undefined && <IncidentJournal initial={journal} close={() => setJournal(undefined)} refresh={refresh}/>}
  </section>
}
