import './RelayOperations.css'
import { pluralRu } from '@/lib/plural'
import { useEffect, useState } from 'react'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { Link } from 'react-router-dom'
import { CheckCircle2, Download, GitCommit, Package, RefreshCw, Rocket, Server, Sparkles } from 'lucide-react'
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
  SettingsCard as Card,
  SettingsCardContent as CardContent,
  SettingsCardDescription as CardDescription,
  SettingsCardHeader as CardHeader,
  SettingsCardTitle as CardTitle,
} from '@/components/settings/SettingsCard'
import {
  SettingsCollapsible,
  SettingsPanel,
  SettingsStatCard,
  SettingsToolbar,
} from '@/components/settings/SettingsChrome'
import {
  UPDATE_CONFIRM_DURATION_NOTICE,
  UPDATE_LONG_RUNNING_NOTICE,
  UPDATE_POLL_BUSY_ALERT_BODY,
  UPDATE_POLL_BUSY_ALERT_TITLE,
  isLikelyBuildBusyPollError,
  resolveUpdateTaskErrorMessage,
} from '@/components/settings/updateGuidance'
import Spinner from '@/components/ui/Spinner'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import type { ChangelogBlock, LatestChangelog } from '@/types'

const UPDATE_STEPS = [
  { icon: GitCommit, label: 'Загрузка кода', detail: 'git fetch и pull с GitHub' },
  { icon: Package, label: 'Зависимости', detail: 'pip install и при необходимости npm ci' },
  { icon: Rocket, label: 'Интерфейс', detail: 'готовый dist из GitHub или npm run build:all' },
  { icon: Server, label: 'Перезапуск', detail: 'adminpanelaz через systemd' },
] as const

function shortHash(hash?: string) {
  if (!hash) return '—'
  return hash.length > 10 ? hash.slice(0, 10) : hash
}

function UpdatePipeline() {
  return (
    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
      {UPDATE_STEPS.map((step, index) => (
        <div key={step.label} className="flex items-start gap-3 rounded-lg border bg-muted/15 p-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <step.icon size={16} />
          </div>
          <div className="min-w-0">
            <p className="text-xs font-medium text-muted-foreground">Шаг {index + 1}</p>
            <p className="text-sm font-semibold leading-tight">{step.label}</p>
            <p className="mt-0.5 text-[11px] leading-snug text-muted-foreground">{step.detail}</p>
          </div>
        </div>
      ))}
    </div>
  )
}

function formatVersionLabel(version: string) {
  return version.toLowerCase() === 'unreleased' ? 'В разработке' : `v${version}`
}

function changelogItemCount(block: ChangelogBlock) {
  return (block.sections ?? []).reduce((sum, section) => sum + section.items.length, 0)
}

