import {
  GitBranch,
  CloudDownload,
  Gauge,
  Info,
  PlusCircle,
  Rocket,
  Shield,
  Sparkles,
  Trash2,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import SnapshotStatus from './SnapshotStatus'
import ProviderFileSelection from '@/components/routing/ProviderFileSelection'
import { PIPELINE_STAGES } from '@/components/routing/routingWorkflow'
import type { RoutingWorkflowState } from '@/components/routing/routingWorkflow'
import StatusPanel from '@/components/noc/StatusPanel'
import PipelineStageProgress from '@/components/routing/PipelineStageProgress'
import DeployPreviewPanel from '@/components/routing/DeployPreviewPanel'
import RuntimeBackupsPanel from '@/components/routing/RuntimeBackupsPanel'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { parseTimestamp } from '@/lib/datetime'
import { cn } from '@/lib/utils'
import type {
  AntifilterStatus,
  CidrDbStatus,
  CidrDeployPreview,
  CidrPipelineTask,
  CidrProviderInfo,
  Node,
} from '@/types'
import { STAGE_DEPLOY, nodeStatusRu } from './routingLabels'
import {
  formatDt,
  getPipelineStage,
  isPipelineRunning,
  pendingMatchesStage,
  statusBadgeVariant,
  statusLabel,
  type PipelinePendingAction,
  type PipelineStage,
} from './utils'

interface CidrPipelineTabProps {
  providers: CidrProviderInfo[]
  cidrDb: CidrDbStatus | null
  antifilter: AntifilterStatus | null
  pipelineTask: CidrPipelineTask | null
  pendingPipelineAction: PipelinePendingAction | null
  groupLabels?: ReadonlyMap<number, string>
  nodes: Node[]
  /** Узлы-реплики HA: в списке они есть (ручной ремонт), но помечены. */
  replicaNodeIds?: ReadonlySet<number>
  deployAllOnline: boolean
  deployTargetNodeIds: number[]
  selectedProviderFiles: string[]
  filterAntifilter: boolean
  pipelineBusy: boolean
  /** HA replica: этапы только для просмотра, мутации недоступны. */
  readonly?: boolean
  onFilterAntifilterChange: (v: boolean) => void
  onDeployAllOnlineChange: (v: boolean) => void
  onDeployTargetNodeIdsChange: (ids: number[]) => void
  onSelectedProviderFilesChange: (files: string[]) => void
  onRefreshDb: () => void
  onDownloadSnapshot: () => void
  onRetryFailedProviders: () => void
  onRefreshOne?: (filename: string) => void
  onRefreshAntifilter: () => void
  onGenerate: () => void
  /** Dry-run: оценить бюджет маршрутов по локальной БД без записи файлов. */
  onEstimate: () => void
  onDeploy: () => void
  onClearDb: () => void | Promise<void>
  onOpenCustomWizard: () => void
  onLoadDeployPreview: () => void
  deployPreview: CidrDeployPreview | null
  deployPreviewLoading: boolean
  onRollback: (stamp: string) => void
  recentRollbackStamp?: string | null
  workflow?: RoutingWorkflowState
}

const STAGE_ICONS: Record<PipelineStage, typeof CloudDownload> = {
  1: CloudDownload,
  2: Sparkles,
  3: Rocket,
}

function nodeCheckboxLabel(node: Node, replicaNodeIds?: ReadonlySet<number>): string {
  const status = nodeStatusRu(node.status)
  const role =
    (node.node_kind ?? 'vpn') === 'proxy' ? ' (прокси)' : replicaNodeIds?.has(node.id) ? ' (реплика)' : ''
  return `${node.name}${node.is_local ? ' (локальная)' : ''}${role} — ${status}`
}

interface SnapshotOutcome {
  status: 'partial' | 'error'
  message: string
  problems: { key: string; status: string; reason: string }[]
}

function snapshotOutcome(task: CidrPipelineTask | null): SnapshotOutcome | null {
  if (!task || task.task_type !== 'cidr_db_snapshot') return null
  if (!['completed', 'failed'].includes(task.status)) return null
  const result = task.result
  const rawStatus = typeof result?.status === 'string' ? result.status : null
  const rawMessage = typeof result?.message === 'string' ? result.message.trim() : ''
  const status: SnapshotOutcome['status'] | null =
    rawStatus === 'partial'
      ? 'partial'
      : rawStatus === 'error' || task.status === 'failed' || result?.success === false
        ? 'error'
        : null
  if (!status) return null

  const problems: SnapshotOutcome['problems'] = []
  const perProvider = result?.per_provider
  if (perProvider && typeof perProvider === 'object' && !Array.isArray(perProvider)) {
    for (const [key, value] of Object.entries(perProvider as Record<string, unknown>)) {
      if (!value || typeof value !== 'object') continue
      const entry = value as { status?: unknown; error?: unknown }
      const providerStatus = typeof entry.status === 'string' ? entry.status : ''
      if (providerStatus === 'ok' || providerStatus === 'partial') continue
      problems.push({
        key,
        status: providerStatus || 'error',
        reason: typeof entry.error === 'string' ? entry.error : '',
      })
    }
  }

  const message = rawMessage || task.error || task.message || ''
  if (!message && problems.length === 0) return null
  return { status, message, problems }
}

export default function CidrPipelineTab({
  providers,
  cidrDb,
  antifilter,
  pipelineTask,
  pendingPipelineAction,
  nodes,
  groupLabels,
  replicaNodeIds,
  deployAllOnline,
  deployTargetNodeIds,
  selectedProviderFiles,
  filterAntifilter,
  pipelineBusy,
  readonly = false,
  onFilterAntifilterChange,
  onDeployAllOnlineChange,
  onDeployTargetNodeIdsChange,
  onSelectedProviderFilesChange,
  onRefreshDb,
  onDownloadSnapshot,
  onRetryFailedProviders,
  onRefreshOne,
  onRefreshAntifilter,
  onGenerate,
  onEstimate,
  onDeploy,
  onClearDb,
  onOpenCustomWizard,
  onLoadDeployPreview,
  deployPreview,
  deployPreviewLoading,
  onRollback,
  recentRollbackStamp,
  workflow,
}: CidrPipelineTabProps) {
  const [confirmClear, setConfirmClear] = useState(false)
  const [reserve, setReserve] = useState(false)
  const [confirmSnapshot, setConfirmSnapshot] = useState(false)
  const [clearing, setClearing] = useState(false)
  const [loadStage, buildStage, deployStage] = PIPELINE_STAGES

  const scrollToStage = (anchorId: string) => {
    document.getElementById(anchorId)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  const vpnNodes = nodes.filter((node) => (node.node_kind ?? 'vpn') === 'vpn')
  const regular = vpnNodes.filter((node) => !replicaNodeIds?.has(node.id))
  const replicas = vpnNodes.filter((node) => replicaNodeIds?.has(node.id))
  const onlineNodes = regular.filter((node) => node.status === 'online')
  const allSelected = onlineNodes.length > 0 && onlineNodes.every((n) => deployTargetNodeIds.includes(n.id))
  const selectedReplicas = replicas.filter((node) => deployTargetNodeIds.includes(node.id))
  const deployDisabled =
    pipelineBusy ||
    readonly ||
    selectedProviderFiles.length === 0 ||
    deployAllOnline ||
    !deployTargetNodeIds.length ||
    deployTargetNodeIds.some((id) => !vpnNodes.some((node) => node.id === id && node.status === 'online'))
  const refreshDisabled = pipelineBusy || readonly || selectedProviderFiles.length === 0
  const failedProviderCount = providers.filter(
    (p) => cidrDb?.providers?.[p.filename]?.refresh_status === 'error',
  ).length
  const refreshLabel =
    selectedProviderFiles.length > 0 && selectedProviderFiles.length < providers.length
      ? `Обновить выбранные (${selectedProviderFiles.length})`
      : 'Обновить из интернета'

  const activeStage =
    pipelineTask && isPipelineRunning(pipelineTask) ? getPipelineStage(pipelineTask.task_type) : null
  const highlightedStage = activeStage ?? pendingPipelineAction?.stage ?? null
  const snapshot = snapshotOutcome(pipelineTask)

  const toggleNode = (nodeId: number, checked: boolean) => {
    if (checked) {
      onDeployTargetNodeIdsChange([...new Set([...deployTargetNodeIds, nodeId])])
    } else {
      onDeployTargetNodeIdsChange(deployTargetNodeIds.filter((id) => id !== nodeId))
    }
  }

  const targetRow = (node: Node) => {
    const selected = deployTargetNodeIds.includes(node.id)
    const group = groupLabels?.get(node.id)
    return (
      <div key={node.id} className="flex items-center gap-2">
        <input
          id={`deploy-node-${node.id}`}
          type="checkbox"
          checked={selected}
          disabled={
            readonly || pipelineBusy || deployPreviewLoading || (!selected && node.status !== 'online')
          }
          onChange={(event) => toggleNode(node.id, event.target.checked)}
          className="h-4 w-4 rounded border disabled:opacity-50"
        />
        <Label htmlFor={`deploy-node-${node.id}`} className="cursor-pointer break-words text-sm">
          {group
            ? `${group} · ${node.name} (основной) — ${nodeStatusRu(node.status)}`
            : nodeCheckboxLabel(node, replicaNodeIds)}
        </Label>
      </div>
    )
  }

  const needsDeployHint = useMemo(() => {
    const compile = cidrDb?.last_compile_at
    if (!compile?.finished_at || compile.status !== 'completed') return false
    const deploy = cidrDb?.last_deploy
    if (!deploy?.finished_at) return true
    const compileAt = parseTimestamp(compile.finished_at)
    const deployAt = parseTimestamp(deploy.finished_at)
    if (compileAt && deployAt && compileAt.getTime() > deployAt.getTime()) return true
    if (compile.artifact_stamp && deploy.artifact_stamp && compile.artifact_stamp !== deploy.artifact_stamp) {
      return true
    }
    return false
  }, [cidrDb?.last_compile_at, cidrDb?.last_deploy])

  return (
    <div className="rt-stages space-y-6">
      {readonly && (
        <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-sm text-amber-950 dark:text-amber-100">
          HA-реплика: изменения только на главном узле. Этапы доступны только для просмотра.
        </div>
      )}

      <div className="sticky top-14 z-20 -mx-1 rounded-lg border bg-background/95 px-3 py-2 backdrop-blur supports-[backdrop-filter]:bg-background/80">
        <div className="flex flex-wrap items-center gap-2">
          {PIPELINE_STAGES.map((item) => {
            const step = workflow?.steps.find((s) => s.stage === item.stage)
            const isCurrent = workflow?.currentStage === item.stage
            const Icon = STAGE_ICONS[item.stage]
            return (
              <button
                key={item.id}
                type="button"
                title={item.description}
                data-progress={highlightedStage === item.stage || isCurrent ? 'active' : step?.status}
                aria-current={isCurrent ? 'step' : undefined}
                onClick={() => scrollToStage(item.id)}
                className={cn(
                  'inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs transition-colors hover:bg-muted',
                  isCurrent && 'border-primary bg-primary/10 text-primary',
                  step?.status === 'done' &&
                    !isCurrent &&
                    'border-emerald-500/30 text-emerald-700 dark:text-emerald-400',
                )}
              >
                <Icon size={13} />
                <span className="font-medium">
                  {item.stage}. {item.shortLabel}
                </span>
              </button>
            )
          })}
          {workflow?.currentStage === 4 && (
            <span className="text-xs text-muted-foreground ml-auto">
              Следующий шаг → <strong className="text-foreground">включить провайдеров</strong>
            </span>
          )}
        </div>
      </div>

      <p className="rt-hint">
        Загрузка и сборка меняют только данные контроллера. На выбранные узлы файлы попадут при развёртывании.
      </p>

      <div id={loadStage.id} className="scroll-mt-24">
        <StatusPanel title={`Этап ${loadStage.stage} — ${loadStage.label}`} icon={CloudDownload}>
          <section className="rt-source rt-git">
            <div>
              <GitBranch size={19} />
              <strong>Готовая база с GitHub</strong>
              <small>Основной способ</small>
            </div>
            <p id="cidr-snapshot-hint">
              Скачивается вся база. Свои сети, ASN и более свежие локальные записи сохранятся.
            </p>
            <SnapshotStatus
              key={String(pipelineBusy)}
              disabled={pipelineBusy || readonly}
              download={() => setConfirmSnapshot(true)}
            />
          </section>
          <details className="rt-reserve" onToggle={(e) => setReserve(e.currentTarget.open)}>
            <summary>Резервный способ · собрать на сервере</summary>
            <p>
              Сервер опросит источники для отмеченных ниже провайдеров. Это дольше и создаёт нагрузку на
              сервер.
            </p>
            <div>
              {failedProviderCount > 0 && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={pipelineBusy || readonly}
                  onClick={onRetryFailedProviders}
                >
                  Повторить ошибочные ({failedProviderCount})
                </Button>
              )}
              <Button size="sm" disabled={refreshDisabled} onClick={onRefreshDb}>
                <CloudDownload size={14} className="mr-1.5" />
                {refreshLabel}
              </Button>
            </div>
          </details>
          <ProviderFileSelection
            providers={providers}
            cidrDb={cidrDb}
            selectedFiles={selectedProviderFiles}
            onSelectedFilesChange={onSelectedProviderFilesChange}
            disabled={pipelineBusy || readonly}
            idPrefix="ingest-provider"
            onRefreshOne={onRefreshOne}
            showQuickIngest={reserve && Boolean(onRefreshOne)}
          />

          <div className="space-y-4 mb-6 mt-4">
            <div className="rounded-lg border p-4">
              <div className="rt-source-tools">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={pipelineBusy || readonly}
                  onClick={onOpenCustomWizard}
                >
                  <PlusCircle size={14} className="mr-1.5" />
                  Добавить ASN или сеть
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  className="text-destructive hover:text-destructive"
                  disabled={pipelineBusy || readonly || selectedProviderFiles.length === 0}
                  onClick={() => setConfirmClear(true)}
                >
                  <Trash2 size={14} className="mr-1.5" />
                  Очистить БД
                </Button>
              </div>
              {snapshot && (
                <div
                  className={cn(
                    'mb-4 rounded-md border px-4 py-3 text-sm',
                    snapshot.status === 'error'
                      ? 'border-destructive/40 bg-destructive/10'
                      : 'border-amber-500/40 bg-amber-500/10',
                  )}
                >
                  <div className="font-medium">
                    {snapshot.status === 'partial' ? 'Снимок загружен частично' : 'Снимок не загружен'}
                  </div>
                  {snapshot.message && (
                    <div className="mt-1 text-xs break-words text-muted-foreground">{snapshot.message}</div>
                  )}
                  {snapshot.problems.length > 0 && (
                    <ul className="mt-2 space-y-1 text-xs">
                      {snapshot.problems.map((problem) => (
                        <li key={problem.key}>
                          <span className="font-medium">{problem.key}</span> — {statusLabel(problem.status)}
                          {problem.reason ? `: ${problem.reason}` : ''}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
              <PipelineStageProgress
                task={pipelineTask}
                stage={1}
                ingestKind="providers"
                starting={pendingMatchesStage(pendingPipelineAction, 1, 'providers')}
              />
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 text-sm">
                <div className="rounded-md border bg-muted/20 p-3">
                  <div className="text-xs text-muted-foreground">Последнее обновление</div>
                  <div className="font-medium">{formatDt(cidrDb?.last_refresh_finished)}</div>
                  <Badge variant={statusBadgeVariant(cidrDb?.last_refresh_status)} className="mt-1">
                    {statusLabel(cidrDb?.last_refresh_status)}
                  </Badge>
                </div>
                <div className="rounded-md border bg-muted/20 p-3">
                  <div className="text-xs text-muted-foreground">CIDR в БД</div>
                  <div className="mono text-xl font-bold tabular-nums">
                    {(cidrDb?.total_cidrs ?? 0).toLocaleString('ru-RU')}
                  </div>
                </div>
                <div className="rounded-md border bg-muted/20 p-3">
                  <div className="text-xs text-muted-foreground">Кто запустил</div>
                  <div className="text-xs break-all">{cidrDb?.last_refresh_triggered_by ?? '—'}</div>
                </div>
              </div>
            </div>

            <div className="rounded-lg border p-4">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-sm font-medium">Antifilter.download</div>
                  <div className="text-xs text-muted-foreground">
                    Заблокированные подсети → SQLite; применяются при сборке списков (этап 2)
                  </div>
                </div>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={pipelineBusy || readonly}
                  onClick={onRefreshAntifilter}
                >
                  <Shield size={14} className="mr-1.5" />
                  Обновить antifilter
                </Button>
              </div>
              <PipelineStageProgress
                task={pipelineTask}
                stage={1}
                ingestKind="antifilter"
                starting={pendingMatchesStage(pendingPipelineAction, 1, 'antifilter')}
              />
              <div className="grid gap-4 sm:grid-cols-2 text-sm">
                <div className="rounded-md border bg-muted/20 p-3">
                  <div className="text-xs text-muted-foreground">Подсетей в БД</div>
                  <div className="mono text-xl font-bold tabular-nums">
                    {(antifilter?.cidr_count ?? 0).toLocaleString('ru-RU')}
                  </div>
                </div>
                <div className="rounded-md border bg-muted/20 p-3">
                  <div className="text-xs text-muted-foreground">Последнее обновление</div>
                  <div className="font-medium">{formatDt(antifilter?.last_refreshed_at)}</div>
                  <Badge variant={statusBadgeVariant(antifilter?.refresh_status)} className="mt-1">
                    {statusLabel(antifilter?.refresh_status)}
                  </Badge>
                </div>
              </div>
            </div>
          </div>
        </StatusPanel>
      </div>

      <div id={buildStage.id} className="scroll-mt-24">
        <StatusPanel title={`Этап ${buildStage.stage} — ${buildStage.label}`} icon={Sparkles}>
          <PipelineStageProgress
            task={pipelineTask}
            stage={2}
            starting={pendingMatchesStage(pendingPipelineAction, 2)}
          />
          <p className="mb-4 text-sm text-muted-foreground">
            Панель соберёт файлы для выбранных провайдеров ({selectedProviderFiles.length} из{' '}
            {providers.length}).
          </p>

          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between mb-4">
            <div className="flex items-center gap-2">
              <input
                id="filter-antifilter"
                type="checkbox"
                checked={filterAntifilter}
                onChange={(e) => onFilterAntifilterChange(e.target.checked)}
                className="h-4 w-4 rounded border"
              />
              <Label htmlFor="filter-antifilter" className="text-sm cursor-pointer">
                Фильтр по antifilter.download
              </Label>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="secondary"
              disabled={pipelineBusy || readonly || selectedProviderFiles.length === 0}
              onClick={onGenerate}
            >
              <Sparkles size={14} className="mr-1.5" />
              {selectedProviderFiles.length > 0 && selectedProviderFiles.length < providers.length
                ? `Собрать (${selectedProviderFiles.length})`
                : 'Собрать списки'}
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={pipelineBusy || readonly || selectedProviderFiles.length === 0}
              onClick={onEstimate}
              title="Dry-run: оценка бюджета маршрутов без записи файлов"
            >
              <Gauge size={14} className="mr-1.5" />
              Оценить
            </Button>
          </div>
          <p className="mt-2 text-xs text-muted-foreground">
            Оценка (dry-run) считает бюджет маршрутов по локальной БД — файлы на контроллере и узлах не
            меняются.
          </p>

          {(cidrDb?.runtime_backups?.length ?? 0) > 0 && (
            <RuntimeBackupsPanel
              backups={cidrDb!.runtime_backups!}
              pipelineBusy={deployDisabled || deployPreviewLoading}
              recentRollbackStamp={recentRollbackStamp}
              onRollback={onRollback}
            />
          )}
        </StatusPanel>
      </div>

      <div id={deployStage.id} className="scroll-mt-24">
        <StatusPanel title={`Этап ${deployStage.stage} — ${deployStage.label}`} icon={Rocket}>
          <PipelineStageProgress
            task={pipelineTask}
            stage={3}
            starting={pendingMatchesStage(pendingPipelineAction, 3)}
          />
          <p className="mb-4 text-sm text-muted-foreground">
            Отправка готовых списков с контроллера на выбранные узлы AntiZapret. Файлы провайдеров:{' '}
            {selectedProviderFiles.length} из {providers.length} (выбор на этапе 1).
          </p>

          {needsDeployHint && (
            <div className="mb-4 flex items-start gap-2 rounded-md border border-sky-500/40 bg-sky-500/10 px-4 py-3 text-sm text-sky-950 dark:text-sky-100">
              <Info size={16} className="mt-0.5 shrink-0" />
              <span>
                Списки уже собраны на контроллере. Следующий шаг —{' '}
                <strong>{STAGE_DEPLOY.toLowerCase()}</strong> на выбранные узлы, затем включение провайдеров
                на вкладке «Провайдеры».
              </span>
            </div>
          )}

          <div className="mb-4 space-y-3 rounded-md border p-4">
            <div className="flex items-center gap-2">
              <input
                id="deploy-all-online"
                type="checkbox"
                checked={allSelected}
                disabled={!onlineNodes.length || readonly || pipelineBusy || deployPreviewLoading}
                onChange={(event) => {
                  // Фиксируем явные ID, чтобы подключившийся позже узел не попал в отправку.
                  onDeployAllOnlineChange(false)
                  onDeployTargetNodeIdsChange(event.target.checked ? onlineNodes.map((node) => node.id) : [])
                }}
                className="h-4 w-4 rounded border"
              />
              <Label htmlFor="deploy-all-online" className="cursor-pointer text-sm font-medium">
                Все доступные VPN-узлы ({onlineNodes.length})
              </Label>
            </div>
            <div className="space-y-2 pl-1">
              <p className="text-xs text-muted-foreground">В группе HA выберите основной узел.</p>
              {regular.length ? regular.map(targetRow) : <p>Нет доступных VPN-узлов</p>}
              {replicas.length > 0 && (
                <details className="rt-repairs">
                  <summary>Ручное восстановление реплик · выбрано {selectedReplicas.length}</summary>
                  {replicas.map(targetRow)}
                </details>
              )}
              {selectedReplicas.length > 0 && (
                <p className="text-xs text-amber-700 dark:text-amber-400">
                  Будут заменены файлы реплик · {selectedReplicas.map((node) => node.name).join(', ')}
                </p>
              )}
              {!deployTargetNodeIds.length && (
                <p className="text-xs text-muted-foreground">Выберите узел для отправки.</p>
              )}
            </div>
          </div>

          {cidrDb?.last_deploy && (
            <div className="rt-last mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4 text-sm">
              <div className="rounded-md border p-3">
                <div className="text-xs text-muted-foreground">Последнее {STAGE_DEPLOY.toLowerCase()}</div>
                <div className="font-medium">{formatDt(cidrDb.last_deploy.finished_at)}</div>
                <Badge variant={statusBadgeVariant(cidrDb.last_deploy.status)} className="mt-1">
                  {statusLabel(cidrDb.last_deploy.status)}
                </Badge>
              </div>
              <div className="rounded-md border p-3">
                <div className="text-xs text-muted-foreground">Узлов успешно</div>
                <div className="mono text-xl font-bold tabular-nums">
                  {(cidrDb.last_deploy.nodes_deployed ?? 0).toLocaleString('ru-RU')}
                </div>
              </div>
              <div className="rounded-md border p-3">
                <div className="text-xs text-muted-foreground">Отправлено файлов</div>
                <div className="mono text-xl font-bold tabular-nums">
                  {(cidrDb.last_deploy.pushed_count ?? 0).toLocaleString('ru-RU')}
                </div>
              </div>
              <div className="rounded-md border p-3">
                <div className="text-xs text-muted-foreground">Пропущено / ошибки</div>
                <div className="mono text-xl font-bold tabular-nums">
                  {(
                    (cidrDb.last_deploy.nodes_skipped ?? 0) + (cidrDb.last_deploy.nodes_failed ?? 0)
                  ).toLocaleString('ru-RU')}
                </div>
              </div>
            </div>
          )}

          {(cidrDb?.last_deploy?.per_node?.some((entry) => entry.status === 'warning') ?? false) && (
            <div className="mb-4 rounded-md border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm">
              <div className="font-medium">Предупреждения HA-репликации</div>
              <ul className="mt-1 space-y-0.5 text-xs text-amber-800 dark:text-amber-200">
                {cidrDb!
                  .last_deploy!.per_node!.filter((entry) => entry.status === 'warning')
                  .map((entry) => (
                    <li key={`${entry.node_id}-${entry.node_name ?? ''}-${entry.error ?? ''}`}>
                      {entry.node_name ?? `Узел #${entry.node_id}`}: {entry.error}
                    </li>
                  ))}
              </ul>
            </div>
          )}

          <DeployPreviewPanel preview={deployPreview} loading={deployPreviewLoading} />

          <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center">
            <Button
              size="sm"
              variant="outline"
              disabled={deployDisabled || deployPreviewLoading}
              onClick={onLoadDeployPreview}
            >
              Предпросмотр
            </Button>
            <Button size="sm" disabled={deployDisabled || deployPreviewLoading} onClick={onDeploy}>
              <Rocket size={14} className="mr-1.5" />
              Развернуть на выбранные
            </Button>
          </div>

          <div className="mt-3 flex items-start gap-2 rounded-md border border-dashed p-3 text-xs text-muted-foreground">
            <Info size={14} className="mt-0.5 shrink-0" />
            <span>
              {STAGE_DEPLOY} только отправляет файлы на узел. После включения провайдеров на вкладке
              «Провайдеры» примените <strong className="text-foreground">маршрутизацию</strong>, чтобы правила
              вступили в силу и профили WireGuard/AmneziaWG обновились.
            </span>
          </div>
        </StatusPanel>
      </div>

      {(cidrDb?.history?.length ?? 0) > 0 && (
        <StatusPanel title="История обновлений БД" icon={CloudDownload}>
          <div className="rounded-md border overflow-hidden">
            <Table containerClassName="max-h-64">
              <TableHeader className="sticky top-0 z-10 bg-muted/95">
                <TableRow>
                  <TableHead>Начало</TableHead>
                  <TableHead>Окончание</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead className="text-right">CIDR</TableHead>
                  <TableHead>Кто запустил</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {cidrDb!.history!.map((h) => (
                  <TableRow key={h.id}>
                    <TableCell className="text-xs">{formatDt(h.started_at)}</TableCell>
                    <TableCell className="text-xs">{formatDt(h.finished_at)}</TableCell>
                    <TableCell>
                      <Badge variant={statusBadgeVariant(h.status)}>{statusLabel(h.status)}</Badge>
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs tabular-nums">
                      {(h.total_cidrs ?? 0).toLocaleString('ru-RU')}
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">{h.triggered_by ?? '—'}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </StatusPanel>
      )}

      <ConfirmDialog
        className="rt-modal rt-confirm"
        open={confirmSnapshot}
        onOpenChange={setConfirmSnapshot}
        title="Загрузить готовую CIDR БД с GitHub?"
        description="Снимок с GitHub заменит пулы всех провайдеров в локальной SQLite. Провайдеры, обновлённые локально позже даты снимка, и свои ASN/CIDR (custom-ips.txt) не затрагиваются. Файлы на узлах не изменятся до этапа 3."
        confirmLabel="Загрузить с GitHub"
        onConfirm={() => {
          setConfirmSnapshot(false)
          onDownloadSnapshot()
        }}
        alert={{
          variant: 'warning',
          title: 'Замена пулов провайдеров',
          children:
            'Текущие пулы провайдеров в SQLite будут заменены данными из последнего снимка на GitHub. При частичной загрузке часть провайдеров останется на прежних данных.',
        }}
      />

      <ConfirmDialog
        className="rt-modal rt-confirm"
        open={confirmClear}
        onOpenChange={setConfirmClear}
        title="Удалить списки из базы?"
        description={
          selectedProviderFiles.length === 0
            ? 'Сначала выберите хотя бы одного провайдера на этапе 1.'
            : selectedProviderFiles.length < providers.length
              ? `Будут удалены записи SQLite для ${selectedProviderFiles.length} выбранных провайдеров. Файлы на узлах не затрагиваются.`
              : 'Будут удалены все записи провайдеров в SQLite на контроллере. Файлы на узлах не затрагиваются.'
        }
        confirmLabel="Очистить"
        destructive
        loading={clearing}
        onConfirm={async () => {
          setClearing(true)
          try {
            await onClearDb()
            setConfirmClear(false)
          } finally {
            setClearing(false)
          }
        }}
        alert={{
          variant: 'warning',
          title: 'Необратимо на контроллере',
          children: 'После очистки потребуется повторная загрузка из интернета.',
        }}
      />
    </div>
  )
}
