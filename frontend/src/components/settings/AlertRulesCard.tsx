import { FormEvent, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { BellOff, BellRing, Pencil, Plus, RefreshCw, Trash2 } from 'lucide-react'
import {
  ApiError,
  createAlertRule,
  deleteAlertRule,
  getAlertMetrics,
  getAlertRules,
  getNodes,
  updateAlertRule,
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
import Spinner from '@/components/ui/Spinner'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useNotifications } from '@/context/NotificationContext'
import { formatDateTime } from '@/lib/datetime'
import { LABEL_COOLDOWN_MIN } from '@/lib/uiLabels'
import { cn } from '@/lib/utils'
import type { AlertMetricInfo, AlertRule, Node } from '@/types'

const MAX_THRESHOLD = 1_000_000_000

const OPERATORS = [
  { id: 'gt', label: '>', name: 'больше' },
  { id: 'gte', label: '≥', name: 'больше или равно' },
  { id: 'lt', label: '<', name: 'меньше' },
  { id: 'lte', label: '≤', name: 'меньше или равно' },
  { id: 'eq', label: '=', name: 'равно' },
] as const

const COOLDOWN_PRESETS = [15, 30, 60, 120] as const

const controlBtnClass = (active: boolean) =>
  cn(
    'inline-flex h-10 min-w-10 items-center justify-center rounded-lg border px-3 text-sm font-medium transition-all',
    active
      ? 'border-primary/40 bg-primary/5 text-primary ring-1 ring-primary/20'
      : 'hover:border-muted-foreground/30 [@media(hover:hover)]:hover:bg-muted/50',
  )

function FormField({ label, htmlFor, children }: { label: string; htmlFor?: string; children: ReactNode }) {
  return (
    <div className="space-y-2">
      <Label htmlFor={htmlFor} className="text-sm">
        {label}
      </Label>
      {children}
    </div>
  )
}
function ListRow({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col gap-3 rounded-lg border bg-card/50 p-3 transition-colors [@media(hover:hover)]:hover:bg-muted/30 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0 flex-1">{children}</div>
      {action && <div className="flex shrink-0 flex-wrap items-center gap-2">{action}</div>}
    </div>
  )
}

function PanelEmpty({
  icon: Icon,
  title,
  description,
}: {
  icon: typeof BellRing
  title: string
  description: string
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-muted-foreground/20 bg-muted/10 px-4 py-10 text-center">
      <Icon className="mb-2 h-8 w-8 text-muted-foreground/70" />
      <p className="text-sm font-medium">{title}</p>
      <p className="mt-1 max-w-md text-xs text-muted-foreground">{description}</p>
    </div>
  )
}

export default function AlertRulesCard({ readonly = false }: { readonly?: boolean }) {
  const { success, error: notifyError } = useNotifications()
  const { confirm, dialogProps } = useConfirmDialog()
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [rules, setRules] = useState<AlertRule[]>([])
  const [metrics, setMetrics] = useState<AlertMetricInfo[]>([])
  const [nodes, setNodes] = useState<Node[]>([])
  const editor = useRef<HTMLDetailsElement>(null)
  const [editing, setEditing] = useState<AlertRule | null>(null)
  const [name, setName] = useState('')
  const [metric, setMetric] = useState('ovpn_online_total')
  const [operator, setOperator] = useState('gt')
  const [threshold, setThreshold] = useState('50')
  const [nodeId, setNodeId] = useState<string>('')
  const [cooldownMinutes, setCooldownMinutes] = useState(30)

  const changed = editing
    ? name !== editing.name ||
      metric !== editing.metric ||
      operator !== editing.operator ||
      Number(threshold) !== editing.threshold ||
      nodeId !== String(editing.node_id ?? '') ||
      cooldownMinutes !== editing.cooldown_minutes
    : Boolean(name.trim())
  useUnsavedGuard(changed)
  function startEdit(rule: AlertRule | null) {
    setEditing(rule)
    setName(rule?.name ?? '')
    setMetric(rule?.metric ?? metrics[0]?.id ?? 'ovpn_online_total')
    setOperator(rule?.operator ?? 'gt')
    setThreshold(String(rule?.threshold ?? 50))
    setNodeId(String(rule?.node_id ?? ''))
    setCooldownMinutes(rule?.cooldown_minutes ?? 30)
    if (editor.current) {
      editor.current.open = Boolean(rule)
      if (rule) {
        editor.current.scrollIntoView?.({ block: 'start' })
        editor.current.querySelector('input')?.focus()
      }
    }
  }
  const selectedMetric = useMemo(() => metrics.find((item) => item.id === metric), [metrics, metric])

  const enabledCount = useMemo(() => rules.filter((r) => r.enabled).length, [rules])

  const loadData = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const [rulesData, metricsData, nodesData] = await Promise.all([
        getAlertRules(),
        getAlertMetrics(),
        getNodes(),
      ])
      setRules(rulesData)
      setMetrics(metricsData)
      setNodes(nodesData)
      setMetric((current) =>
        metricsData.length > 0 && !metricsData.some((item) => item.id === current)
          ? metricsData[0].id
          : current,
      )
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Не удалось загрузить правила уведомлений'
      setLoadError(message)
      notifyError(message)
    } finally {
      setLoading(false)
    }
  }, [notifyError])

  useEffect(() => {
    void loadData()
  }, [loadData])

  const metricLabel = (id: string) => metrics.find((item) => item.id === id)?.label || id
  const operatorLabel = (id: string) => OPERATORS.find((item) => item.id === id)?.label || id
  const nodeLabel = (id: number | null) => {
    if (!id) return null
    return nodes.find((n) => n.id === id)?.name || `узел #${id}`
  }

  const handleMetricChange = (value: string) => {
    setMetric(value)
    if (!metrics.find((item) => item.id === value)?.requires_node) {
      setNodeId('')
    }
  }

  const handleSave = async (e: FormEvent) => {
    e.preventDefault()
    if (readonly || saving) return
    if (!name.trim()) {
      notifyError('Укажите название правила')
      return
    }
    if (selectedMetric?.requires_node && !nodeId) {
      notifyError('Выберите узел для этой метрики')
      return
    }
    const thresholdValue = threshold.trim() === '' ? Number.NaN : Number(threshold)
    if (!(thresholdValue >= 0 && thresholdValue <= MAX_THRESHOLD)) {
      notifyError('Порог: число от 0 до 1 000 000 000')
      return
    }
    setSaving(true)
    try {
      const payload = {
        name: name.trim(),
        metric,
        operator,
        threshold: thresholdValue,
        cooldown_minutes: cooldownMinutes,
        node_id: selectedMetric?.requires_node && nodeId ? Number(nodeId) : null,
      }
      if (editing) {
        const updated = await updateAlertRule(editing.id, payload)
        setRules((prev) => prev.map((rule) => (rule.id === updated.id ? updated : rule)))
      } else {
        const created = await createAlertRule(payload)
        setRules((prev) => [...prev, created])
      }
      startEdit(null)
      success(editing ? 'Правило обновлено' : 'Правило уведомления создано')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения правила')
    } finally {
      setSaving(false)
    }
  }

  const handleToggle = async (rule: AlertRule, enabled: boolean) => {
    if (readonly || saving) return
    setSaving(true)
    try {
      const updated = await updateAlertRule(rule.id, { enabled })
      setRules((prev) => prev.map((item) => (item.id === rule.id ? updated : item)))
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка обновления правила')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = (rule: AlertRule) => {
    if (readonly || saving) return
    confirm({
      title: 'Удалить правило?',
      description: <>Правило «{rule.name}» будет удалено без возможности восстановления.</>,
      confirmLabel: 'Удалить',
      destructive: true,
      onConfirm: async () => {
        try {
          setSaving(true)
          await deleteAlertRule(rule.id)
          setRules((prev) => prev.filter((item) => item.id !== rule.id))
          success('Правило удалено')
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка удаления правила')
        } finally {
          setSaving(false)
        }
      },
    })
  }

  if (loading) {
    return <Spinner label="Загрузка правил уведомлений..." className="py-12" />
  }

  if (loadError) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Правила уведомлений</CardTitle>
        </CardHeader>
        <CardContent>
          <SettingsAlert variant="danger" title="Не удалось загрузить правила уведомлений">
            <div className="space-y-3">
              <p>{loadError}</p>
              <Button type="button" variant="outline" size="sm" onClick={() => void loadData()}>
                <RefreshCw size={14} aria-hidden />
                Повторить
              </Button>
            </div>
          </SettingsAlert>
        </CardContent>
      </Card>
    )
  }

  return (
    <div className="space-y-4">
      <ConfirmDialogHost dialogProps={dialogProps} />

      <Card>
        <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-3">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <BellRing size={16} aria-hidden />
            </span>
            <div className="min-w-0">
              <CardTitle>Правила уведомлений</CardTitle>
              <CardDescription className="mt-1">
                Свои условия поверх порогов CPU и RAM — число клиентов, недоступность узла и т.д. Доставка в
                Telegram зависит от настроек подписки.
              </CardDescription>
            </div>
          </div>
          <Badge variant={enabledCount > 0 ? 'default' : 'secondary'} className="shrink-0 tabular-nums">
            {enabledCount} / {rules.length} вкл.
          </Badge>
        </CardHeader>
        <CardContent className="space-y-5">
          <InlineProgressBar active={saving} label="Сохранение правила…" />

          <details className="group scroll-mt-24" ref={editor}>
            <summary className="text-sm cursor-pointer font-medium text-primary mb-3">
              {editing ? 'Редактирование · ' + editing.name : 'Добавить правило'}
            </summary>
            <fieldset disabled={readonly || saving}>
              <form onSubmit={handleSave} className="space-y-4 rounded-lg border bg-muted/15 p-4">
                {!editing && !name && (
                  <div className="flex flex-wrap gap-2">
                    {[
                      ['node_offline_seconds', 'Узел недоступен', 'gte', '180'],
                      ['traffic_collector_lag_seconds', 'Остановлен сбор трафика', 'gt', '300'],
                      ['nodes_offline', 'Есть отключённые узлы', 'gte', '1'],
                    ]
                      .filter(([key]) => metrics.some((m) => m.id === key))
                      .map(([key, title, op, value]) => (
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          key={key}
                          onClick={() => {
                            handleMetricChange(key)
                            setName(title)
                            setOperator(op)
                            setThreshold(value)
                          }}
                        >
                          {title}
                        </Button>
                      ))}
                  </div>
                )}

                <FormField label="Название" htmlFor="alert-name">
                  <Input
                    id="alert-name"
                    className="h-10"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="Например: много клиентов OpenVPN"
                  />
                </FormField>

                <div
                  className={cn(
                    'grid gap-4',
                    selectedMetric?.requires_node ? 'md:grid-cols-2' : 'grid-cols-1',
                  )}
                >
                  <FormField label="Что отслеживать">
                    <Select value={metric} onValueChange={handleMetricChange}>
                      <SelectTrigger className="h-10" aria-label="Что отслеживать">
                        <SelectValue placeholder="Выберите метрику" />
                      </SelectTrigger>
                      <SelectContent>
                        {metrics.map((item) => (
                          <SelectItem key={item.id} value={item.id}>
                            {item.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </FormField>

                  {selectedMetric?.requires_node && (
                    <FormField label="Узел">
                      <Select value={nodeId || undefined} onValueChange={setNodeId}>
                        <SelectTrigger className="h-10" aria-label="Узел">
                          <SelectValue placeholder="Выберите узел" />
                        </SelectTrigger>
                        <SelectContent>
                          {nodes.map((node) => (
                            <SelectItem key={node.id} value={String(node.id)}>
                              {node.name}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </FormField>
                  )}
                </div>

                <FormField label="Условие срабатывания">
                  <div className="flex flex-wrap items-center gap-3 rounded-lg border bg-background/60 p-3">
                    <fieldset
                      className="m-0 flex min-w-0 flex-wrap gap-2 border-0 p-0"
                      aria-label="Оператор сравнения"
                    >
                      {OPERATORS.map((item) => (
                        <button
                          key={item.id}
                          type="button"
                          onClick={() => setOperator(item.id)}
                          className={controlBtnClass(operator === item.id)}
                          aria-pressed={operator === item.id}
                          aria-label={item.name}
                        >
                          {item.label}
                        </button>
                      ))}
                    </fieldset>
                    <div className="flex items-center gap-2 border-border sm:border-l sm:pl-3">
                      <Label htmlFor="alert-threshold" className="shrink-0 text-sm">
                        Порог
                      </Label>
                      <Input
                        id="alert-threshold"
                        type="number"
                        className="h-10 w-24"
                        value={threshold}
                        onChange={(e) => setThreshold(e.target.value)}
                      />
                    </div>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {metricLabel(metric)} {operatorLabel(operator)} {threshold}
                  </p>
                </FormField>

                <FormField label={LABEL_COOLDOWN_MIN} htmlFor="alert-cooldown">
                  <div className="flex flex-wrap items-center gap-2">
                    {COOLDOWN_PRESETS.map((value) => (
                      <button
                        key={value}
                        type="button"
                        onClick={() => setCooldownMinutes(value)}
                        className={controlBtnClass(cooldownMinutes === value)}
                        aria-pressed={cooldownMinutes === value}
                      >
                        {value} мин
                      </button>
                    ))}
                    <div className="flex h-10 items-center gap-2 rounded-lg border bg-background px-3">
                      <Input
                        id="alert-cooldown"
                        type="number"
                        min={1}
                        max={1440}
                        className="h-8 w-14 border-0 bg-transparent p-0 shadow-none focus-visible:ring-0"
                        value={cooldownMinutes}
                        onChange={(e) => setCooldownMinutes(Number(e.target.value))}
                      />
                      <span className="text-xs text-muted-foreground">мин</span>
                    </div>
                  </div>
                </FormField>

                <p className="text-sm text-muted-foreground" aria-live="polite">
                  {metricLabel(metric)} {operatorLabel(operator)} {threshold}
                  {nodeId ? ' · ' + nodeLabel(Number(nodeId)) : ''} · Повтор через {cooldownMinutes} мин
                </p>

                <div className="flex flex-wrap justify-end gap-2">
                  <Button type="button" variant="outline" onClick={() => startEdit(null)}>
                    Отмена
                  </Button>
                  <Button
                    type="submit"
                    disabled={saving || readonly || !selectedMetric || (!!editing && !changed)}
                    className="gap-1.5"
                  >
                    {editing ? <Pencil size={16} /> : <Plus size={16} />}
                    {saving ? 'Сохранение…' : editing ? 'Сохранить правило' : 'Добавить правило'}
                  </Button>
                </div>
              </form>
            </fieldset>
          </details>

          {rules.length === 0 ? (
            <PanelEmpty
              icon={BellOff}
              title="Пока нет своих правил"
              description="Работают только пороги CPU и RAM выше. Добавьте правило, если нужны оповещения по клиентам или доступности узлов."
            />
          ) : (
            <ul className="space-y-2">
              {rules.map((rule) => (
                <li key={rule.id}>
                  <ListRow
                    action={
                      <>
                        <div className="flex items-center gap-2 rounded-lg border bg-card/80 px-3 py-1.5">
                          <Switch
                            id={`rule-${rule.id}`}
                            disabled={readonly || saving}
                            checked={rule.enabled}
                            onCheckedChange={(checked) => void handleToggle(rule, checked)}
                          />
                          <Label htmlFor={`rule-${rule.id}`} className="cursor-pointer text-xs">
                            {rule.enabled ? 'Вкл.' : 'Выкл.'}
                          </Label>
                        </div>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={readonly || saving || !!editing || changed}
                          aria-label={'Изменить ' + rule.name}
                          onClick={() => startEdit(rule)}
                        >
                          <Pencil size={14} />
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          className="border-destructive/30 text-destructive hover:bg-destructive/10"
                          disabled={readonly || saving || editing?.id === rule.id}
                          aria-label="Удалить правило"
                          onClick={() => handleDelete(rule)}
                        >
                          <Trash2 size={14} />
                        </Button>
                      </>
                    }
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{rule.name}</span>
                      <Badge variant={rule.enabled ? 'default' : 'outline'} className="text-[10px]">
                        {rule.enabled ? 'Включено' : 'Пауза'}
                      </Badge>
                      {rule.enabled && rule.active_since && (
                        <Badge variant="destructive" className="text-[10px]">
                          Сработало, ещё не прошло
                        </Badge>
                      )}
                    </div>
                    <p className="mt-1 text-sm text-muted-foreground">
                      {metricLabel(rule.metric)} {operatorLabel(rule.operator)} {rule.threshold}
                      {rule.node_id ? ` · ${nodeLabel(rule.node_id)}` : ''}
                      {rule.cooldown_minutes ? ` · пауза ${rule.cooldown_minutes} мин` : ''}
                    </p>
                    {rule.last_triggered_at && (
                      <p className="mt-1 text-xs text-muted-foreground">
                        Последнее срабатывание: {formatDateTime(rule.last_triggered_at)}
                        {!rule.active_since &&
                          rule.resolved_at &&
                          ` · прошло ${formatDateTime(rule.resolved_at)}`}
                      </p>
                    )}
                  </ListRow>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