function ChangelogSections({ block }: { block: ChangelogBlock }) {
  const sections = block.sections ?? []
  if (sections.length === 0) return null
  return (
    <div className="space-y-4">
      {sections.map((section) => (
        <section key={section.title}>
          <h5 className="text-sm font-medium tracking-tight">{section.title}</h5>
          <ul className="mt-2 space-y-1.5">
            {section.items.map((item) => (
              <li key={item} className="flex gap-2 text-sm text-muted-foreground">
                <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-primary/70" />
                <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{item}</span>
              </li>
            ))}
          </ul>
        </section>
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
  const [changelogOpen, setChangelogOpen] = useState(false)
  const [pendingChangelogOpen, setPendingChangelogOpen] = useState(false)
  const { isEnabled, isSettingsTabEnabled } = useFeatureModules()
  const diagnostics = isSettingsTabEnabled('tests') && isEnabled('system_updates')
  const requests = useLatestRequest(diagnostics)
  const [serverPending, setServerPending] = useState<number | 'unknown' | null>(null)

  const load = async (force = false) => {
    const current = requests.begin()
    setServerPending(null)
    setLoading(true)
    try {
      const [updates, changelogResp] = await Promise.all([
        checkSystemUpdates(force),
        getLatestChangelog().catch(() => null),
      ])
      if (!current()) return
      setInfo(updates)
      setCheckError(updates.error || null)
      setChangelog(changelogResp)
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
      setCheckError(message)
      notifyError(message)
    } finally {
      if (current()) setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [diagnostics])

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
              setUpdating(false)
              success(`${resp.message || 'Обновление применено'}. Обновите страницу (F5) в открытых вкладках панели.`)
              void load()
            },
            onError: (task, message) => {
              setUpdating(false)
              // Код мог уже смениться: показать «Завершить обновление» вместо прежнего состояния.
              void load(true)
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
  const changelogSourceLabel = changelog?.source === 'git' ? 'с origin/main на GitHub' : 'с GitHub (raw)'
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
    <div className="ro-ops space-y-4">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <InlineProgressBar active={updating} label="Применение обновления..." />

      <SettingsToolbar
        title="Версия панели"
        meta={statusDescription}
        actions={
          <>
            <Badge variant={statusBadge.variant}>{statusBadge.label}</Badge>
            <Button
              variant="outline"
              size="sm"
              className="shrink-0 gap-2"
              onClick={() => load(true)}
              disabled={loading || updating}
            >
              <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
              {loading ? 'Проверка...' : 'Проверить снова'}
            </Button>
          </>
        }
      />

      {info ? (
        <div className="ro-stats">
          <SettingsStatCard
            label="Установлено"
            value={changelog?.installed_version ? `v${changelog.installed_version}` : shortHash(info.local_hash)}
            hint={`сборка ${shortHash(info.local_hash)}`}
            icon={GitCommit}
          />
          <SettingsStatCard
            label="Доступно"
            value={latestRelease ? formatVersionLabel(latestRelease.version) : shortHash(info.remote_hash)}
            hint={`сборка ${shortHash(info.remote_hash)}`}
            icon={Server}
          />
          <SettingsStatCard
            label="Отставание"
            value={commitsBehind}
            hint="изменений кода до обновления"
            icon={Download}
          />
          <SettingsStatCard
            label="Статус"
            value={<span className="text-sm">{statusBadge.label}</span>}
            hint={
              incomplete
                ? 'можно завершить ниже'
                : hasUpdate
                  ? 'обновление готово к установке'
                  : checkError
                    ? 'проверка не удалась'
                    : 'обновлений нет'
            }
          />
        </div>
      ) : null}

      <div className="ro-note">
        <p>
          Обновятся код, зависимости и интерфейс панели. Nginx, сайты, системные пакеты и сетевые правила настраиваются
          отдельно.
        </p>
        {diagnostics && (serverPending === null || serverPending === 0) && (
          <Link to="/settings/tests?tab=server">Настройки сервера →</Link>
        )}
      </div>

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

      {latestRelease?.sections?.length ? (
        <SettingsCollapsible
          open={changelogOpen}
          onOpenChange={setChangelogOpen}
          title={`${hasUpdate ? 'Что нового в доступной версии' : 'Состав последнего обновления'} — ${formatVersionLabel(latestRelease.version)}`}
          description={`${changelogItemCount(latestRelease)} ${pluralRu(changelogItemCount(latestRelease), ['пункт', 'пункта', 'пунктов'])} · данные загружены ${changelogSourceLabel}`}
          icon={<Sparkles size={16} />}
        >
          <ChangelogSections block={latestRelease} />
        </SettingsCollapsible>
      ) : null}

      {showPendingUnreleased && pendingRelease ? (
        <SettingsCollapsible
          open={pendingChangelogOpen}
          onOpenChange={setPendingChangelogOpen}
          title="Дополнительные изменения в разработке"
          description="Попадут в установку вместе с обновлением"
          icon={<Sparkles size={16} />}
        >
          <ChangelogSections block={pendingRelease} />
        </SettingsCollapsible>
      ) : null}

      {canApply ? (
        <Card>
          <CardHeader>
            <div className="flex items-start gap-3">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <Rocket size={16} aria-hidden />
              </div>
              <div>
                <CardTitle>{incomplete ? 'Завершить обновление' : 'Установить обновление'}</CardTitle>
                <CardDescription className="mt-1">
                  Выполнит полный цикл обновления и перезапустит панель автоматически
                </CardDescription>
              </div>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <UpdatePipeline />
            {incomplete && info?.return_command ? (
              <SettingsAlert variant="info" title="Если завершить не получается">
                Прежнюю версию вернёт команда на сервере:
                <code className="mt-2 block break-all font-mono text-xs">{info.return_command}</code>
              </SettingsAlert>
            ) : null}
            {info?.frontend_artifact_ready === false ? (
              <SettingsAlert variant="danger" title="Готовой сборки интерфейса нет">
                {info.frontend_artifact_reason || 'Сборки для нового коммита ещё нет на GitHub.'}{' '}
                {info.local_build_risky ? 'На сервере мало RAM/swap: сборка на сервере может упасть. ' : ''}
                Лучше дождаться публикации сборки CI (2–5 минут) и нажать «Проверить снова».
              </SettingsAlert>
            ) : null}
            <SettingsAlert variant="info" title="Длительность обновления">
              {UPDATE_LONG_RUNNING_NOTICE}
            </SettingsAlert>
            <SettingsAlert variant="info" title={UPDATE_POLL_BUSY_ALERT_TITLE}>
              {UPDATE_POLL_BUSY_ALERT_BODY}
            </SettingsAlert>
            <SettingsAlert variant="warning" title="Перед обновлением">
              Панель сама сделает{' '}
              <Link to="/settings/backup" className="font-medium text-primary underline-offset-4 hover:underline">
                резервную копию
              </Link>{' '}
              базы и настроек, а при нехватке места или ошибке pip обновление не начнётся. Панель ненадолго
              перезапустится — дождитесь завершения процесса.
            </SettingsAlert>
            <div className="flex flex-col gap-3 border-t pt-4 sm:flex-row sm:items-center sm:justify-between">
              <p className="text-xs text-muted-foreground">Прогресс отображается в строке состояния вверху страницы</p>
              <Button
                variant="destructive"
                size="lg"
                className="gap-2 sm:shrink-0"
                onClick={handleUpdate}
                disabled={updating}
              >
                <Download size={18} />
                {updating ? 'Обновление...' : applyLabel}
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : !checkError && info ? (
        !latestRelease?.sections?.length ? (
          <SettingsPanel>
            <div className="flex flex-col items-center gap-3 py-6 text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <CheckCircle2 size={24} />
              </div>
              <div>
                <p className="text-sm font-semibold">Всё в порядке</p>
                <p className="mt-1 max-w-md text-sm text-muted-foreground">
                  Версия{' '}
                  <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-xs">{shortHash(info.local_hash)}</code>{' '}
                  совпадает с актуальной на GitHub. Новых обновлений нет.
                </p>
              </div>
            </div>
          </SettingsPanel>
        ) : null
      ) : null}
    </div>
  )
}
