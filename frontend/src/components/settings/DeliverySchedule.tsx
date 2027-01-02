import { useEffect, useState } from 'react'
import { CalendarClock, Clock, ShieldCheck, Wrench } from 'lucide-react'
import {
  ApiError,
  getDeliveryPolicy,
  saveDeliveryPolicy,
  startDeliveryWork,
  finishDeliveryWork,
  getNodes,
  type DeliveryPolicy,
  type DeliveryReport,
} from '@/api/client'
import { Switch } from '@/components/ui/switch'
import { Button } from '@/components/ui/button'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { formatDateTime } from '@/lib/datetime'
import type { Node } from '@/types'

const zones = {
  'Europe/Moscow': 'Москва',
  'Asia/Yekaterinburg': 'Екатеринбург',
  'Asia/Novosibirsk': 'Новосибирск',
  'Asia/Vladivostok': 'Владивосток',
  'Europe/Berlin': 'Берлин',
  UTC: 'UTC',
}
const reasons: Record<string, string> = {
  quiet: 'Тихие часы',
  work: 'Технические работы',
  recovery: 'Восстановление отключено',
  merge: 'Повтор за пять минут',
  group: 'Сбой того же узла',
  limit: 'Достигнут лимит',
}
const options = (items: Record<string, string>) =>
  Object.entries(items).map(([v, label]) => (
    <option key={v} value={v}>
      {label}
    </option>
  ))
