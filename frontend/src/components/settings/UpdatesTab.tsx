import Spinner from '@/components/ui/Spinner'
import './service.css'
import ServiceHistory from './ServiceHistory'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useBackgroundTaskState } from '@/context/ProgressContext'
import { useEffect, useState } from 'react'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { Link } from 'react-router-dom'
import { Download, GitCommit, Package, RefreshCw, Rocket } from 'lucide-react'
import {
  ApiError,
  applySystemUpdate,
  checkSystemUpdates,
  getLatestChangelog,
  getServerConfigPreview,
} from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import {
  UPDATE_CONFIRM_DURATION_NOTICE,
  UPDATE_LONG_RUNNING_NOTICE,
  UPDATE_POLL_BUSY_ALERT_BODY,
  UPDATE_POLL_BUSY_ALERT_TITLE,
  isLikelyBuildBusyPollError,
  resolveUpdateTaskErrorMessage,
} from '@/components/settings/updateGuidance'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import type { ChangelogBlock, LatestChangelog } from '@/types'

function shortHash(hash?: string) {
  if (!hash) return '—'
  return hash.length > 10 ? hash.slice(0, 10) : hash
}

function formatVersionLabel(version: string) {
  return version.toLowerCase() === 'unreleased' ? 'В разработке' : `v${version}`
}

