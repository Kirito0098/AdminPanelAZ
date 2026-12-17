import { AlertTriangle, CloudDownload, Database, FileOutput, Rocket, Shield } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { pluralRu } from '@/lib/plural'
import type { AntifilterStatus, CidrDbStatus, CidrDegradationAlert } from '@/types'
import { STAGE_BUILD, STAGE_DEPLOY, STAGE_LOAD } from './routingLabels'
import { formatDt, pluralFiles, statusBadgeVariant, statusLabel } from './utils'

function alertKey(alert: CidrDegradationAlert, index: number): string {
  return `${alert.scope}-${alert.provider_key ?? 'global'}-${alert.level}-${index}`
}

function alertLabel(alert: CidrDegradationAlert): string {
  const provider = alert.provider_key ? `${alert.provider_key}: ` : ''
  return `${provider}${alert.message}`
}

interface PipelineStatusBarProps {
  cidrDb: CidrDbStatus | null
  antifilter: AntifilterStatus | null
}

function deployNodeSummary(lastDeploy: NonNullable<CidrDbStatus['last_deploy']>) {
  const perNode = lastDeploy.per_node ?? []
  if (perNode.length === 0) {
    return null
  }
  return perNode
    .map((entry) => {
      const name = entry.node_name ?? `#${entry.node_id}`
      const label = statusLabel(entry.status)
      const detail = entry.status === 'warning' && entry.error ? ` (${entry.error})` : ''
      return `${name}: ${label}${detail}`
    })
    .join(' · ')
}

