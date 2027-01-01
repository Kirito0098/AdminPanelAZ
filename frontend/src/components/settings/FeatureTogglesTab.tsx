import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  ArrowRight,
  ChevronRight,
  RefreshCw,
  Search,
  Activity,
  Bookmark,
  Columns2,
  History,
  LockKeyhole,
  SlidersHorizontal,
  Undo2,
} from 'lucide-react'
import ModuleProfiles, { type ModuleEntry } from './ModuleProfiles'
import ModuleInsights from './ModuleInsights'
import { useAuth } from '@/context/AuthContext'
import type { PanelResourceHistoryPoint, PanelResourceCurrent } from '@/types'
import { summarizePanelResources } from '@/lib/panelResourceStats'
import {
  ApiError,
  applyScenarioPreset,
  clearScenarioLocks,
  getFeatureToggles,
  getLightHealth,
  getPanelResourceCurrent,
  getPanelResourceHistory,
  getScenarioPresets,
  previewScenarioPreset,
  updateFeatureToggles,
} from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import PanelRestartCard from '@/components/settings/PanelRestartCard'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import Spinner from '@/components/ui/Spinner'

import { Button } from '@/components/ui/button'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import './featureModules.css'
import { Switch } from '@/components/ui/switch'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { parseTimestamp } from '@/lib/datetime'

import type {
  FeatureToggleItem,
  ScenarioPresetImpact,
  ScenarioPresetItem,
  ScenarioPresetPreview,
  ScenarioResolved,
} from '@/types'

const RESTART_BANNER_KEY = 'featureTogglesPendingRestart'
const RESTART_BANNER_AT_KEY = 'featureTogglesPendingRestartAt'

/** «Клиенты» и «Пользователи (абоненты)» не выключаются одновременно. */
const CORE_UI_MODULES = ['clients_page', 'user_provisioning'] as const

function isLastEnabledCoreModule(key: string, draft: Record<string, boolean>): boolean {
  if (!CORE_UI_MODULES.includes(key as (typeof CORE_UI_MODULES)[number])) return false
  const other = key === 'clients_page' ? 'user_provisioning' : 'clients_page'
  return Boolean(draft[key]) && !(draft[other] ?? false)
}

function parseIsoMs(value: string | null | undefined): number | null {
  return parseTimestamp(value)?.getTime() ?? null
}

function workerLabel(key: string): string {
  const labels: Record<string, string> = {
    traffic_collector: 'Сбор трафика',
    node_health: 'Опрос узлов',
    resource_metrics: 'Метрики VPN-узлов',
    panel_resource_metrics: 'Метрики панели',
    cidr_scheduler: 'Планировщик CIDR',
    cert_sync: 'Синхронизация сертификатов',
    resource_monitor: 'Монитор CPU/RAM',
  }
  return labels[key] || key
}

