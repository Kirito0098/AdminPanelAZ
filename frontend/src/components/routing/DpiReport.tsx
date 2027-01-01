import { useState } from 'react'
import { Switch } from '@/components/ui/switch'
import { Button } from '@/components/ui/button'
import { Search } from 'lucide-react'

import type { CidrProviderInfo } from '@/types'
import type { RoutingTab } from './routingWorkflow'

interface ReportNode {
  node_id: string
  checker_provider: string | null
  file: string | null
  severity: string
  alive: string | null
  alive_ms?: string | null
  tcp_ms?: string | null
  dpi_method?: string | null
}

export interface Controls {
  locked: boolean
  readonly: boolean
  toggle: (filename: string, enabled: boolean, name: string) => void
  apply: () => void
  node: string
}
interface Report {
  done: boolean
  skipped: number
  nodes: ReportNode[]
}
interface Props {
  controls: Controls
  result: Report
  providers: CidrProviderInfo[]
  onNavigateTab?: (tab: RoutingTab) => void
}

const checkerNames: Record<string, string> = {
  'US.GH-HPRN': 'Self check',
  'PL.AKM-01': 'Akamai',
  'SE.AKM-01': 'Akamai',
  'DE.AWS-01': 'AWS',
  'US.AWS-01': 'AWS',
  'US.CDN77-01': 'CDN77',
  'CA.CF-01': 'Cloudflare',
  'CA.CF-02': 'Cloudflare',
  'US.CF-01': 'Cloudflare',
  'US.CF-02': 'Cloudflare',
  'FR.CNTB-01': 'Contabo',
  'FR.CNTB-02': 'Contabo',
  'DE.DO-01': 'DigitalOcean',
  'UK.DO-01': 'DigitalOcean',
  'UK.DO-02': 'DigitalOcean',
  'CA.FST-01': 'Fastly',
  'US.FST-01': 'Fastly',
  'US.FTBVM-01': 'FT/BuyVM',
  'US.FTBVM-02': 'FT/BuyVM',
  'LU.GCORE-01': 'Gcore',
  'US.GC-01': 'Google Cloud',
  'US.GC-02': 'Google Cloud',
  'DE.HE-01': 'Hetzner',
  'DE.HE-02': 'Hetzner',
  'FI.HE-01': 'Hetzner',
  'FI.HE-02': 'Hetzner',
  'FI.HE-03': 'Hetzner',
  'US.MBCOM-01': 'Melbicom',
  'NL.MS-01': 'Microsoft/Azure',
  'ES.OR-01': 'Oracle',
  'SG.OR-01': 'Oracle',
  'FR.OVH-01': 'OVH',
  'FR.OVH-02': 'OVH',
  'NL.SW-01': 'Scaleway',
  'DE.VLTR-01': 'Vultr',
  'US.VLTR-01': 'Vultr',
}

const groups = ['Обнаружено', 'Не обнаружено', 'Неоднозначно', 'Без результата']
const statuses: Record<string, string> = {
  detected: 'Обнаружено',
  not_detected: 'Не обнаружено',
  unlikely: 'Маловероятно',
  possible_detected: 'Возможно',
  unknown: 'Неизвестно',
  missing: 'Нет результата',
}
const availability: Record<string, string> = { yes: 'Отвечает', no: 'Не отвечает', unknown: 'Неизвестно' }
const group = (n: ReportNode) =>
  n.severity === 'detected' ? 0 : n.severity === 'not_detected' ? 1 : n.severity === 'missing' ? 3 : 2
const duration = (v?: string | null) => (v == null ? '' : v.replace('.', ',') + ' мс')