const date = (v: number) => formatDateTime(new Date(v * 1000).toISOString())
const valid = (n: number, max: number) => Number.isInteger(n) && n >= 1 && n <= max
export default function DeliverySchedule() {
  const [report, setReport] = useState<DeliveryReport>()
  const [draft, setDraft] = useState<DeliveryPolicy>()
  const [error, fail] = useState('')
  const [note, message] = useState('')
  const [busy, wait] = useState(false)
  const [nodes, list] = useState<Node[]>([])
  const [nodesError, setNodesError] = useState(false)
  const [node, choose] = useState(0)
  const [reason, describe] = useState('')
  const [minutes, duration] = useState(60)
  const readonly = useHaReplicaReadonly()
  const { isEnabled } = useFeatureModules()
  const withNodes = isEnabled('nodes')
  const dirty = !!draft && !!report && JSON.stringify(draft) !== JSON.stringify(report.policy)
  useUnsavedGuard(dirty)
  const locked = busy || readonly
  async function run(task: () => Promise<DeliveryReport>, success = '') {
    wait(true)
    fail('')
    message('')
    try {
      const next = await task()
      setReport(next)
      setDraft(next.policy)
      message(success)
    } catch (e) {
      fail(e instanceof ApiError ? e.message : 'Не удалось получить правила доставки')
    } finally {
      wait(false)
    }
  }
  useEffect(() => {
    void run(getDeliveryPolicy)
  }, [])
  useEffect(() => {
    if (!withNodes) return
    let active = true
    getNodes()
      .then((items) => {
        if (active) {
          list(items)
          choose(items[0]?.id ?? 0)
        }
      })
      .catch(() => {
        if (active) setNodesError(true)
      })
    return () => {
      active = false
    }
  }, [withNodes])
  if (!draft || !report)
    return (
      <section>
        {error ? (
          <>
            <small role="alert">{error}</small>
            <Button onClick={() => void run(getDeliveryPolicy)}>Повторить</Button>
          </>
        ) : (
          <small>Загрузка правил доставки…</small>
        )}
      </section>
    )
  const p = draft
  const current = report
  function patch<K extends keyof DeliveryPolicy>(key: K, value: DeliveryPolicy[K]) {
    setDraft({ ...p, [key]: value })
    message('')
  }
  const toggle = (
    key: 'enabled' | 'quiet' | 'urgent' | 'digest' | 'merge' | 'group' | 'recovery' | 'escalate',
    label: string,
  ) => (
    <div className="ah-line">
      {label}
      <Switch
        aria-label={label}
        checked={p[key]}
        disabled={locked || (key !== 'enabled' && !p.enabled)}
        onCheckedChange={(v) => patch(key, v)}
      />
    </div>
  )
  const amount = (key: 'limit' | 'repeat' | 'everyone', label: string, max: number) => (
    <label>
      {label}
      <input type="number" min={1} max={max} value={p[key] || ''} onChange={(e) => patch(key, +e.target.value)} />
    </label>
  )
  // A collapsed group must never block switching off the corresponding rule.
  const effective = {
    ...p,
    ...(!p.enabled && { limit: current.policy.limit }),
    ...((!p.enabled || !p.quiet) && { start: current.policy.start, end: current.policy.end }),
    ...((!p.enabled || !p.escalate) && {
      primary: null,
      repeat: current.policy.repeat,
      everyone: current.policy.everyone,
    }),
  }
  const invalid =
    !valid(effective.limit, 500) ||
    !effective.start ||
    !effective.end ||
    effective.start === effective.end ||
    !valid(effective.repeat, 1439) ||
    !valid(effective.everyone, 1440) ||
    effective.everyone <= effective.repeat
  const name = (id: number) => nodes.find((x) => x.id === id)?.name ?? 'Узел №' + id
  const canWork =
    !locked &&
    !dirty &&
    !!node &&
    !!reason.trim() &&
    valid(minutes, 1440) &&
    !report.work.some((w) => w.node_id === node)
  return (
    <>
      <section>
        {toggle('enabled', 'Управлять доставкой технических событий')}
        <small>
          Правила действуют в панели и Telegram для состояния узлов, расхождений HA, нагрузки, правил мониторинга и
          ошибок CIDR. Уведомления о входе и заявки поступают без ограничений.
        </small>
      </section>
      {p.enabled && (
        <div className="ah-cols ah-schedule" data-quiet={p.quiet}>
          <section>
            <h2>
              <CalendarClock />
              Тихие часы
            </h2>
            {toggle('quiet', 'Приостанавливать доставку')}
            {p.quiet ? (
              <>
                <fieldset disabled={locked}>
                  <label>
                    Часовой пояс
                    <select value={p.clock} onChange={(e) => patch('clock', e.target.value)}>
                      {options(zones)}
                    </select>
                  </label>
                  <label>
                    Дни
                    <select value={p.days} onChange={(e) => patch('days', e.target.value)}>
                      {options({ all: 'Ежедневно', week: 'Будни', weekend: 'Выходные' })}
                    </select>
                  </label>
                  <div className="ah-pair">
                    <label>
                      Начало
                      <input type="time" value={p.start} onChange={(e) => patch('start', e.target.value)} />
                    </label>
                    <label>
                      Конец
                      <input type="time" value={p.end} onChange={(e) => patch('end', e.target.value)} />
                    </label>
                  </div>
                  {toggle('urgent', 'Пропускать недоступность узлов и сбои применения или отката CIDR')}
                  {toggle('digest', 'Сводка после тихих часов')}
                </fieldset>
                <small>День определяется по началу интервала. Сводка попадёт в категорию «Задачи».</small>
              </>
            ) : (
              <small>Доставка доступна в любое время суток.</small>
            )}
          </section>
          <section>
            <h2>
              <ShieldCheck />
              Защита от спама
            </h2>
            {toggle('merge', 'Объединять повторы за 5 минут')}
            {toggle('group', 'Группировать некритические сбои одного узла')}
            {toggle('recovery', 'Сообщать о восстановлении')}
            <fieldset disabled={locked}>{amount('limit', 'Лимит событий за час · 1–500', 500)}</fieldset>
          </section>
          <section>
            <h2>
              <Clock />
              Эскалация
            </h2>
            {toggle('escalate', 'Напоминать о недоступности узлов')}
            {p.escalate && (
              <>
                <fieldset className="ah-pair" disabled={locked}>
                  {amount('repeat', 'Повтор через, мин', 1439)}
                  {amount('everyone', 'Всем через, мин', 1440)}
                </fieldset>
                <label>
                  Первое напоминание в Telegram
                  <select
                    disabled={locked}
                    value={p.primary ?? ''}
                    onChange={(e) => patch('primary', Number(e.target.value) || null)}
                  >
                    <option value="">Первый доступный подписчик</option>
                    {p.primary && !(report.recipients ?? []).some((a) => a.id === p.primary) && (
                      <option disabled value={p.primary}>
                        Подписчик недоступен
                      </option>
                    )}
                    {(report.recipients ?? []).map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.name}
                      </option>
                    ))}
                  </select>
                </label>
                <small>
                  Если выбранный администратор недоступен, первое напоминание получит первый подписчик. Второе получат
                  все подписанные администраторы. В панели оба видны подписчикам. Восстановление отменяет повторы.
                </small>
              </>
            )}
          </section>
        </div>
      )}
      <div className="ah-line">
        <small role="status">
          {invalid
            ? 'Проверьте лимит, время и порядок повторов от 1 до 1440 минут.'
            : dirty
              ? 'Есть несохранённые настройки'
              : note || (report.quiet ? 'Действуют тихие часы' : '')}
        </small>
        {dirty && (
          <Button
            variant="outline"
            disabled={locked}
            onClick={() => {
              setDraft(report.policy)
              message('')
            }}
          >
            Отменить
          </Button>
        )}
        <Button
          disabled={locked || !dirty || invalid}
          onClick={() => void run(() => saveDeliveryPolicy(effective, current.revision), 'Расписание сохранено')}
        >
          Сохранить расписание
        </Button>
      </div>
      {error && (
        <div className="ah-line" role="alert">
          {error}
          <Button variant="outline" disabled={busy} onClick={() => void run(getDeliveryPolicy)}>
            Загрузить сохранённые настройки
          </Button>
        </div>
      )}
      {withNodes && (
        <section>
          <h2>
            <Wrench />
            Технические работы
          </h2>
          <small>
            Пауза только для технических сигналов выбранного узла. После завершения в разделе «Задачи» появится отчёт.
          </small>
          {nodesError && <small role="alert">Не удалось загрузить список узлов.</small>}
          <fieldset disabled={locked || dirty} className="ah-work">
            <label>
              Узел
              <select value={node} onChange={(e) => choose(+e.target.value)}>
                {nodes.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Длительность, мин
              <input
                type="number"
                min={1}
                max={1440}
                value={minutes || ''}
                onChange={(e) => duration(+e.target.value)}
              />
            </label>
            <label>
              Причина
              <input
                maxLength={100}
                value={reason}
                onChange={(e) => describe(e.target.value)}
                placeholder="Обновление узла"
              />
            </label>
            <Button
              disabled={!canWork}
              onClick={() =>
                void run(async () => {
                  const result = await startDeliveryWork(node, minutes, reason)
                  describe('')
                  return result
                }, 'Технические работы начаты')
              }
            >
              Начать работы
            </Button>
          </fieldset>
          {report.work.map((w) => (
            <div key={w.id} className="ah-line">
              <div>
                <b>
                  {w.name} · {w.reason}
                </b>
                <small>
                  До {date(w.end)} · Пропущено {w.count}
                </small>
              </div>
              <Button
                disabled={locked || dirty}
                variant="outline"
                onClick={() => void run(() => finishDeliveryWork(w.id), 'Технические работы завершены')}
              >
                Завершить
              </Button>
            </div>
          ))}
        </section>
      )}
      <section>
        <div className="ah-line">
          <h2>
            <Clock />
            Журнал доставки
          </h2>
          <Button variant="outline" disabled={busy || dirty} onClick={() => void run(getDeliveryPolicy)}>
            Обновить
          </Button>
        </div>
        {report.pending.map((job) => (
          <div key={job.node_id} className="ah-line">
            {name(job.node_id)}
            <small>
              {job.stage ? 'Всем' : 'Повтор'} · {date(job.stage ? job.everyone : job.repeat)}
            </small>
          </div>
        ))}
        <details>
          <summary className="cursor-pointer">Пропущенные события · {report.history.length}</summary>
          {report.history.map((item, i) => (
            <div className="ah-line border-t py-2" key={i}>
              <small>{date(item.at)}</small>
              <b>
                {item.title}
                {item.node_id ? ' · ' + name(item.node_id) : ''}
              </b>
              <small>{reasons[item.reason]}</small>
            </div>
          ))}
        </details>
      </section>
    </>
  )
}
