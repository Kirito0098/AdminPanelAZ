import { ApiError, getRebuildPreflight, rebuildPanel } from '@/api/client'
import {
  UPDATE_CONFIRM_DURATION_NOTICE,
  isLikelyBuildBusyPollError,
  resolveUpdateTaskErrorMessage,
} from '@/components/settings/updateGuidance'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Label } from '@/components/ui/label'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { Monitor, Clock } from 'lucide-react'
import { useEffect, useState } from 'react'
import { formatBytes } from '@/lib/trafficFormat'

export default function PanelRebuildCard({ disabled = false }: { disabled?: boolean }) {
  const { success, error: notifyError, warning: notifyWarning } = useNotifications()
  const { trackBackgroundTask } = useProgress()
  const { confirm, dialogProps } = useConfirmDialog()
  const [rebuilding, setRebuilding] = useState(false)
  const [preflight, setPreflight] = useState<{
    local_build_risky: boolean
    mem_total_kb: number | null
    swap_total_kb: number | null
  } | null>(null)
  const [allowLocalBuild, setAllowLocalBuild] = useState(false)

  useEffect(() => {
    let cancelled = false
    getRebuildPreflight()
      .then((data) => {
        if (!cancelled) setPreflight(data)
      })
      .catch(() => {
        /* без предпроверки карточка работает по-прежнему */
      })
    return () => {
      cancelled = true
    }
  }, [])

  const localBuildRisky = preflight?.local_build_risky === true
  const memoryLabel = preflight
    ? `RAM ${formatBytes((preflight.mem_total_kb ?? 0) * 1024)}, swap ${formatBytes((preflight.swap_total_kb ?? 0) * 1024)}`
    : null

  const handleRebuild = () => {
    confirm({
      title: 'Переустановить интерфейс и перезапустить?',
      description: allowLocalBuild
        ? 'Загрузит готовую сборку интерфейса из GitHub и перезапустит сервис панели. Если сборки для текущего коммита нет, интерфейс будет собран на сервере — локальная сборка разрешена для этого запуска.'
        : 'Загрузит готовую сборку интерфейса из GitHub и перезапустит сервис панели. Если сборки для текущего коммита нет, интерфейс будет собран на сервере только при разрешённой локальной сборке (npm run build:all).',
      alert: {
        variant: 'warning',
        title: 'Панель будет недоступна',
        children: (
          <>
            Сервис перезапустится сразу после переустановки. Не запускайте одновременно с обновлением из Git.
            {localBuildRisky && !allowLocalBuild ? (
              <>
                <br />
                <br />
                На сервере мало RAM/swap: если готовой сборки для текущего коммита нет, локальная сборка не начнётся
                без «Собрать всё равно на сервере» — панель останется на прежней сборке.
              </>
            ) : null}
            <br />
            <br />
            {UPDATE_CONFIRM_DURATION_NOTICE}
          </>
        ),
      },
      confirmLabel: 'Переустановить и перезапустить',
      destructive: true,
      onConfirm: async () => {
        setRebuilding(true)
        try {
          const resp = await rebuildPanel(allowLocalBuild)
          trackBackgroundTask(resp.task_id, {
            onComplete: () => {
              success(resp.message || 'Интерфейс переустановлен, панель перезапускается')
            },
            onError: (task, message) => {
              const resolved = resolveUpdateTaskErrorMessage(message, task)
              if (isLikelyBuildBusyPollError(message, task)) {
                notifyWarning(resolved)
                return
              }
              notifyError(resolved)
            },
          })
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка переустановки интерфейса')
        } finally {
          setRebuilding(false)
        }
      },
    })
  }

  return (
    <section>
      <ConfirmDialogHost dialogProps={dialogProps} />
      <h2>
        <Monitor />
        Переустановка интерфейса
      </h2>
      <small>Переустановить интерфейс панели и Mini App для текущей версии. Затем служба перезапустится.</small>
      {localBuildRisky && (
        <div className="sv-warning">
          <b>Мало RAM/swap для локальной сборки</b>
          <small>{memoryLabel}. Если нет готовой сборки, серверу может не хватить памяти.</small>
          <div className="mt-2 flex items-center gap-2">
            <Checkbox
              id="rebuild-allow-local-build"
              disabled={disabled || rebuilding}
              checked={allowLocalBuild}
              onCheckedChange={setAllowLocalBuild}
            />
            <Label htmlFor="rebuild-allow-local-build">Собрать всё равно на сервере</Label>
          </div>
        </div>
      )}
      <div className="st-foot">
        <small>
          <Clock />
          {localBuildRisky ? 'До 20 минут' : 'Несколько минут'}
        </small>
        <Button variant="outline" disabled={disabled || rebuilding} onClick={handleRebuild}>
          {rebuilding ? 'Переустановка…' : 'Переустановить и перезапустить'}
        </Button>
      </div>
    </section>
  )
}
