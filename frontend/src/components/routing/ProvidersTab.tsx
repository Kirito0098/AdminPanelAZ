import { useState } from 'react'
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronDown,
  Cloud,
  Globe2,
  Layers,
  LayoutGrid,
  List,
  Network,
  Pencil,
  Search,
  Server,
  X,
} from 'lucide-react'
import { Switch } from '@/components/ui/switch'
import { Button } from '@/components/ui/button'
import ProviderEditorDialog from '@/components/routing/ProviderEditorDialog'
import ProviderGeoSource from '@/components/routing/ProviderGeoSource'
import DbipAttribution from '@/components/routing/DbipAttribution'
import { filterProviders } from '@/components/routing/providerFilters'
import { formatDt, providerCategoryLabel, parseProviderGeoSource } from '@/components/routing/utils'

import type { CidrDbStatus, CidrProviderInfo, Node } from '@/types'
import type { RoutingTab } from './routingWorkflow'
import { previewCidrDeploy, ApiError } from '@/api/client'
interface ProvidersTabProps {
  onSaved?: () => void
  providers: CidrProviderInfo[]
  cidrDb: CidrDbStatus | null
  activeNode: Node | null
  /** HA replica: маршрутизация только для чтения, действия недоступны. */
  readonly?: boolean
  actionLoading: boolean
  onToggle: (filename: string, enabled: boolean, name: string) => void
  pipelineBusy?: boolean
  onNavigateTab?: (tab: RoutingTab, anchor?: string) => void
}

const icons: Record<string, typeof Globe2> = { cdn: Globe2, hosting: Server, cloud: Cloud, custom: Network }
const labels = ['В базе', 'Собрано', 'На узле']
const states: Record<string, string> = {
  all: 'Все статусы',
  ok: 'Успешно',
  partial: 'Частично',
  error: 'Ошибка',
  never: 'Нет данных',
}
const groups = { all: 'Все', enabled: 'Включены', disabled: 'Выключены', issue: 'Требуют внимания' }
const steps = ['Обновить базу', 'Подготовить файлы', 'Сравнить файлы']
const choices = { all: 'Все этапы', 1: 'Нужна загрузка', 2: 'Нужна сборка', 3: 'Есть отличия' }

function describe(p: CidrProviderInfo, db: CidrDbStatus | null, changed?: boolean) {
  const meta = db?.providers?.[p.filename],
    built = db?.compile_artifacts?.[p.filename]
  const counts = [
    meta?.cidr_count,
    built?.exists ? built.cidr_count : null,
    p.has_source ? p.cidr_count : null,
  ]
  const status = meta?.refresh_status || 'never'
  const phase = !db
    ? 0
    : !meta || ['never', 'error', 'partial'].includes(status)
      ? 1
      : !built?.exists
        ? 2
        : !p.has_source || changed || counts[1] !== counts[2]
          ? 3
          : 0
  const message = !db
    ? 'Нет данных'
    : phase === 1
      ? states[status] || 'Нет данных'
      : phase === 2
        ? 'Нужна сборка'
        : phase === 3
          ? p.has_source
            ? 'Есть отличия'
            : 'Нет на узле'
          : changed === false
            ? 'Совпадают'
            : 'Сверить состав'
  return { p, meta, counts, status, phase, message }
}

