import { useState, useEffect, useMemo } from 'react'
import { Activity, ArrowRight, Layers, Lightbulb, Power, Undo2 } from 'lucide-react'
import { getTelegramSettings, getCloudflareProxySettings, getLightHealth, getUsers } from '@/api/client'
import { useNode } from '@/context/NodeContext'
import { parseTimestamp } from '@/lib/datetime'
import type { FeatureToggleItem, PanelResourceHistoryPoint, PanelResourceCurrent } from '@/types'

type Props = {
  items: FeatureToggleItem[]
  draft: Record<string, boolean>
  points: PanelResourceHistoryPoint[]
  live: PanelResourceCurrent | null
  jump: (key: string) => void
  filter: (level: string) => void
  undo: (item: FeatureToggleItem) => void
  undoDisabled: (item: FeatureToggleItem) => boolean
}

const impact = { high: 'Высокая', medium: 'Средняя', low: 'Низкая', minimal: 'Минимальная' }
function Advice({ items, draft: v, jump }: Pick<Props, 'items' | 'draft' | 'jump'>) {
  const { nodes, nodesLoading } = useNode()
  const [token, setToken] = useState<boolean>()
  const [proxy, setProxy] = useState<boolean>()
  const [limits, setLimits] = useState<boolean>()
  useEffect(() => {
    let current = true
    setToken(undefined)
    setProxy(undefined)
    const enabled = (name: string) => items.some((x) => x.key === name && x.enabled)
    if (enabled('telegram'))
      void getTelegramSettings()
        .then((result) => {
          if (current) setToken(result.bot_token_set)
        })
        .catch(() => {})
    if (enabled('vpn_network'))
      void getCloudflareProxySettings()
        .then((result) => {
          if (current) setProxy(result.enabled)
        })
        .catch(() => {})
    return () => {
      current = false
    }
  }, [items])
  useEffect(() => {
    let current = true
    setLimits(undefined)
    if (!v.traffic_sync && items.some((x) => x.key === 'user_management' && x.enabled))
      void getUsers()
        .then((data) => {
          if (current) setLimits(data.some((row) => (row.traffic_limit_bytes ?? 0) > 0))
        })
        .catch(() => {})
    return () => {
      current = false
    }
  }, [items, v.traffic_sync])
  const remote = nodesLoading || nodes.length === 0 ? undefined : nodes.some((x) => !x.is_local)

  const tips: [string, string][] = []
  if (v.telegram && token === false)
    tips.push(['telegram', 'Для бота не задан токен. Укажите его в Telegram.'])
  if (v.node_health && remote === false && v.nodes)
    tips.push(['node_health', 'Удалённых узлов нет. Проверьте, нужен ли опрос.'])
  if (!v.traffic_sync && limits)
    tips.push(['traffic_sync', 'Есть лимиты трафика. Для их контроля включите сбор статистики.'])
  if (v.cloudflare_ips_update && proxy === false)
    tips.push([
      'cloudflare_ips_update',
      'Проксирование Cloudflare выключено. Проверьте, нужно ли обновлять списки IP.',
    ])
  if (!v.telegram && v.telegram_widgets)
    tips.push(['telegram_widgets', 'Виджеты не будут работать без Telegram.'])
  if (!v.telegram && (v.alert_rules || v.noc_reports))
    tips.push(['telegram', 'Доставка отчётов и оповещений через Telegram недоступна.'])
  if (!v.access_expiry && v.user_provisioning)
    tips.push(['access_expiry', 'Доступ абонентов не закроется автоматически по истечении срока.'])
  if (v.cidr_scheduler && !v.routing)
    tips.push(['routing', 'Планировщик CIDR включён, но для его работы нужно включить маршрутизацию.'])
  if (v.node_health && !v.nodes)
    tips.push(['node_health', 'Опрос узлов включён, а раздел управления узлами выключен.'])
  return (
    <section className="fm-tips">
      <h2>
        <Lightbulb size={17} />
        Рекомендации · {tips.length}
      </h2>
      {tips.length ? (
        tips.map(([key, text]) => (
          <button onClick={() => jump(key)} key={text}>
            {text}
            <span>
              Проверить функцию <ArrowRight size={13} />
            </span>
          </button>
        ))
      ) : (
        <small>В проверенных сочетаниях конфликтов нет.</small>
      )}
    </section>
  )
}
const display = (n?: number | null) =>
  n == null ? '—' : n.toLocaleString('ru-RU', { maximumFractionDigits: 1 })