function matchesQuery(item: FeatureToggleItem, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (!q) return true
  const haystack = [
    item.label,
    item.description,
    item.key,
    item.env_key,
    item.resource_impact_label,
    item.disable_hint,
    item.resource_savings,
    item.key === 'user_messaging' ? 'обращения сообщения' : '',
    item.key === 'openvpn' ? 'dns' : '',
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()
  return q.split(/\s+/).every((word) => haystack.includes(word))
}

type ScenarioFilter = 'all' | 'shared' | 'home' | 'commercial'

const SCENARIO_FILTERS: { value: ScenarioFilter; label: string }[] = [
  { value: 'all', label: 'Все' },
  { value: 'shared', label: 'Общее' },
  { value: 'home', label: 'Домашнее' },
  { value: 'commercial', label: 'Коммерческое' },
]

type Flags = Record<string, boolean>
const dependencies: Record<string, string[]> = {
  user_messaging: ['telegram', 'user_provisioning'],
  user_provisioning: ['user_management'],
}
const protocols = ['openvpn', 'wireguard', 'amneziawg', 'awg2']
const states = (items: FeatureToggleItem[]) => Object.fromEntries(items.map((i) => [i.key, i.enabled]))
const clean = (name: string) => name.replace(/^[^а-яёa-z0-9]+/i, '')
const mb = (n: number | null) => (n == null ? '—' : n + ' МБ')
const categories = [
  [
    'Протоколы и сеть',
    'openvpn wireguard amneziawg awg2 routing antizapret_config warper cidr_scheduler wg_policy_sync',
  ],
  [
    'Клиенты и абоненты',
    'clients_page user_provisioning user_messaging client_portal unlock_codes qr_downloads traffic_sync access_expiry user_reminders',
  ],
  ['Инфраструктура', 'nodes proxy_nodes node_ssh_transport node_health node_sync_reconcile cert_sync key_rotation'],
  ['Доступ и безопасность', 'security user_management vpn_network active_web_sessions action_logs'],
  [
    'Наблюдение',
    'logs_dashboard server_monitor resource_monitor resource_metrics panel_resource_metrics connection_history alert_rules noc_reports',
  ],
  ['Интеграции', 'telegram telegram_widgets cloudflare_ips_update'],
  [
    'Обслуживание',
    'edit_files backups maintenance diagnostics_tests system_updates panel_ops nightly_idle_restart runtime_backup_cleanup retention',
  ],
].map(([title, keys]) => ({ title, keys: keys.split(' ') }))

const risks = ['Абоненты и доступ', 'Работа панели', 'Интерфейс']
function risk(key: string) {
  if (
    [
      'user_provisioning',
      'user_messaging',
      'client_portal',
      'unlock_codes',
      'qr_downloads',
      'traffic_sync',
      'access_expiry',
      'wg_policy_sync',
      'security',
      'user_management',
      'vpn_network',
      'telegram',
      'user_reminders',
    ].includes(key)
  )
    return 0
  return ['clients_page', 'logs_dashboard', 'server_monitor', 'diagnostics_tests'].includes(key) ? 2 : 1
}
const optional: Record<string, string[]> = {
  telegram: ['telegram_widgets', 'alert_rules', 'user_reminders', 'noc_reports'],
  nodes: ['node_health', 'node_sync_reconcile', 'key_rotation', 'node_ssh_transport'],
  openvpn: ['cert_sync'],
  routing: ['cidr_scheduler'],
  vpn_network: ['cloudflare_ips_update'],
  logs_dashboard: ['resource_metrics', 'connection_history', 'traffic_sync'],
}
function Relations({
  item,
  values,
  jump,
  label,
  hint,
}: {
  item: FeatureToggleItem
  values: Flags
  jump: (k: string) => void
  label: (k: string) => string
  hint: string
}) {
  const k = item.key
  const children = Object.keys(dependencies).filter((id) => dependencies[id].includes(k))
  const groups: [string, string[]][] = [
    ['Нужны для работы', dependencies[k] || []],
    [
      'Зависят от функции',
      [
        ...children,
        ...Object.keys(dependencies).filter((id) => dependencies[id].some((dep) => children.includes(dep))),
      ],
    ],
    [
      'Связаны по назначению',
      Array.from(new Set([...(optional[k] || []), ...Object.keys(optional).filter((id) => optional[id].includes(k))])),
    ],
  ]
  return (
    <div className="fm-rel">
      <div className="fm-branch">
        <b>При отключении</b>
        <small>{hint}</small>
      </div>
      {groups.map(
        ([title, keys]) =>
          keys.length > 0 && (
            <div className="fm-branch" key={title}>
              <b>{title}</b>
              {keys
                .filter((id) => id in values)
                .map((id) => (
                  <button key={id} onClick={() => jump(id)}>
                    <i data-on={values[id]} />
                    {label(id)}
                    <ArrowRight size={13} />
                  </button>
                ))}
              {title === 'Зависят от функции' && <small>Отключатся вместе с этой функцией.</small>}
              {title === 'Связаны по назначению' && (
                <small>Останутся в текущем состоянии. Часть возможностей может стать недоступна.</small>
              )}
            </div>
          ),
      )}
      {item.resource_savings && <small>{item.resource_savings}</small>}
      <code>{item.env_key}</code>
    </div>
  )
}
function expandChanges(source: Flags, updates: Flags) {
  const next = { ...source, ...updates }
  function enable(k: string) {
    next[k] = true
    for (const dep of dependencies[k] || []) enable(dep)
  }
  for (const k of Object.keys(updates)) if (updates[k]) enable(k)
  if (!next.user_management) next.user_provisioning = false
  if (!next.telegram || !next.user_provisioning) next.user_messaging = false
  return next
}
function ModuleToggleRow({
  item,
  values,
  jump,
  label,
  open,
  inspect,
  enabled,
  onChange,
  disabledSwitch,
  blockHint,
}: {
  item: FeatureToggleItem
  values: Flags
  jump: (k: string) => void
  label: (k: string) => string
  open: boolean
  inspect: (k: string) => void
  enabled: boolean
  onChange: (enabled: boolean) => void
  disabledSwitch?: boolean
  blockHint?: string
}) {
  const switchId = `module-${item.key}`

  const scenario = SCENARIO_FILTERS.find((x) => x.value === (item.scenario ?? 'shared'))
  return (
    <div className="fm-row" data-key={item.key} data-edited={enabled !== item.enabled}>
      <div>
        <button
          type="button"
          className="fm-name"
          aria-expanded={open}
          aria-controls={open ? switchId + '-info' : undefined}
          onClick={(event) => {
            const row = event.currentTarget.closest('.fm-row')
            inspect(open ? '' : item.key)
            if (!open) requestAnimationFrame(() => row?.scrollIntoView({ block: 'nearest' }))
          }}
        >
          <ChevronRight size={14} />
          {item.label}
          {blockHint && <LockKeyhole size={13} aria-hidden="true" />}
        </button>
        <small>{blockHint || (!enabled && item.enabled && item.disable_hint) || item.description}</small>

        {item.key === 'proxy_nodes' && (
          <small>Требуется установленный proxy.sh. Панель не устанавливает и не запускает его.</small>
        )}
      </div>
      <span className="fm-load" data-level={item.resource_impact_level} title="Нагрузка">
        <i />
        {item.resource_impact_label.replace(/^./, (c) => c.toUpperCase())}
      </span>
      <Switch
        id={switchId}
        checked={enabled}
        onCheckedChange={onChange}
        disabled={disabledSwitch}
        aria-label={item.label}
      />
      {open && (
        <div className="fm-inline" id={switchId + '-info'}>
          <Relations
            item={item}
            values={values}
            jump={jump}
            label={label}
            hint={item.disable_hint || item.description}
          />
          <p>
            Сценарий · {scenario?.label} · По умолчанию {item.default ? 'включено' : 'выключено'}
          </p>
        </div>
      )}
    </div>
  )
}

/** Diff-подсказка перед применением сценария: точный список включаемых/выключаемых модулей. */
function PresetDiff({
  preview,
  items,
  unlock,
}: {
  preview: ScenarioPresetPreview
  items: FeatureToggleItem[]
  unlock: boolean
}) {
  const grace = preview.settings_changes?.inactive_user_grace_period_months
  const label = (key: string) => items.find((i) => i.key === key)?.label || key
  const changes = [
    ...preview.will_enable_keys.map((key, i) => ({ key, on: true, title: preview.will_enable[i] || label(key) })),
    ...preview.will_disable_keys.map((key, i) => ({ key, on: false, title: preview.will_disable[i] || label(key) })),
  ]
  const months = (n: number) => (n ? n + ' мес.' : 'выключено')
  return (
    <div className="fm-dialog fm-scroll">
      <ImpactSummary impact={preview.impact} workers={preview.workers_disabled ?? []} />
      {grace && (
        <p>
          Хранение конфигураций после истечения доступа · {months(grace.from)} → {months(grace.to)}
        </p>
      )}
      {unlock && <p className="fm-alert">Ограничения коммерческого сценария будут сняты.</p>}
      {!!preview.required_labels?.length && <p>Обязательные функции · {preview.required_labels.join(', ')}</p>}
      {preview.will_disable_keys.includes('traffic_sync') && (
        <p className="fm-alert">Остановится сбор статистики. Проверьте блокировки по лимитам трафика.</p>
      )}
      {preview.will_disable_keys.includes('telegram') && (
        <p className="fm-alert">Доставка уведомлений через Telegram остановится.</p>
      )}
      {preview.will_disable_keys.includes('user_messaging') && (
        <p className="fm-alert">«Обращения» будут отключены. Для них нужны Telegram и «Абоненты».</p>
      )}
      {!changes.length && <small>Состав функций совпадает.</small>}
      {risks.map((text, index) => {
        const list = changes.filter((i) => risk(i.key) === index)
        return (
          !!list.length && (
            <div className="fm-diff" data-risk={index} key={text}>
              <b>
                {text} · {list.length}
              </b>
              {list.map((i) => {
                const item = items.find((x) => x.key === i.key)
                return (
                  <div key={i.key}>
                    <span>
                      {i.on ? 'Включится' : 'Отключится'} · {item?.label || i.title}
                    </span>
                    {item && <small>{i.on ? item.description : item.disable_hint || item.description}</small>}
                  </div>
                )
              })}
            </div>
          )
        )
      })}
    </div>
  )
}

function ImpactSummary({ impact, workers }: { impact: ScenarioPresetImpact | null | undefined; workers: string[] }) {
  if (!impact && workers.length === 0) return null
  return (
    <div className="rounded-lg border border-border/70 bg-muted/15 p-4 text-sm">
      <p className="mb-2 font-medium">Нагрузка и фоновые задачи</p>
      <div className="space-y-1 text-muted-foreground">
        {impact?.ram && <p>RAM: {impact.ram}</p>}
        {impact?.cpu_disk && <p>CPU/диск: {impact.cpu_disk}</p>}
        {impact?.note && <p>{impact.note}</p>}
        {workers.length > 0 && <p>Отключённые задачи · {workers.map(workerLabel).join(', ')}</p>}
      </div>
    </div>
  )
}

export default function FeatureTogglesTab() {
  const { refresh: refreshModules } = useFeatureModules()
  const { success, error: notifyError } = useNotifications()
  const { confirm, close, dialogProps } = useConfirmDialog()
  const [items, setItems] = useState<FeatureToggleItem[]>([])
  const [presets, setPresets] = useState<ScenarioPresetItem[]>([])
  const [resolved, setResolved] = useState<ScenarioResolved | null>(null)
  const [draft, setDraft] = useState<Record<string, boolean>>({})
  const [previewing, setPreviewing] = useState(false)
  const [groupFilter, setGroupFilter] = useState('all')
  const [stateFilter, setStateFilter] = useState('all')
  const [query, setQuery] = useState('')
  const [scenarioFilter, setScenarioFilter] = useState<ScenarioFilter>('all')
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [saving, setSaving] = useState(false)
  const [applyingPreset, setApplyingPreset] = useState<string | null>(null)
  const [unlinking, setUnlinking] = useState(false)
  const [pendingRestart, setPendingRestart] = useState(() => sessionStorage.getItem(RESTART_BANNER_KEY) === '1')
  const [lastImpact, setLastImpact] = useState<ScenarioPresetImpact | null>(null)
  const [lastWorkersDisabled, setLastWorkersDisabled] = useState<string[]>([])

  const [points, setPoints] = useState<PanelResourceHistoryPoint[]>([])
  const [live, setLive] = useState<PanelResourceCurrent | null>(null)
  const ramSummary = useMemo(() => summarizePanelResources(points, live), [points, live])
  const [fold, collapse] = useState<string[]>([])
  const [focus, inspect] = useState('')
  const [view, open] = useState<'profiles' | 'compare' | 'saveSet' | 'history' | null>(null)
  const { user } = useAuth()
  const historyKey = 'relay.modules.history.' + location.pathname + '.' + user?.id
  const [history, setHistory] = useState<ModuleEntry[]>(() => {
    try {
      const h = JSON.parse(sessionStorage.getItem(historyKey) || '[]')
      return Array.isArray(h)
        ? h.filter(
            (x) =>
              x && typeof x.title === 'string' && typeof x.at === 'string' && x.values && typeof x.values === 'object',
          )
        : []
    } catch {
      return []
    }
  })
  function log(title: string, after?: Flags) {
    const next = [{ title, at: new Date().toISOString(), values: states(items), after }, ...history].slice(0, 30)
    setHistory(next)
    try {
      sessionStorage.setItem(historyKey, JSON.stringify(next))
    } catch {
      /* В приватном режиме история доступна до ухода со страницы. */
    }
  }
  useEffect(() => collapse([]), [query, groupFilter, stateFilter, scenarioFilter])
  const busy = saving || applyingPreset !== null || unlinking || previewing
  const dirtyCount = items.filter((item) => draft[item.key] !== item.enabled).length
  const dirty = dirtyCount > 0
  useUnsavedGuard(dirty)

  const markRestartPending = () => {
    sessionStorage.setItem(RESTART_BANNER_KEY, '1')
    sessionStorage.setItem(RESTART_BANNER_AT_KEY, new Date().toISOString())
    setPendingRestart(true)
  }

  const clearRestartPending = useCallback(() => {
    sessionStorage.removeItem(RESTART_BANNER_KEY)
    sessionStorage.removeItem(RESTART_BANNER_AT_KEY)
    setPendingRestart(false)
  }, [])

  const load = useCallback(async () => {
    const syncRestartBanner = async () => {
      if (sessionStorage.getItem(RESTART_BANNER_KEY) !== '1') return
      const pendingAtMs = parseIsoMs(sessionStorage.getItem(RESTART_BANNER_AT_KEY))
      if (pendingAtMs == null) return
      try {
        const health = await getLightHealth()
        const startedAtMs = parseIsoMs(health.started_at)
        if (startedAtMs != null && startedAtMs >= pendingAtMs) {
          clearRestartPending()
        }
      } catch {
        // health check is best-effort
      }
    }

    const loadPanelRam = async () => {
      const [data, current] = await Promise.all([
        getPanelResourceHistory('7d').catch(() => null),
        getPanelResourceCurrent().catch(() => null),
      ])
      setPoints(data?.points ?? [])
      setLive(current)
    }

    setLoading(true)
    setLoadError('')
    try {
      const [data, presetData] = await Promise.all([getFeatureToggles(), getScenarioPresets()])
      setItems(data.items)
      setDraft(Object.fromEntries(data.items.map((item) => [item.key, item.enabled])))
      setPresets(presetData.items)
      setResolved(presetData.resolved)
      setStateFilter((current) => (current === 'edited' ? 'all' : current))
      await syncRestartBanner()
      void loadPanelRam()
    } catch (err) {
      setLoadError(err instanceof ApiError ? err.message : 'Не удалось загрузить модули')
    } finally {
      setLoading(false)
    }
  }, [clearRestartPending])

  /** Пересчитывает вычисленный сценарий («Кастомный» / активный пресет) по текущим модулям. */
  const refreshPresetState = async () => {
    try {
      const presetData = await getScenarioPresets()
      setPresets(presetData.items)
      setResolved(presetData.resolved)
    } catch {
      // бейдж сценария не критичен — молча оставляем предыдущее значение
    }
  }

  /** Сценарий никогда не применяется сразу: сначала показываем diff и ждём подтверждения. */
  const requestApply = async (preset: string) => {
    if (busy) return
    setPreviewing(true)
    try {
      const preview = await previewScenarioPreset(preset)
      confirm({
        title: `Применить сценарий «${clean(preview.label)}»?`,
        description: 'Проверьте изменения функций и параметров перед применением.',
        confirmLabel: 'Применить сценарий',
        alert:
          dirtyCount > 0
            ? {
                variant: 'warning',
                title: 'Есть несохранённые изменения',
                children: `Изменения модулей (${dirtyCount}), которые вы не сохранили, будут сброшены.`,
              }
            : undefined,
        children: (
          <>
            <button
              type="button"
              className="text-sm text-primary hover:underline"
              onClick={() => {
                close()
                open('profiles')
              }}
            >
              ← К сценариям
            </button>
            <PresetDiff
              preview={preview}
              items={items}
              unlock={!!resolved?.locks_active && preview.preset !== 'commercial'}
            />
          </>
        ),
        onConfirm: async () => {
          setApplyingPreset(preview.preset)
          try {
            const result = await applyScenarioPreset(preview.preset)

            setPresets(result.presets.items)
            setResolved(result.presets.resolved)
            setLastImpact(result.impact ?? null)
            setLastWorkersDisabled(result.workers_disabled ?? [])
            const data = result.toggles ?? (await getFeatureToggles())
            log('До применения · ' + clean(preview.label), states(data.items))
            setItems(data.items)
            setDraft(states(data.items))
            resetFilters()
            await refreshModules()
            markRestartPending()
            success(`Сценарий «${preview.label}» применён. Перезапустите панель для фоновых задач.`)
          } catch (err) {
            notifyError(err instanceof ApiError ? err.message : 'Не удалось применить сценарий')
          } finally {
            setApplyingPreset(null)
          }
        },
      })
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось получить предпросмотр сценария')
    } finally {
      setPreviewing(false)
    }
  }

  useEffect(() => {
    void load()
  }, [load])

  /** Снимает обязательные ограничения сценария, не меняя ни один модуль. */
  const unlinkScenario = async () => {
    setUnlinking(true)
    try {
      const presetData = await clearScenarioLocks()
      log('Сняты ограничения')
      setPresets(presetData.items)
      setResolved(presetData.resolved)
      const data = await getFeatureToggles()
      setItems(data.items)
      // Модули не менялись, поэтому несохранённый выбор остаётся в форме.
      setDraft((prev) => Object.fromEntries(data.items.map((item) => [item.key, prev[item.key] ?? item.enabled])))
      await refreshModules()
      success('Ограничения сняты: обязательные модули больше не заблокированы.')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось снять ограничения')
    } finally {
      setUnlinking(false)
    }
  }

  function blockReason(item: FeatureToggleItem, values: Flags) {
    if (!values[item.key]) return
    if (isLastEnabledCoreModule(item.key, values)) return 'Оставьте включёнными «Клиенты» или «Абоненты».'
    if (item.key === 'user_management' && !values.clients_page)
      return 'Сначала включите «Клиенты». Отключение управления пользователями также отключит «Абоненты».'
    if (protocols.includes(item.key)) {
      if (!protocols.some((k) => k !== item.key && values[k])) return 'Оставьте хотя бы один VPN-протокол.'
      return
    }
    if (item.locked) return item.lock_reason || 'Обязательная функция сценария'
  }
  const filteredItems = useMemo(
    () =>
      items.filter((item) => {
        if (!matchesQuery(item, query)) return false
        if (groupFilter !== 'all' && (item.group === 'background') !== (groupFilter === 'background')) return false
        if (stateFilter === 'edited' && item.enabled === draft[item.key]) return false
        if (stateFilter === 'on' && !draft[item.key]) return false
        if (stateFilter === 'off' && draft[item.key]) return false
        if (stateFilter === 'locked' && !blockReason(item, draft)) return false
        if (['high', 'medium', 'low', 'minimal'].includes(stateFilter) && item.resource_impact_level !== stateFilter)
          return false
        if (scenarioFilter === 'all') return true
        return (item.scenario ?? 'shared') === scenarioFilter
      }),
    [items, query, scenarioFilter, groupFilter, stateFilter, draft],
  )

  const remaining = new Map(filteredItems.map((i) => [i.key, i]))
  const grouped: [string, FeatureToggleItem[]][] = []
  for (const { title, keys } of categories) {
    const list = keys.flatMap((k) => remaining.get(k) ?? [])
    keys.forEach((k) => remaining.delete(k))
    if (list.length) grouped.push([title, list])
  }
  if (remaining.size) grouped.push(['Другие функции', [...remaining.values()]])
  function resetFilters(level = 'all') {
    setQuery('')
    setStateFilter(level)
    setScenarioFilter('all')
    setGroupFilter('all')
    collapse([])
    inspect('')
  }
  function filter(level: string) {
    resetFilters(level)
    requestAnimationFrame(() => document.querySelector('.fm-tools')?.scrollIntoView({ block: 'start' }))
  }
  function jump(key: string) {
    filter('all')
    inspect(key)
    requestAnimationFrame(() => {
      const btn = document
        .getElementById('module-' + key)
        ?.closest('.fm-row')
        ?.querySelector<HTMLButtonElement>('.fm-name')
      btn?.focus({ preventScroll: true })
      btn?.scrollIntoView({ block: 'center' })
    })
  }
  const label = (key: string) => items.find((i) => i.key === key)?.label ?? key
  function stage(next: Flags) {
    const blocked = items.find((i) => i.locked && i.enabled && !next[i.key] && !protocols.includes(i.key))
    if (blocked) return notifyError(blocked.lock_reason || 'Защищена функция «' + blocked.label + '»')
    if (!CORE_UI_MODULES.some((k) => next[k])) return notifyError('Оставьте включёнными «Клиенты» или «Абоненты».')
    if (!protocols.some((k) => next[k])) return notifyError('Оставьте хотя бы один VPN-протокол.')
    inspect('')
    setDraft(next)
  }
  function toggle(key: string, value: boolean) {
    if (busy) return
    const next = expandChanges(draft, { [key]: value })
    const linked = items.filter((i) => i.key !== key && next[i.key] !== draft[i.key])
    if (!linked.length) return stage(next)
    confirm({
      title: 'Изменить связанные функции?',
      description:
        (value ? 'Включатся' : 'Отключатся') +
        ' вместе с «' +
        label(key) +
        '» · ' +
        linked.map((i) => i.label).join(', '),
      confirmLabel: 'В черновик',
      onConfirm: () => {
        stage(next)
      },
    })
  }
  function restore(values: Flags) {
    const next = expandChanges(
      states(items),
      Object.fromEntries(items.filter((i) => typeof values[i.key] === 'boolean').map((i) => [i.key, values[i.key]])),
    )
    stage(next)
    filter('all')
  }
  const currentPresetKey = resolved && !resolved.is_custom ? resolved.key : ''
  const activePresetMeta = presets.find((p) => p.key === currentPresetKey)
  const resetTarget = resolved?.last_applied || resolved?.based_on || ''

  const enabledCount = items.filter((i) => draft[i.key]).length

  const requestSave = () => {
    if (!dirty || busy) return
    const changes = items.filter((i) => draft[i.key] !== i.enabled)
    const off = changes.filter((i) => !draft[i.key])
    const affected = off.filter((i) => i.group !== 'background')
    confirm({
      title: 'Проверка изменений',
      description: 'После сохранения меню обновится. Для фоновых задач потребуется перезапуск панели.',
      destructive: off.length > 0,
      confirmLabel: 'Сохранить изменения',
      onConfirm: save,
      children: (
        <div className="fm-dialog fm-scroll">
          {off.some((i) => i.key === 'traffic_sync') && (
            <p className="fm-alert">
              Проверьте лимиты трафика. Возврат настроек не восстановит автоматически уже снятые блокировки.
            </p>
          )}
          {affected.length > 0 && (
            <div className="fm-alert">
              Затронутые разделы · {affected.map((i) => i.label).join(', ')}
              {off.some((i) => i.key === 'openvpn') ? ', DNS' : ''}
            </div>
          )}
          {risks.map((text, index) => {
            const list = changes.filter((i) => risk(i.key) === index)
            return (
              list.length > 0 && (
                <div className="fm-diff" data-risk={index} key={text}>
                  <b>
                    {text} · {list.length}
                  </b>
                  {list.map((i) => (
                    <div key={i.key}>
                      <span>
                        {draft[i.key] ? 'Включится' : 'Отключится'} · {i.label}
                      </span>
                      <small>{draft[i.key] ? i.description : i.disable_hint || i.description}</small>
                    </div>
                  ))}
                </div>
              )
            )
          })}
        </div>
      ),
    })
  }
  const save = async () => {
    setSaving(true)
    try {
      const coreOff = CORE_UI_MODULES.every((key) => !(draft[key] ?? false))
      if (coreOff) {
        notifyError(
          'Нельзя отключить «Клиенты» и «Пользователи (абоненты)» одновременно. ' +
            'Оставьте хотя бы один из этих разделов включённым.',
        )
        return
      }
      const updates = Object.fromEntries(
        items.filter((item) => draft[item.key] !== item.enabled).map((item) => [item.key, draft[item.key]]),
      )
      const data = await updateFeatureToggles(updates)
      log('До сохранения · ' + dirtyCount + ' изм.', states(data.items))
      setItems(data.items)
      setDraft(states(data.items))
      resetFilters()
      await refreshPresetState()
      await refreshModules()
      markRestartPending()
      success('Модули сохранены. Перезапустите панель для применения фоновых задач.')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения модулей')
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return <Spinner label="Загрузка модулей..." className="py-12" />
  }

  const loadWarning = loadError && (
    <SettingsAlert variant="danger" title="Не удалось обновить функции панели">
      <p>{loadError}</p>
      {!!items.length && <p>Показаны данные предыдущей загрузки. Черновик сохранён на странице.</p>}
      {!items.length && (
        <Button type="button" className="mt-3" variant="outline" onClick={() => void load()}>
          Повторить загрузку
        </Button>
      )}
    </SettingsAlert>
  )
  if (loadWarning && !items.length) return loadWarning

  return (
    <div className="fm">
      {loadWarning}
      <InlineProgressBar active={saving || applyingPreset !== null || previewing} label={previewing ? 'Проверка сценария…' : 'Сохранение…'} />

      <section className="fm-head">
        <div className="fm-title">
          <SlidersHorizontal />
          <div>
            <small>Сценарий нагрузки</small>
            <h2>
              {resolved?.is_custom ? 'Свой набор' : clean(resolved?.label || '') || '—'}
              {resolved?.locks_active && <LockKeyhole size={15} />}
            </h2>
            {resolved?.locks_active && (
              <button
                className="fm-link"
                disabled={busy}
                onClick={() =>
                  confirm({
                    title: 'Снять ограничения?',
                    description: 'Обязательные функции можно будет отключить. Текущий набор останется без изменений.',
                    confirmLabel: 'Снять ограничения',
                    onConfirm: unlinkScenario,
                  })
                }
              >
                Снять ограничения
              </button>
            )}
          </div>
        </div>
        <div>
          <small>Включено {dirty ? 'в черновике' : ''}</small>
          <b>
            {enabledCount} из {items.length}
          </b>
          <progress value={enabledCount} max={items.length || 1} />
        </div>
        <div>
          <small>Память</small>
          <b>
            Панель {mb(ramSummary.panelMbNow || null)} · VPN {mb(ramSummary.managedVpnMbNow)}
          </b>
        </div>
        <Button variant="outline" disabled={busy} onClick={() => open('profiles')}>
          Выбрать сценарий <ChevronRight size={15} />
        </Button>
      </section>
      {pendingRestart && (
        <div className="space-y-3">
          <SettingsAlert variant="warning" title="Перезапустите панель">
            Изменения записаны в <code className="text-xs">backend/.env</code>. Фоновые задачи (трафик, CIDR, метрики)
            подхватятся только после перезапуска сервиса панели.
          </SettingsAlert>
          <div className="flex flex-wrap justify-end gap-2">
            <PanelRestartCard compact onRestartScheduled={clearRestartPending} />
            <Button
              type="button"
              size="sm"
              variant="secondary"
              disabled={busy}
              onClick={() =>
                confirm({
                  title: 'Панель уже перезапущена?',
                  description:
                    'Подтвердите, если перезапустили панель другим способом. Напоминание исчезнет, повторного перезапуска не будет.',
                  confirmLabel: 'Подтвердить',
                  onConfirm: clearRestartPending,
                })
              }
            >
              Перезапуск выполнен
            </Button>
          </div>
        </div>
      )}

      {pendingRestart && (
        <ImpactSummary impact={lastImpact ?? activePresetMeta?.impact} workers={lastWorkersDisabled} />
      )}
      <div className="fm-actions">
        <button
          className="fm-refresh"
          onClick={() => {
            const reload = () => load()
            if (!dirty) {
              reload()
              return
            }
            confirm({
              title: 'Загрузить сохранённые настройки?',
              description: `Несохранённые изменения (${dirtyCount}) будут сброшены только после успешной загрузки.`,
              confirmLabel: 'Сбросить и обновить',
              destructive: true,
              onConfirm: reload,
            })
          }}
          disabled={busy}
        >
          <RefreshCw size={14} />
          Обновить
        </button>
        {resolved?.is_custom && resetTarget && (
          <button disabled={busy} onClick={() => void requestApply(resetTarget)}>
            <Undo2 />
            Вернуть сценарий «{clean(presets.find((p) => p.key === resetTarget)?.label || resetTarget)}»
          </button>
        )}
        <button disabled={busy} onClick={() => open('compare')}>
          <Columns2 />
          Сравнить сценарии
        </button>
        <button disabled={busy} onClick={() => open('saveSet')}>
          <Bookmark />
          Сохранить свой
        </button>
        <button disabled={busy} onClick={() => open('history')}>
          <History />
          История · {history.length}
        </button>
        <button
          className="fm-mobile"
          onClick={() => {
            inspect('')
            requestAnimationFrame(() => document.querySelector('.fm-body aside')?.scrollIntoView())
          }}
        >
          <Activity />
          {dirty ? 'Изменения' : 'Ресурсы'} и советы
        </button>
      </div>
      <div className="fm-body">
        <section className="fm-list">
          <div className="fm-tools">
            <div className="fm-tabs">
              {[
                ['all', 'Все'],
                ['app', 'Разделы'],
                ['background', 'Фоновые задачи'],
              ].map(([key, title]) => (
                <button type="button" key={key} aria-pressed={groupFilter === key} onClick={() => setGroupFilter(key)}>
                  {title}{' '}
                  <span>
                    {items.filter((i) => key === 'all' || (i.group === 'background') === (key === 'background')).length}
                  </span>
                </button>
              ))}
            </div>
            <div className="fm-search">
              <label>
                <Search size={16} />
                <input
                  type="search"
                  aria-label="Поиск модулей"
                  placeholder="Название, действие или ключ"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </label>
              <select
                aria-label="Состояние модулей"
                value={stateFilter}
                onChange={(e) => setStateFilter(e.target.value)}
              >
                {[
                  ['all', 'Все состояния'],
                  ['on', 'Включены'],
                  ['off', 'Выключены'],
                  ['edited', 'Изменены · ' + dirtyCount],
                  ['locked', 'Заблокированы'],
                  ['high', 'Высокая нагрузка'],
                  ['medium', 'Средняя нагрузка'],
                  ['low', 'Низкая нагрузка'],
                  ['minimal', 'Минимальная нагрузка'],
                ].map(([k, t]) => (
                  <option key={k} value={k}>
                    {t}
                  </option>
                ))}
              </select>
              <select
                aria-label="Сценарий модулей"
                value={scenarioFilter}
                onChange={(e) => setScenarioFilter(e.target.value as ScenarioFilter)}
              >
                {SCENARIO_FILTERS.map((x) => (
                  <option key={x.value} value={x.value}>
                    {x.value === 'all' ? 'Все сценарии' : x.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {!grouped.length ? (
            <div className="fm-empty">
              Нет подходящих функций{' '}
              <Button variant="outline" onClick={() => filter('all')}>
                Сбросить фильтры
              </Button>
            </div>
          ) : (
            <div className="fm-fold">
              <small>Найдено · {filteredItems.length}</small>
              <button onClick={() => collapse([])}>Развернуть всё</button>
              <button onClick={() => collapse(grouped.map(([title]) => title))}>Свернуть всё</button>
            </div>
          )}
          {grouped.map(([title, list]) => {
            const closed = fold.includes(title)
            return (
              <div key={title}>
                <h3>
                  <button
                    aria-expanded={!closed}
                    onClick={() => collapse(closed ? fold.filter((t) => t !== title) : [...fold, title])}
                  >
                    <ChevronRight size={15} />
                    {title}
                    <span>
                      {list.filter((i) => draft[i.key]).length} из {list.length}
                    </span>
                  </button>
                </h3>
                {!closed &&
                  list.map((item) => {
                    const hint = blockReason(item, draft)
                    return (
                      <ModuleToggleRow
                        key={item.key}
                        item={item}
                        values={draft}
                        jump={jump}
                        label={label}
                        open={focus === item.key}
                        inspect={inspect}
                        enabled={draft[item.key]}
                        onChange={(v) => toggle(item.key, v)}
                        disabledSwitch={busy || !!hint}
                        blockHint={hint}
                      />
                    )
                  })}
              </div>
            )
          })}
        </section>
        <ModuleInsights
          items={items}
          draft={draft}
          points={points}
          live={live}
          jump={jump}
          filter={filter}
          undo={(item) => toggle(item.key, item.enabled)}
          undoDisabled={(item) => busy || !!blockReason(item, draft)}
        />
      </div>
      {dirty && (
        <footer data-pending="true">
          <div aria-live="polite">Изменено функций · {dirtyCount}</div>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => {
              setDraft(states(items))
              filter('all')
            }}
          >
            Отменить
          </Button>
          <Button onClick={requestSave} disabled={busy}>
            Проверить изменения
          </Button>
        </footer>
      )}
      <ModuleProfiles
        view={view}
        close={() => open(null)}
        presets={presets}
        items={items}
        draft={draft}
        apply={(key) => void requestApply(key)}
        restore={restore}
        history={history}
      />
      <ConfirmDialogHost
        dialogProps={
          dialogProps?.children
            ? {
                ...dialogProps,
                children: <fieldset className="min-w-0 space-y-3" disabled={dialogProps.loading}>{dialogProps.children}</fieldset>,
              }
            : dialogProps
        }
      />
    </div>
  )
}