export function DpiReport({ controls, result, providers, onNavigateTab }: Props) {
  const [active, select] = useState(-1),
    [query, type] = useState('')
  const rows = result.nodes
  const visible = rows.filter(
    (n) =>
      (active < 0 || active === group(n)) &&
      [n.node_id, n.checker_provider].join(' ').toLowerCase().includes(query.trim().toLowerCase()),
  )
  const order = [0, 2, 1, 3]
  visible.sort((a, b) => order[group(a)] - order[group(b)])
  const noReply = rows.filter((n) => n.alive === 'no').length
  const counts = new Map<string, number>()
  for (const n of rows) if (n.file) counts.set(n.file, (counts.get(n.file) || 0) + 1)
  const matched = rows.filter((n) => n.file).length
  return (
    <section className="dpi-report">
      <header>
        <h3>Результаты TCP 16–20</h3>
        <span>{result.done ? 'Проверка завершена' : 'Нет отметки о завершении'}</span>
      </header>
      <div className="dpi-filters">
        {groups.map((label, i) => (
          <button
            type="button"
            key={label}
            aria-pressed={i === active}
            onClick={() => select(active === i ? -1 : i)}
          >
            <span>
              <i data-tone={i} />
              {label}
            </span>
            <b>{rows.filter((n) => group(n) === i).length}</b>
          </button>
        ))}
      </div>
      <p>
        Узлов без ответа — {noReply}. Если строки TCP нет, результат неизвестен. Отсутствие ответа само по
        себе не подтверждает DPI.
      </p>
      {result.skipped > 0 && (
        <p role="status">Нераспознанных строк — {result.skipped}. Они не вошли в отчёт.</p>
      )}
      <div className="dpi-actions">
        <div>
          <strong>Списки на узле · {controls.node}</strong>
          <p>
            {controls.readonly
              ? 'Только просмотр. Управление доступно на основном узле.'
              : 'Переключатель меняет весь список провайдера. Маршруты изменятся после подтверждения.'}
          </p>
        </div>
        {!controls.readonly && (
          <Button variant="outline" type="button" disabled={controls.locked} onClick={controls.apply}>
            Проверить и применить
          </Button>
        )}
      </div>
      <div className="dpi-data">
        <div className="dpi-tools">
          <button
            type="button"
            aria-pressed={active < 0 && !query}
            onClick={() => {
              select(-1)
              type('')
            }}
          >
            Все узлы · {rows.length}
          </button>
          <label>
            <Search size={15} />
            <input
              aria-label="Поиск по узлам"
              placeholder="ID узла или провайдер"
              value={query}
              onChange={(e) => type(e.target.value)}
            />
          </label>
          <span aria-live="polite">
            Показано {visible.length} из {rows.length}
          </span>
        </div>
        <div className="dpi-row dpi-head">
          <span>Узел и провайдер</span>
          <span>Доступность</span>
          <span>TCP 16–20</span>
          <span>Список провайдера</span>
        </div>
        {visible.map((n) => {
          const provider = providers.find((p) => p.filename === n.file)
          return (
            <article className="dpi-row" key={n.node_id}>
              <div>
                <b>{n.node_id}</b>
                <small>{n.checker_provider || 'Провайдер неизвестен'}</small>
              </div>
              <div>
                <span className="dpi-mobile">Доступность</span>
                {availability[n.alive ?? ''] || 'Нет данных'}
                <small>{duration(n.alive_ms)}</small>
              </div>
              <div>
                <span className="dpi-mobile">TCP 16–20</span>
                <i data-tone={group(n)} />
                {statuses[n.severity]}
                <small>
                  {n.dpi_method ? 'Метод ' + n.dpi_method + ' ' : ''}
                  {duration(n.tcp_ms)}
                </small>
              </div>
              <div className="dpi-control">
                {provider ? (
                  <>
                    <div>
                      <span>{provider.name}</span>
                      <small>
                        {!provider.has_source && !provider.enabled
                          ? 'Нет файла на узле'
                          : provider.enabled
                            ? 'Включён'
                            : 'Выключен'}
                      </small>
                      {(counts.get(provider.filename) ?? 0) > 1 && (
                        <small>Строк в отчёте · {counts.get(provider.filename)}</small>
                      )}
                    </div>
                    <Switch
                      aria-label={'Список ' + provider.name + ' для ' + n.node_id}
                      checked={provider.enabled}
                      disabled={controls.locked || (!provider.enabled && !provider.has_source)}
                      onCheckedChange={(enabled) =>
                        controls.toggle(provider.filename, enabled, provider.name)
                      }
                    />
                  </>
                ) : (
                  <small>
                    {n.checker_provider === 'Самопроверка' ? 'Список не требуется' : 'Нет в каталоге'}
                  </small>
                )}
              </div>
            </article>
          )
        })}
        {!visible.length && <p>Совпадений нет. Нажмите «Все узлы», чтобы сбросить фильтры.</p>}
        <footer>
          Сопоставлено со списками — {matched} из {rows.length}.
          {onNavigateTab && (
            <button type="button" onClick={() => onNavigateTab('providers')}>
              К провайдерам →
            </button>
          )}
        </footer>
      </div>
    </section>
  )
}

// Read console events only. No probes, network requests or changes to routing.
export function readCheckerLog(text: string, providers: CidrProviderInfo[]): Report | null {
  const rows = new Map<string, ReportNode>()
  const aliases: Record<string, string> = {
    AWS: 'Amazon',
    'Microsoft/Azure': 'Microsoft Azure',
    'Google Cloud': 'Google',
  }
  let skipped = 0,
    done = false
  for (const raw of text.split(/\r\n?|\n/)) {
    const line = raw.trim().replace(/\\$/, '').trim()
    if (!line) continue
    if (/INFO:\s*Done\.?$/i.test(line)) {
      done = true
      continue
    }
    const event = line.match(/DPI checking\(#([\w.-]+)\)\/INFO:\s*(alived|tcp 16-20):\s*([a-z_ ]+)/i)
    if (!event) {
      skipped++
      continue
    }
    const id = event[1].toUpperCase(),
      alive = event[2].toLowerCase() === 'alived'
    const value = event[3].trim().toLowerCase().replace(/ +/g, '_')
    if (
      !(
        alive
          ? ['yes', 'no', 'unknown']
          : ['detected', 'not_detected', 'possible_detected', 'unlikely', 'unknown']
      ).includes(value)
    ) {
      skipped++
      continue
    }
    const name = Object.prototype.hasOwnProperty.call(checkerNames, id) ? checkerNames[id] : null
    const provider = providers.find((p) => p.name === (aliases[name ?? ''] || name))
    const row: ReportNode = rows.get(id) || {
      node_id: id,
      checker_provider: name === 'Self check' ? 'Самопроверка' : name,
      file: provider?.filename || null,
      alive: null,
      severity: 'missing',
    }
    const ms = line.match(/\breqtime:\s*(\d+(?:\.\d+)?)\s*ms/i)?.[1] ?? null
    if (alive) {
      row.alive = value
      row.alive_ms = ms
    } else {
      row.severity = value
      row.tcp_ms = ms
      row.dpi_method = line.match(/\bmethod:\s*(\d+)/i)?.[1] ?? null
    }
    rows.set(id, row)
  }
  return rows.size ? { done, skipped, nodes: [...rows.values()] } : null
}
