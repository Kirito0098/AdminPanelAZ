import { FormEvent, useCallback, useEffect, useMemo, useState } from 'react'
import { BellRing, Pencil, Plus, Trash2 } from 'lucide-react'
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
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useNotifications } from '@/context/NotificationContext'
import { formatDateTime } from '@/lib/datetime'
import type { AlertMetricInfo, AlertRule, Node } from '@/types'

import { integerMetric, measuredMetric, metricMax, metricUnit } from './alertMetrics'

const OPERATORS = [
  { id: 'gt', label: '>', name: 'больше' },
  { id: 'gte', label: '≥', name: 'больше или равно' },
  { id: 'lt', label: '<', name: 'меньше' },
  { id: 'lte', label: '≤', name: 'меньше или равно' },
  { id: 'eq', label: '=', name: 'равно' },
] as const

const COOLDOWN_PRESETS = [15, 30, 60, 120] as const

const templates = [
  ['node_offline_seconds','Узел недоступен','gte','180'],
  ['cpu_sustained','Высокая нагрузка CPU за 5 минут','gt','90'],
  ['disk_free','Мало места на диске','lt','10'],
  ['ha_error','Ошибка синхронизации HA','gte','1'],
  ['cert_days','Истекает сертификат','lte','14'],
  ['proxy_offline','Прокси недоступен','gte','1'],
  ['connections_drop','Спад подключений за 5 минут','gt','50'],
  ['traffic_collector_lag_seconds','Остановлен сбор трафика','gt','300'],
  ['backup_age','Нет свежей резервной копии','gt','24'],
]

