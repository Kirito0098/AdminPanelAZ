import { RefreshCw, Route, Search } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { refreshAwg2ClientRoutes } from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import Spinner from '@/components/ui/Spinner'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { protocolLabel } from '@/lib/vpnTypes'
import type { Awg2HealthResponse, Awg2RouteClientResult, Awg2RoutesRefreshResponse } from '@/types'
import { AWG2_INSTALL_CMD } from './utils'

interface RoutesTabProps {
  health: Awg2HealthResponse | null
  /** HA replica: пересчёт маршрутов только для просмотра. */
  readonly?: boolean
}

function RouteBadges({ client }: { client: Awg2RouteClientResult }) {
  if (client.error) {
    return <Badge variant="destructive" title={client.error}>Ошибка</Badge>
  }
  if (client.changed) {
    return <Badge variant="warning">Обновится</Badge>
  }
  return <Badge variant="secondary">Актуален</Badge>
}

export default function RoutesTab({ health, readonly = false }: RoutesTabProps) {
  const { success, error: notifyError } = useNotifications()
  const { trackBackgroundTask } = useProgress()
  const { confirm, dialogProps } = useConfirmDialog()
  const installed = Boolean(health?.installed)

  const [result, setResult] = useState<Awg2RoutesRefreshResponse | null>(null)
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
          success(
            updated > 0
              ? `Требуют обновления ${updated} из ${total} профилей`
              : 'Маршруты всех профилей актуальны',
          )
        } else {
          success(`AWG2: обновлено ${updated} из ${total} профилей`)
          setAppliedSummary(data.summary)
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

  const summary = result?.summary
  const changed = result?.clients.filter((client) => client.changed).length ?? 0
  const failed = Number(summary?.failed ?? 0)

  function askRefresh() {
    confirm({
      title: 'Обновить маршруты AWG 2.0?',
      description: (
        <>
          Панель перезапишет строку <code>AllowedIPs</code> в {changed} из {summary?.total ?? 0} профилей
          по текущему списку CIDR. Ключи, IP и параметры обфускации остаются прежними; профили полного
          туннеля vpn не затрагиваются.
        </>
      ),
      confirmLabel: 'Обновить маршруты',
      onConfirm: () => runRefresh(false),
    })
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Route className="h-5 w-5" />
            Маршруты клиентов {protocolLabel('amneziawg2')}
          </CardTitle>
          <CardDescription>
            Overlay AZ-AWG2 зашивает CIDR-список в <code>AllowedIPs</code> только при создании клиента,
            поэтому после обновления списка AntiZapret существующие профили остаются со старыми
            маршрутами. Пересчёт берёт <code>/etc/wireguard/ips</code> и подсеть/DNS из{' '}
            <code>services.env</code>, меняет только строку <code>AllowedIPs</code> и заново выпускает
            <code>.vpn</code>/QR.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => void runRefresh(true)} disabled={loading || busy}>
            <Search className="h-4 w-4" />
            Проверить
          </Button>
          <Button size="sm" onClick={askRefresh} disabled={loading || busy || changed === 0 || readonly}>
            <RefreshCw className="h-4 w-4" />
            Обновить маршруты
          </Button>
          {(loading || busy) && <Spinner />}
        </CardContent>
      </Card>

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

      {appliedSummary && (
        <SettingsAlert variant={Number(appliedSummary.failed ?? 0) > 0 ? 'warning' : 'info'} title="Готово">
          Обновлено: {appliedSummary.updated} из {appliedSummary.total}, без изменений:{' '}
          {appliedSummary.unchanged}, ошибок: {appliedSummary.failed}.
          {summary && (
            <>
              {' '}
              Сейчас требуют повторного обновления: {summary.updated}
              {' '}
              из {summary.total}.
            </>
          )}
        </SettingsAlert>
      )}

      {!appliedSummary && summary && (
        <SettingsAlert variant={failed > 0 ? 'warning' : 'info'} title={result?.dry_run ? 'Предпросмотр' : 'Готово'}>
          {result?.dry_run ? 'Файлы профилей не изменялись. ' : ''}
          Профилей: {summary.total}, обновлено: {summary.updated}, без изменений: {summary.unchanged}, ошибок:{' '}
          {summary.failed}. Маршрутов в списке: {result?.routes?.length ?? 0}.
        </SettingsAlert>
      )}

      {result && result.clients.length > 0 && (
        <Card>
          <CardContent className="pt-6">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Клиент</TableHead>
                  <TableHead className="w-24 text-right">Добавлено</TableHead>
                  <TableHead className="w-24 text-right">Убрано</TableHead>
                  <TableHead className="w-32">Статус</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {result.clients.map((client) => (
                  <TableRow key={`${client.tunnel ?? 'antizapret'}-${client.name}`}>
                    <TableCell className="font-medium">{client.name}</TableCell>
                    <TableCell className="text-right text-emerald-600">+{client.added.length}</TableCell>
                    <TableCell className="text-right text-amber-600">−{client.removed.length}</TableCell>
                    <TableCell>
                      <RouteBadges client={client} />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}

      <ConfirmDialogHost dialogProps={dialogProps} />
    </div>
  )
}
