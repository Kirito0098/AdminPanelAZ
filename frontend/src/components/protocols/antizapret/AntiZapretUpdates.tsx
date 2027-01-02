import { useEffect, useState } from 'react'
import { AlertCircle, CalendarClock, CheckCircle2, History, RefreshCw } from 'lucide-react'
import { ApiError, getAntiZapretUpdates, runDoall, type AntiZapretUpdates } from '@/api/client'
import { useProgress } from '@/context/ProgressContext'
import { useNotifications } from '@/context/NotificationContext'
import { formatDateTime } from '@/lib/datetime'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import ConfirmDialog from '@/components/shared/ConfirmDialog'

export default function UpdateStatus({ id, name, disabled, blocked, onBusy }: {
  id: number
  name: string | null
  disabled: boolean
  blocked: boolean
  onBusy: (busy: boolean) => void
}) {
  const [dialog, open] = useState<'history' | 'start' | null>(null)
  const [data, setData] = useState<AntiZapretUpdates | null>()
  const [busy, setBusy] = useState(false)
  const [attempt, retry] = useState(0)
  const { trackBackgroundTask } = useProgress()
  const { success, error } = useNotifications()
  useEffect(() => {
    let current = true
    void getAntiZapretUpdates()
      .then(resp => { if (current) setData(resp.node_id === id ? resp : null) })
      .catch(() => { if (current) setData(null) })
    return () => { current = false }
  }, [id, attempt])
  useEffect(() => {
    onBusy(busy)
    return () => onBusy(false)
  }, [busy, onBusy])
  const running = data?.history.some(r => r.status === 'running' || r.status === 'queued')
  useEffect(() => {
    if (!running) return
    const timer = setTimeout(() => retry(n => n + 1), 5000)
    return () => clearTimeout(timer)
  }, [running, attempt])
  const last = data?.history.find(r => r.status === 'completed')
  function finish() {
    setBusy(false)
    retry(n => n + 1)
  }
  async function start() {
    if (busy || disabled || blocked || running) return
    setBusy(true)
    try {
      const task = await runDoall({ node_id: id, backup_before_update: false })
      open(null)
      retry(n => n + 1)
      trackBackgroundTask(task.task_id, {
        onComplete: () => { finish(); success('Списки узла «' + name + '» обновлены') },
        onError: (failed, message) => { finish(); error(failed?.error || message) },
      })
    } catch (e) {
      finish()
      open(null)
      error(e instanceof ApiError ? e.message : 'Не удалось запустить обновление')
    }
  }

  return <section className="az-updates" aria-label="Автоматическое обновление">
    <div className="azu-name"><CalendarClock size={19}/><div>
      <strong>Автообновление списков</strong>
      <span aria-live="polite" className={data?.enabled ? 'azu-state' : undefined}>
        {busy || running ? 'Обновление…' : data === undefined ? 'Проверяем таймер…'
          : data?.enabled == null ? 'Состояние таймера неизвестно' : data.enabled ? 'Таймер включён' : 'Таймер неактивен'}
      </span>
    </div></div>
    <div className="azu-time"><span>Последний успешный запуск</span><strong>{last ? formatDateTime(last.at) : 'Нет данных'}</strong></div>
    <div className="azu-time"><span>Следующий запуск</span><strong>{data?.next_run ? formatDateTime(data.next_run) : '—'}</strong></div>
    <div className="azu-actions">
      <Button size="sm" variant="outline" disabled={busy || disabled || blocked || running} onClick={() => open('start')}>
        <RefreshCw size={15} className={busy || running ? 'animate-spin' : ''}/>Обновить сейчас
      </Button>
      <Button size="sm" variant="ghost" aria-label="Журнал обновлений" onClick={() => { retry(n => n + 1); open('history') }}>
        <History size={16}/>Журнал
      </Button>
    </div>
    {blocked && <small>Перед запуском примените изменения или сбросьте черновик.</small>}
    <ConfirmDialog open={dialog === 'start'} onOpenChange={v => { if (!v) open(null) }}
      title="Обновить списки AntiZapret?" confirmLabel="Обновить" loading={busy}
      description={'Узел «' + name + '» выполнит doall.sh и пересоздаст клиентские профили. Расписание сохранится.'}
      onConfirm={start} />
    <Dialog open={dialog === 'history'} onOpenChange={v => { if (!v) open(null) }}>
      <DialogContent className="azu-dialog">
        <DialogHeader className="azu-heading"><DialogTitle>Журнал обновлений</DialogTitle>
          <DialogDescription>{name} · Запуски службы и ручные обновления из панели</DialogDescription>
        </DialogHeader>
        {data?.history.length ? <ol>{data.history.map((run, i) => {
          const done = run.status === 'completed'
          const failed = run.status === 'failed'
          const Icon = done ? CheckCircle2 : failed ? AlertCircle : RefreshCw
          return <li key={i} data-result={done ? 'ok' : run.status}><Icon size={17}/><div>
            <strong>{run.manual ? 'Вручную' : 'Служба узла'} · {done ? 'Успешно' : failed ? 'Ошибка' : 'В работе'}</strong>
            <span>{run.detail}</span></div><time>{formatDateTime(run.at)}</time></li>
        })}</ol> : <p>{data === null ? 'Не удалось загрузить журнал.' : data ? 'В журнале пока нет записей.' : 'Загрузка…'}</p>}
        <p>Время показано в часовом поясе панели. На старых агентах расписание и история службы могут быть недоступны.</p>
      </DialogContent>
    </Dialog>
  </section>
}
