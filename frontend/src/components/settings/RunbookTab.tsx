import './service.css'
import './diagnostics.css'
import { useState, useCallback, useImperativeHandle, type Ref } from 'react'
import {
  Activity,
  Copy,
  ChevronDown,
  Download,
  FileJson,
  Lock,
  Play,
  RefreshCw,
  SlidersHorizontal,
  Terminal,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { triggerFileDownload } from '@/lib/triggerFileDownload'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { ApiError, closeIpAccess, runSiteDiagnostics } from '@/api/client'
import { replaceDiagnosticsCheck } from '@/components/settings/siteDiagnosticsReport'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { useNotifications } from '@/context/NotificationContext'
import { copyText } from '@/lib/clipboard'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import type { SiteDiagnosticsCheck, SiteDiagnosticsReport } from '@/types'

const CLOSE_IP_ACCESS_ACTION = 'close_ip_access'
const order = { fail: 0, warn: 1, ok: 2 }
const labels = { all: 'Все', fail: 'Ошибки', warn: 'Внимание', ok: 'Успешно' }
type Snapshot = { time: number; duration: number; data: SiteDiagnosticsReport; source: string }

const scopes: Record<string, [string, ...string[]]> = {
  all: ['Все проверки'],
  panel: ['Служба и файлы', 'systemd', 'files', 'port'],
  site: ['Домен и доступ', 'https', 'http'],
  network: ['Сеть и прокси', 'nginx', 'firewall'],
  unavailable: ['Не открывается панель', 'systemd', 'port', 'http', 'nginx', 'firewall'],
  tls: ['Не работает HTTPS', 'https', 'http', 'nginx'],
  gateway: ['Ошибка 502', 'port', 'http', 'nginx'],
  service: ['Не запускается служба', 'systemd', 'files', 'port'],
  domain: ['Нет доступа по домену', 'https', 'http', 'nginx', 'firewall'],
}
const statuses = { ok: 'Успешно', warn: 'Внимание', fail: 'Ошибка' }
const GUIDED_STEPS: Array<{ id: string; title: string; description: string }> = [
  {
    id: 'systemd',
    title: 'Автозапуск панели',
    description: 'Запускается ли панель при включении сервера',
  },
  {
    id: 'files',
    title: 'Нужные файлы',
    description: 'Настройки, база данных и скрипты на месте',
  },
  {
    id: 'https',
    title: 'HTTPS и домен',
    description: 'Защищённое соединение и адрес сайта',
  },
  {
    id: 'port',
    title: 'Порт приложения',
    description: 'Отвечает ли внутренний сервер панели',
  },
  {
    id: 'http',
    title: 'Доступность панели',
    description: 'Проверяет ответ панели. За Nginx — через домен по HTTPS; без Nginx — напрямую на localhost',
  },
  {
    id: 'nginx',
    title: 'Обратный прокси',
    description: 'Правильно ли Nginx перенаправляет запросы',
  },
  {
    id: 'firewall',
    title: 'Защита сети',
    description: 'Доступны ли средства блокировки на сервере',
  },
  {
    id: 'summary',
    title: 'Итог',
    description: 'Сводка и что делать дальше',
  },
]

export default function RunbookTab({
  verification,
  setBusy,
}: {
  verification: Ref<() => Promise<void>>
  setBusy: (busy: boolean) => void
}) {
  const { success, error: notifyError } = useNotifications()
  const readonly = useHaReplicaReadonly()
  const { isEnabled } = useFeatureModules()
  const [history, setHistory] = useState<Snapshot[]>([])
  const [selected, select] = useState<Snapshot | null>(null)
  const snapshot = selected ?? history[0]
  const report = snapshot?.data
  const [error, setError] = useState('')
  const [filter, setFilter] = useState<keyof typeof labels>('all')
  const [scope, setScope] = useState('all')
  const [running, setRunning] = useState(false)
  const [expandedStep, setExpandedStep] = useState<string | null>(null)
  const [showJson, setShowJson] = useState(false)
  const [closingIpAccess, setClosingIpAccess] = useState(false)
  const { confirm, dialogProps } = useConfirmDialog()

  const handleCheckAction = useCallback(
    (check: SiteDiagnosticsCheck) => {
      if (readonly || selected || !report || check.action?.id !== CLOSE_IP_ACCESS_ACTION) return
      confirm({
        title: 'Закрыть доступ к панели по IP?',
        icon: Lock,
        description:
          'Nginx будет отклонять запросы по IP сервера и к чужим именам: HTTP — соединение закрывается без ответа, HTTPS — рукопожатие отклоняется. Nginx перечитает конфигурацию без перезапуска.',
        alert: {
          variant: 'warning',
          children: (
            <>
              Панель останется доступна только по своему домену. Если перед этим сервером стоит ещё один reverse
              proxy, сначала включите в нём передачу домена (proxy_ssl_server_name on, proxy_ssl_name и Host — домен
              панели), иначе он потеряет связь с панелью.
            </>
          ),
        },
        confirmLabel: 'Закрыть доступ',
        onConfirm: async () => {
          setClosingIpAccess(true)
          setBusy(true)
          const start = Date.now()
          try {
            const result = await closeIpAccess()
            setHistory((entries) =>
              [
                {
                  data: replaceDiagnosticsCheck(report, result.check),
                  time: Date.now(),
                  duration: Date.now() - start,
                  source: 'После закрытия доступа по IP · повторная проверка доступа',
                },
                ...entries,
              ].slice(0, 8),
            )
            success(result.message)
          } catch (err) {
            notifyError(err instanceof ApiError ? err.message : 'Не удалось закрыть доступ по IP')
          } finally {
            setClosingIpAccess(false)
            setBusy(false)
          }
        },
      })
    },
    [confirm, notifyError, success, readonly, selected, report, setBusy],
  )

  const run = useCallback(
    async (source: string, requested?: string[]) => {
      const start = Date.now()
      setRunning(true)
      setBusy(true)
      setError('')
      try {
        const data = await runSiteDiagnostics(requested)
        if (requested?.length && data.steps.some((step) => step.id !== 'summary' && !requested.includes(step.id))) {
          source = 'Полная диагностика · сервер не поддерживает выбор шагов'
        }
        setHistory((entries) =>
          [{ data, time: Date.now(), duration: Date.now() - start, source }, ...entries].slice(0, 8),
        )
        select(null)
        setFilter('all')

        setShowJson(false)
        setExpandedStep(
          data.steps.find((step) => step.status === 'fail')?.id ??
            data.steps.find((step) => step.status === 'warn')?.id ??
            data.steps[0]?.id ??
            null,
        )
        if (data.success) success('Диагностика завершена без критических ошибок')
        else notifyError('Обнаружены проблемы запуска. Проверьте шаги диагностики.')
      } catch (err) {
        const message = err instanceof ApiError ? err.message : 'Не удалось выполнить диагностику'
        setError(message)
        notifyError(message)
      } finally {
        setRunning(false)
        setBusy(false)
      }
    },
    [notifyError, success, setBusy],
  )
  useImperativeHandle(verification, () => () => run('После применения настроек'), [run])
  const copyJson = async () => {
    if (!report) return
    try {
      const ok = await copyText(JSON.stringify(report, null, 2))
      if (ok) success('JSON скопирован в буфер обмена')
      else notifyError('Не удалось скопировать JSON')
    } catch {
      notifyError('Не удалось скопировать JSON')
    }
  }

  const copyCommand = async (cmd: string) => {
    try {
      const ok = await copyText(cmd)
      if (ok) success('Команда скопирована')
      else notifyError('Не удалось скопировать команду')
    } catch {
      notifyError('Не удалось скопировать команду')
    }
  }

  const requested = scopes[scope].slice(1)
  const steps = report
    ? [...report.steps].sort((a, b) => order[a.status] - order[b.status])
    : GUIDED_STEPS.filter((step) => !requested.length || requested.includes(step.id) || step.id === 'summary')
  const visible = steps.filter(
    (step) => filter === 'all' || report?.steps.find((s) => s.id === step.id)?.status === filter,
  )
  const retry =
    report?.steps.filter((step) => step.status !== 'ok' && step.id !== 'summary').map((step) => step.id) ?? []
  const locked = running || closingIpAccess
  const previous = history[history.indexOf(snapshot) + 1]
  const changes =
    report && previous
      ? report.steps.flatMap((step) => {
          const before = previous.data.steps.find((old) => old.id === step.id)
          return before && before.status !== step.status
            ? [step.title + ' · ' + statuses[before.status] + ' → ' + statuses[step.status]]
            : []
        })
      : []
  return (
    <div className="st sv dx">
      <ConfirmDialogHost dialogProps={dialogProps} />
      {error && (
        <div role="alert" className="st-alert">
          {error}
          {snapshot && ' Показан предыдущий отчёт.'}
        </div>
      )}
      <section>
        <div className="st-line">
          <h2>
            <Activity />
            {running
              ? 'Проверяем панель'
              : !report
                ? 'Сервер панели'
                : report.summary.fail
                  ? 'Обнаружены ошибки'
                  : report.summary.warn
                    ? 'Есть предупреждения'
                    : 'Проверенные шаги в порядке'}
          </h2>
          <div className="dx-tools">
            <select
              aria-label="Область проверки"
              disabled={locked}
              value={scope}
              onChange={(event) => setScope(event.target.value)}
            >
              <optgroup label="По компонентам">
                {Object.keys(scopes)
                  .slice(0, 4)
                  .map((key) => (
                    <option key={key} value={key}>
                      {scopes[key][0]}
                    </option>
                  ))}
              </optgroup>
              <optgroup label="По симптомам">
                {Object.keys(scopes)
                  .slice(4)
                  .map((key) => (
                    <option key={key} value={key}>
                      {scopes[key][0]}
                    </option>
                  ))}
              </optgroup>
            </select>
            <Button disabled={locked} onClick={() => void run(scopes[scope][0], requested)}>
              {report ? <RefreshCw /> : <Play />}
              {running ? 'Проверяем…' : report ? 'Проверить снова' : 'Запустить диагностику'}
            </Button>
          </div>
        </div>
        <small>
          {snapshot
            ? [
                snapshot.data.service_name,
                snapshot.source,
                new Date(snapshot.time).toLocaleString('ru-RU'),
                snapshot.duration + ' мс',
              ].join(' · ')
            : 'Проверка не меняет настройки.'}
        </small>
        {!report && !running && (
          <div className="dx-symptoms">
            <small>Быстрый выбор по симптому</small>
            {Object.keys(scopes)
              .slice(4)
              .map((key) => (
                <button type="button" key={key} aria-pressed={scope === key} onClick={() => setScope(key)}>
                  {scopes[key][0]}
                </button>
              ))}
          </div>
        )}
        {running && <progress aria-label="Проверка сервера" />}
        {report && (
          <div className="st-picks">
            {(['all', 'fail', 'warn', 'ok'] as const).map((key) => (
              <button type="button" key={key} aria-pressed={key === filter} onClick={() => setFilter(key)}>
                {labels[key]} {report.steps.filter((step) => key === 'all' || step.status === key).length}
              </button>
            ))}
          </div>
        )}
        {retry.length > 0 && (
          <Button
            variant="outline"
            className="dx-retry"
            disabled={locked}
            onClick={() => void run('Только проблемные', retry)}
          >
            <RefreshCw />
            Только проблемные · {retry.length}
          </Button>
        )}
        {changes.length > 0 && (
          <div className="st-divider">
            <b>Изменения с предыдущей проверки</b>
            {changes.map((line) => (
              <small key={line}>{line}</small>
            ))}
          </div>
        )}
      </section>
      <div className="st-grid">
        <section>
          <h2>
            <SlidersHorizontal />
            Шаги проверки · {visible.length}
          </h2>
          {!visible.length && <small>Нет шагов с выбранным статусом.</small>}
          {visible.map((step) => {
            const row = report?.steps.find((s) => s.id === step.id)
            return (
              <div key={step.id} className="st-divider">
                <button
                  type="button"
                  className="dx-row"
                  aria-expanded={expandedStep === step.id}
                  onClick={() => setExpandedStep(expandedStep === step.id ? null : step.id)}
                >
                  <b>{step.title}</b>
                  <span className={'dx-flag dx-' + (row?.status ?? 'idle')}>
                    {row ? statuses[row.status] : 'Не проверено'}
                  </span>
                  <ChevronDown />
                </button>
                {expandedStep === step.id && (
                  <div className="dx-detail">
                    <small>{step.description}</small>
                    {row?.checks.map((check, index) => (
                      <div key={check.id ?? index} className="min-w-0">
                        <b className={'dx-' + check.status}>{check.title}</b>
                        <small>{check.detail}</small>
                        {check.hint_ru && <p>{check.hint_ru}</p>}
                        {!selected && check.status === 'warn' && check.action?.id === CLOSE_IP_ACCESS_ACTION && (
                          <Button
                            disabled={readonly || locked}
                            variant="outline"
                            onClick={() => handleCheckAction(check)}
                          >
                            <Lock />
                            {check.action.label}
                          </Button>
                        )}
                      </div>
                    ))}
                    {row?.status === 'fail' && isEnabled('system_updates') && (
                      <Link to="/settings/tests?tab=server">Настройки сервера →</Link>
                    )}
                  </div>
                )}
              </div>
            )
          })}
        </section>
        <aside>
          <section>
            <h2>
              <FileJson />
              Отчёт
            </h2>
            {report ? (
              <>
                <small>
                  JSON · {snapshot.source} · {report.results.length} результатов
                </small>
                <Button variant="outline" onClick={() => setShowJson(!showJson)}>
                  {showJson ? 'Скрыть JSON' : 'Посмотреть JSON'}
                </Button>
                {showJson && <pre>{JSON.stringify(report, null, 2)}</pre>}
                <Button variant="outline" onClick={() => void copyJson()}>
                  <Copy />
                  Скопировать JSON
                </Button>
                <Button
                  variant="outline"
                  onClick={() =>
                    triggerFileDownload(JSON.stringify(report, null, 2), 'diagnostics-' + snapshot.time + '.json')
                  }
                >
                  <Download />
                  Скачать JSON
                </Button>
              </>
            ) : (
              <small>После проверки здесь можно посмотреть, скопировать и скачать отчёт.</small>
            )}
          </section>
          {!!report?.recommended_commands.length && (
            <section>
              <h2>
                <Terminal />
                Команды проверки
              </h2>
              <small>Нажмите, чтобы скопировать команду для консоли сервера.</small>
              {report.recommended_commands.map((cmd) => (
                <button type="button" key={cmd} className="dx-command" onClick={() => void copyCommand(cmd)}>
                  <code>{cmd}</code>
                  <Copy />
                </button>
              ))}
            </section>
          )}
        </aside>
      </div>
      {!!history.length && (
        <section className="dx-history">
          <div className="st-line">
            <h2>История проверок</h2>
            <small>Последние 8 проверок на этой странице</small>
          </div>
          {history.map((item, i) => (
            <button
              type="button"
              key={item.time}
              disabled={locked}
              aria-pressed={snapshot === item}
              className="st-line st-divider"
              onClick={() => {
                select(i === 0 ? null : item)
                setExpandedStep(null)
                setFilter('all')
                setShowJson(false)
              }}
            >
              <small>{new Date(item.time).toLocaleString('ru-RU')}</small>
              <b>{item.source}</b>
              <span>
                Ошибки · {item.data.summary.fail} · Внимание · {item.data.summary.warn}
              </span>
              <span className="text-primary">{snapshot === item ? 'Открыт' : 'Посмотреть'}</span>
            </button>
          ))}
        </section>
      )}
    </div>
  )
}