export default function PipelineStatusBar({ cidrDb, antifilter }: PipelineStatusBarProps) {
  const hasAlerts = (cidrDb?.alerts?.length ?? 0) > 0
  const lastCompile = cidrDb?.last_compile_at
  const lastDeploy = cidrDb?.last_deploy
  const nodeSummary = lastDeploy ? deployNodeSummary(lastDeploy) : null

  return (
    <div className="rounded-lg border bg-card p-4">
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6">
        <div className="flex items-start gap-3">
          <div className="rounded-md bg-muted p-2 text-primary">
            <Database size={16} />
          </div>
          <div className="min-w-0">
            <div className="text-xs text-muted-foreground">CIDR в БД</div>
            <div className="mono text-lg font-bold tabular-nums">{(cidrDb?.total_cidrs ?? 0).toLocaleString('ru-RU')}</div>
            <Badge variant={statusBadgeVariant(cidrDb?.last_refresh_status)} className="mt-1">
              {statusLabel(cidrDb?.last_refresh_status)}
            </Badge>
          </div>
        </div>

        <div className="flex items-start gap-3">
          <div className="rounded-md bg-muted p-2 text-primary">
            <CloudDownload size={16} />
          </div>
          <div className="min-w-0">
            <div className="text-xs text-muted-foreground">
              <span className="sm:hidden">{STAGE_LOAD}</span>
              <span className="hidden sm:inline">Последняя {STAGE_LOAD.toLowerCase()}</span>
            </div>
            <div className="text-sm font-medium tabular-nums">{formatDt(cidrDb?.last_refresh_finished)}</div>
            <div className="text-xs text-muted-foreground truncate">
              {cidrDb?.last_refresh_triggered_by ?? '—'}
            </div>
          </div>
        </div>

        <div className="flex items-start gap-3">
          <div className="rounded-md bg-muted p-2 text-primary">
            <FileOutput size={16} />
          </div>
          <div className="min-w-0">
            <div className="text-xs text-muted-foreground">
              <span className="sm:hidden">{STAGE_BUILD}</span>
              <span className="hidden sm:inline">Последняя {STAGE_BUILD.toLowerCase()}</span>
            </div>
            {lastCompile ? (
              <>
                <div className="text-sm font-medium tabular-nums">{formatDt(lastCompile.finished_at)}</div>
                <div className="text-xs text-muted-foreground tabular-nums">
                  {pluralFiles(lastCompile.files_updated ?? 0)}
                </div>
                <Badge variant={statusBadgeVariant(lastCompile.status)} className="mt-1">
                  {statusLabel(lastCompile.status)}
                </Badge>
              </>
            ) : (
              <div className="text-sm text-muted-foreground">Ещё не выполнялся</div>
            )}
          </div>
        </div>

        <div className="flex items-start gap-3">
          <div className="rounded-md bg-muted p-2 text-primary">
            <Rocket size={16} />
          </div>
          <div className="min-w-0">
            <div className="text-xs text-muted-foreground">
              <span className="sm:hidden">{STAGE_DEPLOY}</span>
              <span className="hidden sm:inline">Последнее {STAGE_DEPLOY.toLowerCase()}</span>
            </div>
            {lastDeploy ? (
              <>
                <div className="text-sm font-medium tabular-nums">{formatDt(lastDeploy.finished_at)}</div>
                <div className="text-xs text-muted-foreground tabular-nums">
                  {(lastDeploy.nodes_deployed ?? 0) > 0 &&
                    `${pluralRu(lastDeploy.nodes_deployed ?? 0, ['узел', 'узла', 'узлов'])}, `}
                  {pluralFiles(lastDeploy.pushed_count ?? 0)}
                  {(lastDeploy.nodes_skipped ?? 0) > 0 &&
                    `, пропущено: ${(lastDeploy.nodes_skipped ?? 0).toLocaleString('ru-RU')}`}
                  {(lastDeploy.failed_count ?? 0) > 0 &&
                    `, ошибок: ${(lastDeploy.failed_count ?? 0).toLocaleString('ru-RU')}`}
                </div>
                {nodeSummary && (
                  <div className="text-xs text-muted-foreground truncate" title={nodeSummary}>
                    {nodeSummary}
                  </div>
                )}
                <Badge variant={statusBadgeVariant(lastDeploy.status)} className="mt-1">
                  {statusLabel(lastDeploy.status)}
                </Badge>
              </>
            ) : (
              <div className="text-sm text-muted-foreground">Ещё не выполнялся</div>
            )}
          </div>
        </div>

        <div className="flex items-start gap-3">
          <div className="rounded-md bg-muted p-2 text-primary">
            <Shield size={16} />
          </div>
          <div className="min-w-0">
            <div className="text-xs text-muted-foreground">
              <span className="sm:hidden">Antifilter</span>
              <span className="hidden sm:inline">Antifilter.download</span>
            </div>
            <div className="mono text-lg font-bold tabular-nums">{(antifilter?.cidr_count ?? 0).toLocaleString('ru-RU')}</div>
            <div className="text-xs text-muted-foreground tabular-nums">{formatDt(antifilter?.last_refreshed_at)}</div>
          </div>
        </div>

        <div className="flex items-start gap-3">
          <div className={`rounded-md p-2 ${hasAlerts ? 'bg-amber-500/10 text-amber-700' : 'bg-muted text-muted-foreground'}`}>
            <AlertTriangle size={16} />
          </div>
          <div className="min-w-0">
            <div className="text-xs text-muted-foreground">
              <span className="sm:hidden">Алерты</span>
              <span className="hidden sm:inline">Предупреждения</span>
            </div>
            {hasAlerts ? (
              <div className="text-sm text-amber-700 dark:text-amber-300">
                {cidrDb!.alerts!.length} активных
              </div>
            ) : (
              <div className="text-sm font-medium text-emerald-700 dark:text-emerald-400">Нет ошибок</div>
            )}
          </div>
        </div>
      </div>

      {hasAlerts && (
        <div className="mt-3 rounded-md border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-800 dark:text-amber-200 space-y-1">
          {cidrDb?.alerts?.map((alert, index) => (
            <div key={alertKey(alert, index)}>{alertLabel(alert)}</div>
          ))}
        </div>
      )}
    </div>
  )
}