export default function ProvidersTab({
  providers,
  cidrDb,
  activeNode,
  readonly = false,
  actionLoading,
  pipelineBusy = false,
  onToggle,
  onNavigateTab,
  onSaved,
}: ProvidersTabProps) {
  const [checking, setChecking] = useState(false)
  const [error, setError] = useState('')
  const [comparison, setComparison] = useState<{ scope: string; changes: Map<string, boolean> }>()
  const scope = JSON.stringify([
    activeNode?.id,
    providers,
    cidrDb?.last_compile_at,
    cidrDb?.last_deploy,
    cidrDb?.last_refresh_finished,
  ])
  const changes = comparison?.scope === scope ? comparison.changes : undefined
  async function compare() {
    if (!activeNode || locked) return
    setChecking(true)
    setError('')
    try {
      const result = await previewCidrDeploy({ target_node_ids: [activeNode.id] })
      const node = result.per_node?.find((item) => item.node_id === activeNode.id)
      if (!result.success || !node?.files?.length || node.error) {
        setError(node?.error || result.message || 'Нет файлов для сравнения')
        return
      }
      const next = new Map<string, boolean>()
      for (const file of node.files) if (file.diff && !file.error) next.set(file.file, file.diff.changed)
      if (!next.size) setError('Нет данных для сравнения файлов')
      setComparison({ scope, changes: next })
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Не удалось сравнить файлы')
    } finally {
      setChecking(false)
    }
  }
  const [query, search] = useState(''),
    [category, choose] = useState('all'),
    [status, setStatus] = useState('all')
  const [group, select] = useState('all'),
    [stage, setStage] = useState('all'),
    [opened, expand] = useState(''),
    [editor, edit] = useState<CidrProviderInfo | null>(null)
  const [cards, view] = useState(false),
    [sort, order] = useState<{ key: number | string; dir: number }>({ key: '', dir: 1 })
  const locked = readonly || actionLoading || pipelineBusy || checking
  const reset = () => {
    search('')
    choose('all')
    setStatus('all')
    select('all')
    setStage('all')
  }
  const dirty = !!query || [category, status, group, stage].some((k) => k !== 'all')
  const categories = Array.from(new Set(providers.map((p) => p.category)))
  const meta = (p: CidrProviderInfo) => cidrDb?.providers?.[p.filename]
  const base = filterProviders(providers, {
    query,
    category,
    status,
    statusOf: (p) => meta(p)?.refresh_status,
    tagsOf: (p) => meta(p)?.tags,
  })
    .map((p) => describe(p, cidrDb, changes?.get(p.filename)))
    .filter((r) => stage === 'all' || String(r.phase) === stage)
  const match = (r: ReturnType<typeof describe>, k: string) =>
    k === 'all' || (k === 'issue' ? r.phase > 0 : k === 'enabled' ? r.p.enabled : !r.p.enabled)
  const rows = base.filter((r) => match(r, group))
  const value = (r: ReturnType<typeof describe>) =>
    sort.key === 'name'
      ? r.p.name
      : sort.key === 'date'
        ? r.meta?.last_refreshed_at || ''
        : (r.counts[Number(sort.key)] ?? -1)
  if (sort.key !== '')
    rows.sort((a, b) => sort.dir * String(value(a)).localeCompare(String(value(b)), 'ru', { numeric: true }))
  function sortButton(key: string | number, label: string) {
    const Arrow = key !== sort.key ? ArrowUpDown : sort.dir === 1 ? ArrowUp : ArrowDown
    return (
      <button type="button" onClick={() => order({ key, dir: sort.key === key ? -sort.dir : 1 })}>
        {label}
        <Arrow size={13} />
      </button>
    )
  }
  return (
    <div className="pc">
      <div className="pc-bar">
        <div className="pc-tabs">
          {Object.entries(groups).map(([id, title]) => (
            <button type="button" key={id} aria-pressed={group === id} onClick={() => select(id)}>
              {title}
              <b>{base.filter((r) => match(r, id)).length}</b>
            </button>
          ))}
        </div>
        <div className="pc-view">
          {[List, LayoutGrid].map((Icon, i) => (
            <button
              type="button"
              key={i}
              aria-label={i ? 'Карточки' : 'Список'}
              aria-pressed={cards === !!i}
              onClick={() => view(!!i)}
            >
              <Icon size={16} />
            </button>
          ))}
        </div>
      </div>
      <div className="pc-filters">
        <label>
          <Search size={16} />
          <input
            aria-label="Поиск провайдера"
            placeholder="Название, файл или тег"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
          {query && (
            <button type="button" aria-label="Очистить поиск" onClick={() => search('')}>
              <X size={15} />
            </button>
          )}
        </label>
        <select aria-label="Категория" value={category} onChange={(e) => choose(e.target.value)}>
          <option value="all">Все категории</option>
          {categories.map((k) => (
            <option key={k} value={k}>
              {providerCategoryLabel(k)} · {providers.filter((p) => p.category === k).length}
            </option>
          ))}
        </select>
        <select aria-label="Статус загрузки" value={status} onChange={(e) => setStatus(e.target.value)}>
          {Object.entries(states).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <select aria-label="Этап" value={stage} onChange={(e) => setStage(e.target.value)}>
          {Object.entries(choices).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
      </div>
      <div className={cards ? 'pc-sort pc-always' : 'pc-sort'}>
        <select
          aria-label="Сортировка"
          value={sort.key}
          onChange={(e) => {
            const key = e.target.value
            order({ key: /^[0-2]$/.test(key) ? Number(key) : key, dir: 1 })
          }}
        >
          <option value="">По умолчанию</option>
          <option value="name">По названию</option>
          <option value="date">По дате обновления</option>
          {labels.map((v, i) => (
            <option key={i} value={i}>
              Сети · {v.toLowerCase()}
            </option>
          ))}
        </select>
        <button
          type="button"
          aria-label="Изменить порядок"
          disabled={sort.key === ''}
          onClick={() => order({ ...sort, dir: -sort.dir })}
        >
          {sort.dir === 1 ? <ArrowUp size={15} /> : <ArrowDown size={15} />}
        </button>
      </div>
      {error && (
        <p role="alert" className="my-2 text-sm text-destructive">
          {error}
        </p>
      )}
      <div className="pc-sub">
        {!readonly && (
          <button
            type="button"
            disabled={locked || activeNode?.status !== 'online'}
            onClick={() => void compare()}
          >
            {checking ? 'Сравниваем…' : 'Сравнить файлы'}
          </button>
        )}
        <span aria-live="polite">
          Показано {rows.length} из {providers.length} · {activeNode?.name}
        </span>
        {dirty && <button onClick={reset}>Сбросить фильтры</button>}
        <span>Переключатели меняют выбор для следующего применения.</span>
      </div>
      <div className={cards ? 'pc-cards' : 'pc-list'}>
        {!cards && rows.length > 0 && (
          <div className="pc-header">
            {sortButton('name', 'Провайдер')}
            {sortButton('date', 'Обновлено')}
            <div>
              {labels.map((v, i) => (
                <span key={v}>{sortButton(i, v)}</span>
              ))}
            </div>
            <span>Состав сетей</span>
            <span>Включён</span>
          </div>
        )}
        {rows.map(({ p, counts, meta, phase, message, status }) => {
          const Icon = icons[p.category] || Layers,
            open = opened === p.filename
          return (
            <article key={p.filename} className="pc-item" data-open={open}>
              <div className="pc-row">
                <button
                  className="pc-name"
                  type="button"
                  aria-expanded={open}
                  onClick={() => expand(open ? '' : p.filename)}
                >
                  <span data-kind={p.category}>
                    <Icon size={17} />
                  </span>
                  <span>
                    <b>{p.name}</b>
                    <small>{providerCategoryLabel(p.category)}</small>
                  </span>
                  <ChevronDown size={14} />
                </button>
                <span className="pc-time">
                  {meta?.last_refreshed_at ? formatDt(meta.last_refreshed_at).split(',')[0] : '—'}
                </span>
                <div className="pc-counts">
                  {counts.map((n, i) => (
                    <span key={i}>
                      <small>{labels[i]}</small>
                      {n == null ? '—' : n.toLocaleString('ru-RU')}
                    </span>
                  ))}
                </div>
                <div className="pc-state" data-unknown={!cidrDb || !changes?.has(p.filename)}>
                  {phase ? (
                    <button className="pc-alert" onClick={() => expand(open ? '' : p.filename)}>
                      {message}
                    </button>
                  ) : (
                    <span>{message}</span>
                  )}
                </div>
                <div className="pc-actions">
                  <Switch
                    aria-label={p.name + ': ' + (p.enabled ? 'включён' : 'выключен')}
                    disabled={locked || (!p.has_source && !p.enabled)}
                    checked={p.enabled}
                    onCheckedChange={(v) => onToggle(p.filename, v, p.name)}
                  />
                  {!readonly && (
                    <button
                      type="button"
                      disabled={locked}
                      aria-label={'Редактировать ' + p.name}
                      title="Редактировать файл на узле"
                      onClick={() => edit(p)}
                    >
                      <Pencil size={15} />
                    </button>
                  )}
                </div>
              </div>
              {open && (
                <div className="pc-details">
                  <b>{p.filename}</b>
                  <span>{p.description}</span>
                  <span>
                    Загрузка · {states[status] || status} · {formatDt(meta?.last_refreshed_at)}
                  </span>
                  {meta?.refresh_error && <p role="status">{meta.refresh_error}</p>}
                  <ProviderGeoSource source={meta?.source_used} />
                  {phase > 0 && (
                    <p>
                      {
                        [
                          '',
                          'Проверьте источник данных.',
                          'База и собранный файл различаются.',
                          'Проверьте локальные изменения перед отправкой на узел.',
                        ][phase]
                      }
                    </p>
                  )}
                  <button onClick={() => onNavigateTab?.('pipeline', 'pipeline-stage-' + (phase || 1))}>
                    {phase ? steps[phase - 1] : 'К обновлению'} →
                  </button>
                </div>
              )}
            </article>
          )
        })}
      </div>
      {!rows.length && (
        <div className="pc-empty">
          <Search size={23} />
          <b>{providers.length ? 'Нет провайдеров по выбранным фильтрам' : 'Нет провайдеров'}</b>
          {dirty && (
            <Button variant="outline" onClick={reset}>
              Сбросить
            </Button>
          )}
        </div>
      )}
      {providers.some((p) => parseProviderGeoSource(meta(p)?.source_used)?.provider === 'dbip') && (
        <DbipAttribution />
      )}
      <ProviderEditorDialog
        onSaved={() => {
          setComparison(undefined)
          onSaved?.()
        }}
        filename={editor?.filename ?? null}
        providerName={editor?.name || ''}
        open={!!editor}
        onOpenChange={(v) => {
          if (!v) edit(null)
        }}
      />
    </div>
  )
}