function Metrics({ points, live, items, jump }: Pick<Props, 'items' | 'points' | 'live' | 'jump'>) {
  const [week, range] = useState(false),
    [cpu, metric] = useState(false)
  const [restart, setRestart] = useState<number>()
  useEffect(() => {
    let current = true
    void getLightHealth()
      .then((health) => {
        if (current && health.started_at) setRestart(parseTimestamp(health.started_at)?.getTime())
      })
      .catch(() => {})
    return () => {
      current = false
    }
  }, [items])
  const samples = useMemo(() => {
    const entries = new Map<number, PanelResourceHistoryPoint>()
    for (const point of live ? [...points, live] : points) {
      // Нулевой объём памяти означает, что сборщик не нашёл процесс панели.
      if (!(point.total_panel_memory_mb > 0)) continue
      const t = parseTimestamp(point.timestamp)?.getTime()
      if (t != null && Number.isFinite(t)) entries.set(t, point)
    }
    return Array.from(entries, ([time, value]) => ({ time, value })).sort((a, b) => a.time - b.time)
  }, [points, live])
  const latest = samples[samples.length - 1]
  const before =
    restart && latest && latest.time >= restart
      ? samples
          .slice()
          .reverse()
          .find((x) => x.time < restart)?.value
      : undefined
  const current = latest?.value
  const ram = display(current?.total_panel_memory_mb),
    load = display(current?.backend_cpu_percent)
  const from = (latest?.time ?? 0) - (week ? 7 : 1) * 86400000
  const series = samples
    .filter((x) => x.time >= from)
    .map(({ time, value }) => ({ time, y: cpu ? value.backend_cpu_percent : value.total_panel_memory_mb }))
    .filter((x) => Number.isFinite(x.y))
  const min = Math.min(...series.map((x) => x.y)),
    max = Math.max(...series.map((x) => x.y))
  const span = (latest?.time ?? 0) - (series[0]?.time ?? 0)
  const line = series
    .map(
      ({ time, y }) =>
        (240 * (time - series[0].time)) / (span || 1) +
        ',' +
        (max === min ? 34 : 61 - (56 * (y - min)) / (max - min)),
    )
    .join(' ')

  return (
    <section className="fm-stats">
      <h2>
        <Activity size={17} />
        Ресурсы панели
      </h2>
      <div className="fm-pick">
        {['24 ч', '7 дней'].map((t, i) => (
          <button key={t} aria-pressed={week === !!i} onClick={() => range(!!i)}>
            {t}
          </button>
        ))}
      </div>
      <div className="fm-pick">
        {['RAM · ' + ram + ' МБ', 'CPU · ' + load + '%'].map((t, i) => (
          <button key={t} aria-pressed={cpu === !!i} onClick={() => metric(!!i)}>
            {t}
          </button>
        ))}
      </div>
      {series.length > 1 ? (
        <>
          <svg
            role="img"
            aria-label={'Динамика ' + (cpu ? 'CPU' : 'RAM') + ' за ' + (week ? 'неделю' : 'сутки')}
            viewBox="0 0 240 68"
          >
            <path d="M0 10H240 M0 34H240 M0 58H240" stroke="currentColor" opacity=".12" />
            <polygon points={'0,68 ' + line + ' 240,68'} fill="var(--hot)" opacity=".09" />
            <polyline fill="none" stroke="var(--hot)" strokeWidth="2" points={line} />
          </svg>
          <small>
            {week ? '7 дней' : '24 часа'} · {display(min)}–{display(max)} {cpu ? '%' : 'МБ'}
          </small>
        </>
      ) : (
        <small>{series.length ? 'Для графика нужен ещё один замер.' : 'За этот период замеров нет.'}</small>
      )}
      {before && (
        <div className="fm-before">
          <b>До перезапуска и сейчас</b>
          <small>
            RAM {display(before.total_panel_memory_mb)} → {ram} МБ · CPU {display(before.backend_cpu_percent)}{' '}
            → {load}%
          </small>
        </div>
      )}
      <details>
        <summary>Фоновые задачи</summary>
        <small>Сохранённые настройки</small>
        {items
          .filter((x) => x.group === 'background')
          .map((x) => (
            <button
              type="button"
              className="fm-level w-full text-left"
              key={x.key}
              onClick={() => jump(x.key)}
            >
              {x.label}
              <b>{x.enabled ? 'Вкл.' : 'Выкл.'}</b>
            </button>
          ))}
      </details>
    </section>
  )
}
export default function ModuleInsights({
  items,
  draft,
  points,
  live,
  jump,
  filter,
  undo,
  undoDisabled,
}: Props) {
  const edits = items.filter((x) => x.enabled !== draft[x.key])
  return (
    <aside>
      <button
        className="fm-mobile fm-link"
        onClick={() => document.querySelector('.fm-tools')?.scrollIntoView({ block: 'start' })}
      >
        К списку функций
      </button>
      {!edits.length ? (
        <Metrics items={items} jump={jump} points={points} live={live} />
      ) : (
        <section>
          <h2>
            <Power size={16} />
            Изменения · {edits.length}
          </h2>
          {edits.map((x) => (
            <div className="fm-change" key={x.key}>
              <div>
                <b>{x.label}</b>
                <small>{draft[x.key] ? 'Включится' : 'Отключится'}</small>
              </div>
              <button
                aria-label={'Вернуть · ' + x.label}
                disabled={undoDisabled(x)}
                className="disabled:cursor-not-allowed disabled:opacity-40"
                onClick={() => undo(x)}
              >
                <Undo2 size={15} />
              </button>
            </div>
          ))}
          <button className="fm-link" onClick={() => filter('edited')}>
            Все изменения <ArrowRight size={14} />
          </button>
        </section>
      )}
      <Advice items={items} draft={draft} jump={jump} />
      {!edits.length && (
        <section>
          <h2>
            <Layers size={17} />
            Нагрузка по функциям
          </h2>
          {Object.entries(impact).map(([k, t]) => (
            <button className="fm-level" key={k} onClick={() => filter(k)}>
              <i data-level={k} />
              {t}
              <b>{items.filter((x) => x.resource_impact_level === k && draft[x.key]).length}</b>
            </button>
          ))}
        </section>
      )}
    </aside>
  )
}