function reading(info: AlertMetricInfo | undefined, nodeId: string, explain = false) {
  if (!info || !measuredMetric(info.id) || (info.requires_node && !nodeId)) return ''
  const value = info.requires_node ? info.node_values?.[nodeId] : info.value
  if (value == null) return explain ? 'Нет замера. Правило не срабатывает и не закрывает тревогу.' : 'Нет замера'
  return `Замер: ${value.toLocaleString('ru-RU', { maximumFractionDigits: 2 })} ${info.unit ?? metricUnit(info.id)}`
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
  const [open, show] = useState(false)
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
    show(Boolean(rule))
  }
  function create(template?:string[]) {
    startEdit(null)
    if (template) {
      setMetric(template[0]); setName(template[1]); setOperator(template[2]); setThreshold(template[3])
    }
    show(true)
  }
  const selectedMetric = useMemo(() => metrics.find((item) => item.id === metric), [metrics, metric])
  const measurement = reading(selectedMetric, nodeId, true)
  const eligibleNodes = nodes.filter(n => n.id != null && (!selectedMetric?.vpn_only || n.node_kind === 'vpn'))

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
    } finally {
      setLoading(false)
    }
  }, [])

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
    setNodeId('')
  }

  const handleSave = async (e: FormEvent) => {
    e.preventDefault()
    if (readonly || saving) return
    if (!name.trim()) {
      notifyError('Укажите название правила')
      return
    }
    if (selectedMetric?.requires_node && !eligibleNodes.some(n => String(n.id) === nodeId)) {
      notifyError('Выберите узел для этой метрики')
      return
    }
    if (!Number.isInteger(cooldownMinutes) || cooldownMinutes < 1 || cooldownMinutes > 1440) {
      notifyError('Укажите паузу от 1 до 1440 минут')
      return
    }
    const thresholdValue = threshold.trim() === '' ? Number.NaN : Number(threshold)
    if (!(thresholdValue >= 0 && thresholdValue <= metricMax(metric)) || (integerMetric(metric) && !Number.isInteger(thresholdValue))) {
      notifyError(`Порог: ${integerMetric(metric) ? 'целое число' : 'число'} от 0 до ${metricMax(metric).toLocaleString('ru-RU')}`)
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

  if (loading) return <p role="status">Загрузка правил…</p>
  if (loadError) return <SettingsAlert variant="danger" title="Не удалось загрузить правила уведомлений">
    <p>{loadError}</p><Button variant="outline" onClick={() => void loadData()}>Повторить</Button>
  </SettingsAlert>
  return <div className="rnotify">
    <ConfirmDialogHost dialogProps={dialogProps}/>
    <section>
      <div className="ah-line"><h2><BellRing/>Дополнительные правила · {enabledCount} из {rules.length}</h2>
        <select aria-label="Шаблоны правил" className="ah-templates" disabled={readonly || saving} value=""
          onChange={e => create(templates[+e.target.value])}>
          <option value="" disabled>Из шаблона</option>
          {templates.map(([id,label,op,value],i) => {
            const info = metrics.find(m => m.id === id)
            const missing = !info ? 'Недоступно в API' : measuredMetric(id) && (info.requires_node
              ? !Object.keys(info.node_values ?? {}).length : info.value == null) ? 'Нет замера' : ''
            return <option key={id} value={i} disabled={!!missing}>
              {label} {operatorLabel(op)} {value} {metricUnit(id)}{missing && ` · ${missing}`}
            </option>
          })}
        </select>
        <Button disabled={readonly || saving || !metrics.length} onClick={() => create()}><Plus size={15}/>Новое правило</Button>
      </div>
      {!rules.length && <small>Пока нет своих правил</small>}
      {rules.map(rule => <div key={rule.id} className="rnotify-rule" data-enabled={rule.enabled}>
        <div><b>{rule.name}</b>
          <small>{nodeLabel(rule.node_id) || 'Панель и сеть'} · {metricLabel(rule.metric)} {operatorLabel(rule.operator)} {rule.threshold} {metricUnit(rule.metric)}</small>
          {measuredMetric(rule.metric) && <small>{reading(metrics.find(m => m.id === rule.metric), String(rule.node_id ?? ''))}</small>}
          {rule.last_triggered_at && <small>Сработало {formatDateTime(rule.last_triggered_at)}
            {rule.enabled && rule.active_since ? ' · Условие активно' : rule.resolved_at ? ' · Восстановлено '+formatDateTime(rule.resolved_at) : ''}</small>}
        </div>
        <small>Пауза {rule.cooldown_minutes} мин</small>
        <Switch aria-label={rule.name} checked={rule.enabled} disabled={readonly || saving} onCheckedChange={v => void handleToggle(rule,v)}/>
        <button aria-label={'Изменить · '+rule.name} disabled={readonly || saving} onClick={() => startEdit(rule)}><Pencil size={16}/></button>
        <button aria-label={'Удалить · '+rule.name} disabled={readonly || saving} onClick={() => handleDelete(rule)}><Trash2 size={16}/></button>
      </div>)}
    </section>
    <Dialog open={open} onOpenChange={v => !v && !saving && startEdit(null)}>
      <DialogContent className="rnotify-dialog" hideClose={saving}>
        <DialogHeader><DialogTitle>{editing ? 'Изменить правило' : 'Новое правило'}</DialogTitle>
          <DialogDescription>При выполнении условия панель проверит подписки и доступные каналы.</DialogDescription>
        </DialogHeader>
        <form className="grid gap-3" noValidate onSubmit={handleSave}>
          <label>Название<input value={name} onChange={e => setName(e.target.value)} maxLength={128}/></label>
          <label>Показатель<select value={metric} onChange={e => handleMetricChange(e.target.value)}>
            {metrics.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
          </select></label>
          {selectedMetric?.requires_node && <label>Узел<select value={nodeId} onChange={e => setNodeId(e.target.value)}>
            <option value="">Выберите узел</option>{eligibleNodes.map(n => <option key={n.id} value={n.id}>{n.name}{selectedMetric.vpn_only && selectedMetric.node_values?.[String(n.id)] == null && ' · Нет замера'}</option>)}
          </select></label>}
          {measurement && <small>{measurement}</small>}
          <div className="rnotify-options" role="group" aria-label="Условие">
            {OPERATORS.map(option => <button key={option.id} type="button" aria-label={option.name} aria-pressed={operator===option.id}
              onClick={() => setOperator(option.id)}>{option.label}</button>)}
          </div>
          <div className="rnotify-pair">
            <label>Порог{metricUnit(metric) && `, ${metricUnit(metric)}`}<input type="number" step={integerMetric(metric) ? 1 : 'any'} min={0} max={metricMax(metric)} value={threshold} onChange={e => setThreshold(e.target.value)}/></label>
            <label>Пауза повтора, мин<input type="number" min={1} max={1440} value={cooldownMinutes || ''} onChange={e => setCooldownMinutes(+e.target.value)}/></label>
          </div>
          <div className="rnotify-options" role="group" aria-label="Пауза между повторами">
            {COOLDOWN_PRESETS.map(n => <button key={n} type="button" aria-pressed={cooldownMinutes===n} onClick={() => setCooldownMinutes(n)}>{n} мин</button>)}
          </div>
          <small>{metricLabel(metric)} {operatorLabel(operator)} {threshold || '—'} {metricUnit(metric)} · повтор через {cooldownMinutes || '—'} мин</small>
          <DialogFooter>
            <Button type="button" variant="outline" disabled={saving} onClick={() => startEdit(null)}>Отменить</Button>
            <Button type="submit" disabled={readonly || saving || !selectedMetric || (!!editing && !changed)}>{editing?'Сохранить':'Добавить правило'}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  </div>
}
