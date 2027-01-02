import { RefreshCw, Route, Search, Check, ChevronDown } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { refreshAwg2ClientRoutes } from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { protocolLabel } from '@/lib/vpnTypes'
import type { Awg2HealthResponse, Awg2RoutesRefreshResponse } from '@/types'
import { AWG2_INSTALL_CMD } from './utils'

interface RoutesTabProps {
  health: Awg2HealthResponse | null
  /** HA replica: пересчёт маршрутов только для просмотра. */
  readonly?: boolean
}

export default function RoutesTab({ health, readonly = false }: RoutesTabProps) {
  const { success, error: notifyError } = useNotifications()
  const { trackBackgroundTask } = useProgress()
  const { confirm, dialogProps } = useConfirmDialog()
  const installed = Boolean(health?.installed)

  const [result, setResult] = useState<Awg2RoutesRefreshResponse | null>(null)
  const [send, setSend] = useState<string[]>([])
  const [query, search] = useState('')
  const [only, filter] = useState(true)
  const [appliedSummary, setAppliedSummary] = useState<Awg2RoutesRefreshResponse['summary'] | null>(null)
  const [haErrors, setHaErrors] = useState<Array<{ node_name?: string | null; error?: string | null }>>([])
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)

  const runRefresh = useCallback(
    async (dryRun: boolean) => {
      if (!installed) return
      if (dryRun) setLoading(true)
      else {
        setBusy(true)
        setHaErrors([])
      }
      setLoadError(null)
      try {
        const data = await refreshAwg2ClientRoutes({ dry_run: dryRun })
        setResult(data)
        const updated = Number(data.summary?.updated ?? 0)
        const total = Number(data.summary?.total ?? 0)
        if (dryRun) {
          setAppliedSummary(null)
          setSend([])
        } else {
          success(`AWG2: обновлено ${updated} из ${total} профилей`)
          setAppliedSummary(data.summary)
          setSend(data.clients.filter((x) => x.changed && !x.error).map((x) => x.name))
          setHaErrors(data.ha?.errors ?? [])
          const taskId = data.ha?.task_id
          if (taskId) {
            trackBackgroundTask(taskId, {
              onComplete: () => success(`HA-синхронизация ${protocolLabel('amneziawg2')} завершена`),
              onError: (task, errMessage) => notifyError(task?.error || task?.message || errMessage),
            })
          }
          if (Number(data.summary?.failed ?? 0) > 0) {
            notifyError(`Не удалось обновить профилей: ${data.summary?.failed}`)
          }
          // Перечитываем фактическое состояние профилей без записи: таблица и
          // сводка показывают уже применённый результат, а не «будет обновлено».
          const fresh = await refreshAwg2ClientRoutes({ dry_run: true })
          setResult(fresh)
        }
      } catch (err) {
        const message = err instanceof Error ? err.message : 'Не удалось пересчитать маршруты AWG2'
        setLoadError(message)
        notifyError(message)
      } finally {
        setLoading(false)
        setBusy(false)
      }
    },
    [installed, notifyError, success, trackBackgroundTask],
  )

  useEffect(() => {
    void runRefresh(true)
  }, [runRefresh])

  if (!installed) {
    return (
      <SettingsAlert variant="warning" title="AZ-AWG2 не установлен">
        <p>Обновление маршрутов станет доступно после установки оверлея AZ-AWG2 на узел.</p>
        <code className="mt-2 block break-all rounded bg-muted px-2 py-1 text-xs">{AWG2_INSTALL_CMD}</code>
      </SettingsAlert>
    )
  }

  const all = result?.clients ?? []
  const needs = all.filter((x) => x.changed || x.error)
  const limited = only && needs.length > 0
  const rows = (limited ? needs : all).filter((x) => x.name.toLowerCase().includes(query.trim().toLowerCase()))
  const count = all.filter((x) => x.changed && !x.error).length
  function askRefresh() {
    confirm({
      title: 'Обновить маршруты AWG 2.0?',
      description: (
        <>
          Панель перезапишет строку <code>AllowedIPs</code> в {count} из {all.length} профилей по текущему списку CIDR.
          Ключи, IP и параметры обфускации остаются прежними; профили полного туннеля vpn не затрагиваются.
        </>
      ),
      confirmLabel: 'Обновить маршруты',
      onConfirm: () => runRefresh(false),
    })
  }

  return (
    <div className="space-y-4">
      {haErrors.length > 0 && (
        <SettingsAlert variant="warning" title="HA-синхронизация: предупреждения">
          <ul className="list-disc space-y-1 pl-4">
            {haErrors.map((item) => (
              <li key={`${item.node_name ?? 'node'}-${item.error ?? 'sync'}`}>
                {item.node_name ? `${item.node_name}: ` : ''}
                {item.error || 'ошибка синхронизации'}
              </li>
            ))}
          </ul>
        </SettingsAlert>
      )}

      {loadError && (
        <SettingsAlert variant="danger" title="Не удалось пересчитать маршруты">
          {loadError}
        </SettingsAlert>
      )}

      <div className="aw-panels">
        <section className="aw-box">
          <header>
            <div>
              <h2>
                <Route />
                Маршруты AntiZapret
              </h2>
              <p>Меняются сети в клиентских профилях. Полный VPN, ключи и адреса клиентов сохранятся.</p>
            </div>
            <div className="aw-buttons">
              <Button size="sm" variant="outline" disabled={busy || loading} onClick={() => void runRefresh(true)}>
                <RefreshCw />
                Проверить
              </Button>
              <Button size="sm" disabled={!count || busy || loading || readonly || !!loadError} onClick={askRefresh}>
                Обновить маршруты
              </Button>
            </div>
          </header>
          {send.length > 0 && (
            <div className="aw-note">
              <strong>
                <Check />
                Передайте новые файлы .vpn или QR-коды
              </strong>
              <p>{send.join(' · ')}</p>
            </div>
          )}
          {appliedSummary && (
            <p role="status">
              Обновлено {appliedSummary.updated} из {appliedSummary.total} · Ошибок {appliedSummary.failed}
            </p>
          )}
          {result && (
            <>
              <div className="aw-summary" aria-live="polite">
                <span>
                  Профили <b>{all.length}</b>
                </span>
                <span>
                  Требуют обновления <b>{count}</b>
                </span>
                <span>
                  Без изменений <b>{result.summary.unchanged}</b>
                </span>
                <span>
                  Ошибки <b>{result.summary.failed}</b>
                </span>
                <span>
                  Сети <b>{result.routes?.length ?? 0}</b>
                </span>
              </div>
              <div className="aw-filters">
                <label>
                  <Search />
                  <input
                    type="search"
                    aria-label="Поиск по клиентам"
                    placeholder="Поиск по клиентам"
                    value={query}
                    onChange={(e) => search(e.target.value)}
                  />
                </label>
                {needs.length > 0 && (
                  <label>
                    <input type="checkbox" checked={limited} onChange={(e) => filter(e.target.checked)} />
                    Только изменения и ошибки
                  </label>
                )}
              </div>
              {query && count > 0 && (
                <p>Поиск фильтрует список. Обновление затронет все профили с изменениями ({count}).</p>
              )}
              <div className="aw-list">
                {rows.map((c) => (
                  <details key={c.name} open={limited && rows.length <= 3} className="aw-client">
                    <summary>
                      <b>{c.name}</b>
                      <span>{c.error ? 'Ошибка' : c.changed ? 'Обновится' : 'Актуален'}</span>
                      <ChevronDown />
                    </summary>
                    {c.error ? (
                      <p role="alert">{c.error}</p>
                    ) : c.changed ? (
                      <div className="aw-diff">
                        {c.added.map((x) => (
                          <code key={'+' + x}>+ {x}</code>
                        ))}
                        {c.removed.map((x) => (
                          <code key={'-' + x} className="minus">
                            − {x}
                          </code>
                        ))}
                      </div>
                    ) : (
                      <p>Список сетей совпадает с текущим.</p>
                    )}
                  </details>
                ))}
                {!rows.length && (
                  <p>{query ? 'Клиент не найден. Попробуйте другое имя.' : 'Профилей AntiZapret нет.'}</p>
                )}
              </div>
            </>
          )}
          {!result && loading && <p>Проверяем профили…</p>}
          {readonly && <p>Для применения выберите основной узел HA.</p>}
        </section>
      </div>
      <ConfirmDialogHost dialogProps={dialogProps} />
    </div>
  )
}