function ChangelogSections({ block }: { block: ChangelogBlock }) {
  const sections = block.sections ?? []
  if (sections.length === 0) return null
  return (
    <div className="space-y-4">
      {sections.map((section) => (
        <div key={section.title}>
          <h5 className="text-sm font-medium tracking-tight">{section.title}</h5>
          <ul className="mt-2 space-y-1.5">
            {section.items.map((item) => (
              <li key={item} className="flex gap-2 text-sm text-muted-foreground">
                <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-primary/70" />
                <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{item}</span>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  )
}

export default function UpdatesTab() {
  const { success, error: notifyError, warning: notifyWarning } = useNotifications()
  const { trackBackgroundTask } = useProgress()
  const { confirm, dialogProps } = useConfirmDialog()
  const [info, setInfo] = useState<{
    updates_available?: boolean
    update_incomplete?: boolean
    return_command?: string | null
    commits_behind?: number
    local_hash?: string
    remote_hash?: string
    error?: string
    frontend_artifact_ready?: boolean
    frontend_artifact_reason?: string
    local_build_risky?: boolean
  } | null>(null)
  const [changelog, setChangelog] = useState<LatestChangelog | null>(null)
  const [loading, setLoading] = useState(true)
  const [checkError, setCheckError] = useState<string | null>(null)
  const [updating, setUpdating] = useState(false)
  const readonly = useHaReplicaReadonly()
  const { backgroundTaskPolling } = useBackgroundTaskState()
  const busy = loading || updating || backgroundTaskPolling
  const [checked, setChecked] = useState('')
  const { isEnabled, isSettingsTabEnabled } = useFeatureModules()
  const diagnostics = isSettingsTabEnabled('tests') && isEnabled('system_updates')
  const requests = useLatestRequest(diagnostics)
  const [serverPending, setServerPending] = useState<number | 'unknown' | null>(null)

  const load = async (force = false) => {
    const current = requests.begin()
    setServerPending(null)
    setLoading(true)
    try {
      // The changelog reads the tracked ref refreshed by this check, including on force.
      const updates = await checkSystemUpdates(force)
      if (!current()) return
      setChecked(new Date().toLocaleTimeString('ru-RU'))
      setInfo(updates)
      setCheckError(updates.error || null)
      setChangelog(null)
      void getLatestChangelog().then(
        (response) => {
          if (current()) setChangelog(response)
        },
        () => null,
      )
      if (diagnostics && !updates.updates_available && !updates.update_incomplete) {
        void getServerConfigPreview()
          .then(({ pending }) => {
            if (current()) setServerPending(Number.isInteger(pending) && pending >= 0 ? pending : 'unknown')
          })
          .catch(() => {
            if (current()) setServerPending('unknown')
          })
      }
    } catch (err) {
      if (!current()) return
      const message = err instanceof ApiError ? err.message : 'Ошибка проверки обновлений'
      setInfo(null)
      setChangelog(null)
      setCheckError(message)
      notifyError(message)
    } finally {
      if (current()) setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [diagnostics])

  const refreshAfterUpdate = () => {
    // The old action must not survive the code switch, even if the restart interrupts the check.
    setInfo(null)
    setChangelog(null)
    setUpdating(false)
    void load(true)
  }

  const handleUpdate = () => {
    const artifactMissing = Boolean(canApply && info?.frontend_artifact_ready === false)
    const artifactReason =
      info?.frontend_artifact_reason || 'Готовой сборки интерфейса для нового коммита нет на GitHub.'
    confirm({
      title: artifactMissing
        ? 'Собрать интерфейс на сервере?'
        : incomplete
          ? 'Завершить обновление?'
          : 'Применить обновление?',
      description: artifactMissing
        ? 'Готовой сборки интерфейса нет — обновление соберёт его на этом сервере.'
        : 'Загрузит новую версию панели, обновит зависимости и перезапустит сервис.',
      alert: artifactMissing
        ? {
            variant: 'danger',
            title: 'Нет готовой сборки интерфейса',
            children: (
              <>
                {artifactReason}
                {info?.local_build_risky
                  ? ' На сервере мало RAM/swap: сборка может упасть с «JavaScript heap out of memory».'
                  : ''}
                <br />
                <br />
                Лучше отменить и повторить, когда CI опубликует сборку (2–5 минут): «Проверить снова».{' '}
                {UPDATE_CONFIRM_DURATION_NOTICE}
              </>
            ),
          }
        : {
            variant: 'warning',
            title: 'Перед обновлением',
            children: (
              <>
                Рекомендуется создать бэкап. Панель перезапустится автоматически через несколько секунд после сборки.
                <br />
                <br />
                {UPDATE_CONFIRM_DURATION_NOTICE}
              </>
            ),
          },
      confirmLabel: artifactMissing ? 'Продолжить со сборкой' : applyLabel,
      destructive: true,
      onConfirm: async () => {
        setUpdating(true)
        try {
          const resp = await applySystemUpdate(artifactMissing)
          trackBackgroundTask(resp.task_id, {
            onComplete: () => {
              refreshAfterUpdate()
              success(
                `${resp.message || 'Обновление применено'}. Обновите страницу (F5) в открытых вкладках панели.`,
              )
            },
            onError: (task, message) => {
              // Код мог уже смениться: показать «Завершить обновление» вместо прежнего состояния.
              refreshAfterUpdate()
              const resolved = resolveUpdateTaskErrorMessage(message, task)
              if (isLikelyBuildBusyPollError(message, task)) {
                notifyWarning(resolved)
                return
              }
              notifyError(resolved)
            },
          })
        } catch (err) {
          setUpdating(false)
          notifyError(err instanceof ApiError ? err.message : 'Ошибка обновления')
        }
      },
    })
  }

  if (loading && !info) {
    return <Spinner label="Проверка обновлений..." className="py-12" />
  }

  const hasUpdate = Boolean(info?.updates_available)
  const incomplete = Boolean(info?.update_incomplete)
  const canApply = hasUpdate || incomplete
  const applyLabel = incomplete ? 'Завершить обновление' : 'Применить обновление'
  const commitsBehind = info?.commits_behind ?? 0
  const latestRelease = changelog?.latest_release
  const pendingRelease = changelog?.pending
  const showPendingUnreleased =
    hasUpdate && pendingRelease?.sections?.length && pendingRelease.version.toLowerCase() === 'unreleased'
  const changelogSourceLabel = changelog?.source === 'git' ? 'из отслеживаемой ветки Git' : 'с GitHub (raw)'
  const statusBadge = incomplete
    ? { variant: 'destructive' as const, label: 'Обновление не завершено' }
    : hasUpdate
      ? { variant: 'warning' as const, label: 'Доступно обновление' }
      : checkError
        ? { variant: 'destructive' as const, label: 'Ошибка проверки' }
        : { variant: 'success' as const, label: 'Актуальная версия' }
  const statusDescription = incomplete
    ? 'Прошлое обновление оборвалось: код уже новый, а зависимости или интерфейс — нет. Завершите его до перезапуска панели.'
    : hasUpdate
      ? 'Новая версия готова к установке. Процесс может занять до 15–20 минут и завершится перезапуском панели.'
      : checkError
        ? 'Проверьте подключение к GitHub и доступ к репозиторию на сервере.'
        : 'Установлена последняя версия с сервера разработчиков. Проверяйте обновления периодически.'

  return (
    <div className="st sv">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <InlineProgressBar active={updating} label="Применение обновления..." />
      <section>
        <div className="st-line">
          <h2>
            <Package />
            Версия панели
          </h2>
          <Button variant="outline" onClick={() => load(true)} disabled={busy}>
            <RefreshCw className={loading ? 'animate-spin' : ''} />
            {loading ? 'Проверка...' : 'Проверить снова'}
          </Button>
        </div>
        <div className="st-stats">
          <div>
            <small>Установлено</small>
            <strong>
              {changelog?.installed_version
                ? formatVersionLabel(changelog.installed_version)
                : shortHash(info?.local_hash)}
            </strong>
            <small>{shortHash(info?.local_hash)}</small>
          </div>
          <div>
            <small>Доступно</small>
            <strong>
              {checkError
                ? '—'
                : latestRelease
                  ? formatVersionLabel(latestRelease.version)
                  : shortHash(info?.remote_hash)}
            </strong>
            <small>{shortHash(info?.remote_hash)}</small>
          </div>
          <div>
            <small>Отставание</small>
            <strong>{checkError || !info ? '—' : commitsBehind}</strong>
            <small>изменений кода</small>
          </div>
          <div>
            <small>Сборка интерфейса</small>
            <b>
              {checkError || !info
                ? 'Не проверена'
                : info.frontend_artifact_ready === false
                  ? 'Не опубликована'
                  : incomplete
                    ? 'Не установлена'
                    : !hasUpdate
                      ? 'Установлена'
                      : info.frontend_artifact_ready
                        ? 'Готова'
                        : 'Нет данных'}
            </b>
            <small>Проверка · {checked || '—'}</small>
          </div>
        </div>
      </section>
      {diagnostics && !canApply && serverPending !== null && serverPending !== 0 && (
        <div role={serverPending === 'unknown' ? 'alert' : 'status'}>
          <SettingsAlert
            variant="warning"
            title={
              serverPending === 'unknown'
                ? 'Состояние настроек сервера неизвестно'
                : 'Осталось обновить настройки сервера · ' + serverPending
            }
          >
            <p>
              {serverPending === 'unknown'
                ? 'Панель не смогла проверить настройки сервера. Повторите проверку или откройте диагностику.'
                : 'Проверьте список изменений в диагностике перед применением.'}
            </p>
            <Button size="sm" variant="outline" className="mt-3" asChild>
              <Link to="/settings/tests?tab=server">Открыть диагностику</Link>
            </Button>
          </SettingsAlert>
        </div>
      )}

      {checkError && (
        <SettingsAlert variant="danger" title="Ошибка проверки">
          {checkError}
        </SettingsAlert>
      )}

      {changelog && !changelog.success && changelog.message && (
        <SettingsAlert variant="info" title="Changelog недоступен">
          {changelog.message}
        </SettingsAlert>
      )}

      <div className="st-grid sv-columns">
        <section>
          <h2>
            <GitCommit />
            {hasUpdate ? 'Что нового' : 'Что изменилось'}{' '}
            {latestRelease && formatVersionLabel(latestRelease.version)}
          </h2>
          {latestRelease?.sections?.length ? (
            <>
              <small>Данные {changelogSourceLabel}</small>
              <ChangelogSections block={latestRelease} />
            </>
          ) : (
            <small>{loading ? 'Загрузка…' : 'Список изменений недоступен'}</small>
          )}
          {showPendingUnreleased && pendingRelease ? (
            <details className="st-divider">
              <summary>Дополнительные изменения в разработке</summary>
              <ChangelogSections block={pendingRelease} />
            </details>
          ) : null}
        </section>
        <section>
          <div className="st-line">
            <h2>
              <Rocket />
              Установка
            </h2>
            {!loading && <Badge variant={statusBadge.variant}>{statusBadge.label}</Badge>}
          </div>
          <small>{loading ? 'Проверяем версию панели…' : statusDescription}</small>
          {incomplete && info?.return_command && (
            <div className="sv-return">
              Возврат к прежней версии на сервере<code className="block break-all">{info.return_command}</code>
            </div>
          )}
          {canApply && (
            <>
              {info?.frontend_artifact_ready === false ? (
                <SettingsAlert variant="danger" title="Готовой сборки интерфейса нет">
                  {info.frontend_artifact_reason || 'Сборки для нового коммита ещё нет на GitHub.'}{' '}
                  {info.local_build_risky ? 'На сервере мало RAM/swap: сборка на сервере может упасть. ' : ''}
                  Лучше дождаться публикации сборки CI (2–5 минут) и нажать «Проверить снова».
                </SettingsAlert>
              ) : null}
              <details className="st-divider">
                <summary>Как проходит обновление</summary>
                <small>{UPDATE_LONG_RUNNING_NOTICE}</small>
                <b>{UPDATE_POLL_BUSY_ALERT_TITLE}</b>
                <small>{UPDATE_POLL_BUSY_ALERT_BODY}</small>
              </details>
              {isSettingsTabEnabled('backup') && <Link to="/settings/backup">Проверить резервные копии →</Link>}
              {readonly && <small>На резервной панели доступен только просмотр.</small>}
              <Button onClick={handleUpdate} disabled={busy || readonly}>
                <Download />
                {updating ? 'Обновление...' : applyLabel}
              </Button>
            </>
          )}
          <div className="st-divider">
            <small>Сайты, nginx, системные пакеты и правила сети настраиваются отдельно.</small>
            {diagnostics && <Link to="/settings/tests?tab=server">Настройки сервера →</Link>}
          </div>
        </section>
      </div>
      <ServiceHistory revision={updating || backgroundTaskPolling} />
    </div>
  )
}
