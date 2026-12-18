import { GitBranch, Layers, Route, Shield } from 'lucide-react'
import { useEffect, useState } from 'react'
import { getRouteBudget } from '@/api/client'
import MetricCard from '@/components/noc/MetricCard'
import StatusPanel from '@/components/noc/StatusPanel'
import type { RoutingWorkflowState } from '@/components/routing/routingWorkflow'
import { PercentBar } from '@/components/ui/percent-bar'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import type { AntifilterStatus, RouteBudgetInfo, RoutingOverview } from '@/types'
import { formatDt } from './utils'

interface RoutingOverviewTabProps {
  data: RoutingOverview
  antifilter: AntifilterStatus | null
  workflow: RoutingWorkflowState
  /** Меняется после сборки/развёртывания (например, finished_at из cidrDb) — по нему перезапрашивается бюджет. */
  budgetVersion?: string | number
  /** Активный узел: бюджет читается с него, ответы прежнего узла отбрасываются. */
  nodeId: number | null
}

export default function RoutingOverviewTab({
  data,
  antifilter,
  workflow,
  budgetVersion,
  nodeId,
}: RoutingOverviewTabProps) {
  const stats = data.route_stats
  const [routeBudget, setRouteBudget] = useState<RouteBudgetInfo | null>(null)
  const [budgetError, setBudgetError] = useState<string | null>(null)
  const [budgetRetry, setBudgetRetry] = useState(0)
  const requests = useLatestRequest(nodeId)

  useEffect(() => {
    const isCurrent = requests.begin()
    setBudgetError(null)
    void getRouteBudget()
      .then((budget) => {
        if (isCurrent()) {
          setRouteBudget(budget)
          setBudgetError(null)
        }
      })
      .catch((err) => {
        if (!isCurrent()) return
        setRouteBudget(null)
        setBudgetError(err instanceof Error ? err.message : 'Не удалось загрузить бюджет маршрутов')
      })
  }, [budgetVersion, nodeId, requests, budgetRetry])

  const budgetFromArtifacts = routeBudget?.source === 'artifacts'
  const budgetFromNode = routeBudget?.source === 'node'
  const budgetSourceLabel = budgetFromNode
    ? 'По фактическим маршрутам узла'
    : budgetFromArtifacts
      ? 'По собранным файлам на контроллере'
      : 'По последней оценке обновления CIDR'
  const budgetSourceHint = budgetFromNode
    ? 'route-ips.txt на узле: включённые AP-*, свой include-ips.txt и встроенные списки'
    : budgetFromArtifacts
      ? 'Лимит и занятость посчитаны по AP-*-include-ips.txt на контроллере'
      : 'Значения из последней задачи оценки (dry-run) обновления CIDR'
  const budgetSourceTone = budgetFromNode
    ? 'border-sky-500/40 text-sky-700 dark:text-sky-300'
    : budgetFromArtifacts
      ? 'border-emerald-500/40 text-emerald-700 dark:text-emerald-300'
      : 'text-muted-foreground'
  const budgetSourceBadge = budgetFromNode ? 'узел' : budgetFromArtifacts ? 'артефакты' : 'оценка'
  const budgetOverLimit =
    routeBudget?.limit != null && (routeBudget.used ?? 0) > routeBudget.limit
  const budgetPanelDiffers =
    routeBudget?.panel_used != null && routeBudget.panel_used !== routeBudget.used

  return (
    <div className="space-y-6">
      {budgetError && (
        <div className="rounded-xl border border-destructive/40 bg-destructive/5 p-4">
          <div className="text-sm font-medium">Бюджет маршрутов OpenVPN недоступен</div>
          <p className="mt-1 text-xs text-muted-foreground">{budgetError}</p>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="mt-3"
            onClick={() => setBudgetRetry((n) => n + 1)}
          >
            Повторить
          </Button>
        </div>
      )}
      {!budgetError && !routeBudget && (
        <div className="rounded-xl border bg-card p-4">
          <Skeleton className="h-5 w-48" />
          <Skeleton className="mt-3 h-2 w-full" />
        </div>
      )}

      {routeBudget?.available && routeBudget.limit != null && routeBudget.used != null && (
        <div className="rounded-xl border bg-card p-4">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-sm font-medium">Бюджет маршрутов OpenVPN</div>
              {budgetFromNode && (
                <div className="text-sm">
                  на узле {routeBudget.used.toLocaleString('ru-RU')} из {routeBudget.limit.toLocaleString('ru-RU')}, свободно{' '}
                  {(routeBudget.remaining ?? 0).toLocaleString('ru-RU')}
                </div>
              )}
              <div className="text-xs text-muted-foreground">
                {budgetSourceLabel}
                {routeBudget.finished_at ? ` · ${formatDt(routeBudget.finished_at)}` : ''}
              </div>
              {budgetPanelDiffers && (
                <div className="text-xs text-muted-foreground">
                  панель собрала {routeBudget.panel_used?.toLocaleString('ru-RU')}
                </div>
              )}
            </div>
            <div className="flex items-center gap-2">
              <Badge variant="outline" className={`text-[10px] ${budgetSourceTone}`} title={budgetSourceHint}>
                {budgetSourceBadge}
              </Badge>
              {budgetOverLimit && (
                <Badge variant="destructive" title="Фактическое число маршрутов больше лимита OpenVPN">
                  лимит превышен
                </Badge>
              )}
              <Badge variant={routeBudget.remaining === 0 ? 'destructive' : 'secondary'}>
                осталось {(routeBudget.remaining ?? 0).toLocaleString('ru-RU')} из {routeBudget.limit.toLocaleString('ru-RU')}
              </Badge>
            </div>
          </div>
          <PercentBar
            value={routeBudget.used ?? 0}
            max={Math.max(routeBudget.limit ?? 1, 1)}
            className="h-2"
          />
          {routeBudget.warning && (
            <p className="mt-2 text-xs text-amber-600 dark:text-amber-400">{routeBudget.warning}</p>
          )}
        </div>
      )}

      {routeBudget && !routeBudget.available && (
        <div className="rounded-xl border bg-card p-4">
          <div className="text-sm font-medium">Бюджет маршрутов OpenVPN</div>
          <p className="mt-1 text-xs text-muted-foreground">
            {routeBudget.message || 'Бюджет будет посчитан после первой оценки или сборки'}
          </p>
        </div>
      )}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <MetricCard
          label="Провайдеры активны"
          value={workflow.enabledCount.toLocaleString('ru-RU')}
          icon={Route}
          accent="cyan"
          sub={`из ${workflow.onNodeCount} на узле · ${data.providers.length} всего`}
        />
        <MetricCard
          label="Маршруты в config"
          value={stats.config_include_total.toLocaleString('ru-RU')}
          icon={GitBranch}
          accent="green"
          sub="*include-ips.txt"
        />
        <MetricCard
          label="route-ips.txt"
          value={stats.result_route_ips_count.toLocaleString('ru-RU')}
          icon={Layers}
          accent={stats.result_route_ips_exists ? 'green' : 'amber'}
          sub={stats.result_route_ips_exists ? 'Сгенерирован' : 'Не сгенерирован'}
        />
        <MetricCard
          label="Antifilter"
          value={(antifilter?.cidr_count ?? 0).toLocaleString('ru-RU')}
          icon={Shield}
          accent="cyan"
          sub="Заблокированные подсети"
        />
      </div>

      <StatusPanel title="Статистика маршрутов" icon={Route}>
        <div className="space-y-3 text-sm">
          <div className="flex justify-between">
            <span className="text-muted-foreground">Обновлено</span>
            <span className="tabular-nums">{formatDt(data.timestamp)}</span>
          </div>
          {Object.keys(stats.config_include_per_file).length > 0 && (
            <div className="border-t pt-3 space-y-2">
              <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                Записей по файлам
              </div>
              {Object.entries(stats.config_include_per_file)
                .sort(([, a], [, b]) => b - a)
                .slice(0, 8)
                .map(([file, count]) => (
                  <div key={file} className="flex justify-between gap-2">
                    <span className="truncate text-xs text-muted-foreground">{file}</span>
                    <span className="mono text-xs font-medium tabular-nums">{count.toLocaleString('ru-RU')}</span>
                  </div>
                ))}
            </div>
          )}
        </div>
      </StatusPanel>
    </div>
  )
}
