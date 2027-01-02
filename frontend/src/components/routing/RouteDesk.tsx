import { useEffect, useState } from 'react'
import { ArrowRight, ArrowRightLeft, ChevronRight, Globe2, Layers, Search } from 'lucide-react'
import { getRouteForecast, getRoutingOverview, getRoutingProviderContent, getRoutingResultContent, type RouteForecast } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { runLatest } from '@/lib/latestRequest'
import type { RoutingOverview } from '@/types'
import { findIpv4Entries, parseIpv4 } from './utils'

interface Props {
  data: RoutingOverview
  locked: boolean
  onManage: () => void
  onToggle: (filename: string, enabled: boolean, name: string) => void
}

interface FileMatch {
  label: string
  enabled?: boolean
  rows: string[]
  incomplete: boolean
  unavailable?: boolean
}

function RouteComparison({ data }: Pick<Props, 'data'>) {
  const [forecast, setForecast] = useState<RouteForecast | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const latest = useLatestRequest(data.node_id)
  useEffect(() => () => latest.reset(null), [latest])
  useEffect(() => {
    if (!forecast) return
    const timer = window.setTimeout(() => {
      setForecast(null)
      setError('Снимок устарел. Повторите сравнение.')
    }, 60_000)
    return () => window.clearTimeout(timer)
  }, [forecast])

  function compare() {
    const id = data.node_id
    if (busy || id == null) return
    setForecast(null)
    setError('')
    setBusy(true)
    void runLatest(latest, () => getRouteForecast(id), {
      apply: (result) => {
        if (result.node_id !== id) setError('Узел изменился. Обновите обзор.')
        else setForecast(result)
      },
      fail: (reason) => setError(reason instanceof Error ? reason.message : 'Не удалось прочитать файлы узла'),
      settle: () => setBusy(false),
    })
  }

  const stats = data.route_stats
  return <>
    <section className="rt-forecast">
      <div className="rt-title"><ArrowRightLeft aria-hidden /><h2>Изменения сетей</h2></div>
      <div className="rt-comparison">
        <div>
          <span>В итоговом файле</span>
          <strong>{forecast ? forecast.current_count?.toLocaleString('ru-RU') ?? 'Нет данных'
            : stats.result_route_ips_exists ? stats.result_route_ips_count.toLocaleString('ru-RU') : 'Нет данных'}</strong>
        </div>
        {forecast?.added && forecast.removed && <ArrowRight aria-hidden />}
        <div>
          <span>{forecast ? 'В прогнозе' : 'Во входных списках'}</span>
          <strong>{forecast ? forecast.prepared_count?.toLocaleString('ru-RU') ?? 'Нет данных'
            : stats.config_include_total.toLocaleString('ru-RU')}</strong>
        </div>
        {forecast?.added && forecast.removed && (
          <div className="rt-delta" role="status">
            <b><span className="sr-only">Добавления: </span>+{forecast.added.length.toLocaleString('ru-RU')}</b>
            <b><span className="sr-only">Удаления: </span>−{forecast.removed.length.toLocaleString('ru-RU')}</b>
          </div>
        )}
      </div>
      <p>Включено списков провайдеров · {data.providers.filter((p) => p.enabled).length} из {data.providers.length}</p>
      <p>Сравниваем route-ips.txt с включёнными списками и ручными сетями узла. Встроенные списки и doall.sh могут изменить итог.</p>
      <Button type="button" className="my-3" variant="outline" aria-disabled={busy} disabled={data.node_id == null} onClick={compare}>
        {busy ? 'Читаем файлы…' : forecast || error ? 'Сравнить заново' : 'Сравнить сети'}
      </Button>
      {error && <p role="alert">{error}</p>}
      {forecast && <div aria-live="polite">
        {forecast.prepared_count != null && <p>
          Лимит OpenVPN · {forecast.limit}
          {forecast.prepared_count > forecast.limit && <strong> · превышен на {forecast.prepared_count - forecast.limit}</strong>}
        </p>}
        {forecast.added && forecast.removed ? (
          forecast.added.length || forecast.removed.length ? <>
            <div className="rt-changes">
              <NetworkChanges label="Добавления" rows={forecast.added} />
              <NetworkChanges label="Удаления" rows={forecast.removed} />
            </div>
            <p>Удалённую строку может покрывать другая сеть.</p>
          </> : <strong>Различий нет</strong>
        ) : <p role="status">Нет данных для сравнения. Не удалось полностью проверить: {forecast.incomplete.join(', ')}.</p>}
      </div>}
      <p>AntiZapret исключает только точные совпадения CIDR: исключение /25 не разделит сеть /24.</p>
    </section>
    <IpLookup data={data} forecast={forecast} />
  </>
}

function NetworkChanges({ label, rows }: { label: string; rows: string[] }) {
  const [limit, setLimit] = useState(10)
  return <div>
    <strong>{label}</strong>
    {!rows.length && <p>Нет</p>}
    {rows.slice(0, limit).map((row) => <code key={row}>{row}</code>)}
    {rows.length > limit && <Button type="button" size="sm" variant="link" aria-label={`${label}: ещё сети`}
      onClick={() => setLimit(limit + 50)}>Ещё {Math.min(50, rows.length - limit)}</Button>}
  </div>
}

function IpLookup({ data, forecast }: Pick<Props, 'data'> & { forecast: RouteForecast | null }) {
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [matches, setMatches] = useState<FileMatch[] | null>(null)
  const latest = useLatestRequest<number | null | undefined>(data.node_id)
  useEffect(() => () => latest.reset(null), [latest])
  const ip = parseIpv4(query.trim())
  const unchanged = forecast?.unchanged

  // Отдельно проверяем источники, в том числе выключенные списки.
  async function check() {
    if (busy || ip == null) return
    const current = latest.begin()
    setBusy(true)
    setError('')
    setMatches(null)
    const result: FileMatch[] = []
    const unavailable = (label: string, enabled?: boolean) => {
      result.push({ label, enabled, rows: [], incomplete: true, unavailable: true })
    }
    try {
      const expected = data.node_id
      if (expected == null || (await getRoutingOverview()).node_id !== expected) {
        throw new Error('Узел изменился. Обновите данные и повторите проверку.')
      }
      if (!current()) return
      const summary = 'Итоговый файл узла'
      if (data.route_stats.result_route_ips_exists) {
        try {
          const file = await getRoutingResultContent('route_ips')
          result.push({ label: summary, ...findIpv4Entries(file.content, ip) })
        } catch {
          unavailable(summary)
        }
      } else {
        unavailable(summary)
      }
      for (const provider of data.providers) {
        if (!current()) return
        if (!provider.has_source && !provider.enabled) {
          unavailable(provider.name, provider.enabled)
          continue
        }
        try {
          const file = await getRoutingProviderContent(provider.filename)
          result.push({ label: provider.name, enabled: provider.enabled, ...findIpv4Entries(file.content, ip) })
        } catch {
          unavailable(provider.name, provider.enabled)
        }
      }
      if (!current()) return
      const fresh = await getRoutingOverview()
      if (fresh.node_id !== expected ||
          JSON.stringify(fresh.providers) !== JSON.stringify(data.providers) ||
          JSON.stringify(fresh.route_stats) !== JSON.stringify(data.route_stats)) {
        throw new Error('Узел или списки изменились. Обновите данные и повторите проверку.')
      }
      if (current()) setMatches(result)
    } catch (reason) {
      if (current()) setError(reason instanceof Error ? reason.message : 'Не удалось проверить списки')
    } finally {
      if (current()) setBusy(false)
    }
  }

  return (
    <section className="rt-check">
      <div className="rt-title"><Globe2 aria-hidden /><h2>Проверка IP по спискам</h2></div>
      <p>Проверяем IPv4 в файлах узла и провайдеров. Соединение с адресом не выполняется.</p>
      <form className="rt-search" onSubmit={(event) => {
        event.preventDefault()
        void check()
      }}>
        <label>
          <Search aria-hidden />
          <input
            aria-label="Проверить IPv4"
            placeholder="Введите IPv4"
            autoComplete="off"
            maxLength={15}
            value={query}
            disabled={busy}
            onChange={(event) => {
              setQuery(event.target.value)
              setError('')
              setMatches(null)
            }}
          />
        </label>
        <Button type="submit" disabled={ip == null || busy}>{busy ? 'Проверяем…' : 'Проверить'}</Button>
      </form>
      {ip == null && query && <p role="status">Введите IPv4 целиком, например 192.0.2.1</p>}
      {ip != null && unchanged && forecast?.added && forecast.removed && (
        <div className="rt-result" aria-live="polite">
          {([['Итоговый файл', forecast.removed], ['Прогноз', forecast.added]] as const).map(([label, rows]) => {
            const hit = findIpv4Entries([...unchanged, ...rows].join('\n'), ip)
            return <div key={label}><span>{label} · снимок</span><b>{hit.rows.join(', ') || 'Не найден'}</b></div>
          })}
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {matches && (
        <div className="rt-result" aria-live="polite">
          {matches.map(({ label, rows, enabled, incomplete, unavailable }) => (
            <div className="rt-ip-match" key={label} data-incomplete={incomplete}>
              <span>
                <strong>{label}</strong>
                {enabled != null && <small>{enabled ? 'Список включён' : 'Список выключен'}</small>}
              </span>
              <b className={rows.length ? 'rt-ip-on' : undefined}>
                {rows.length ? rows.join(', ') : unavailable ? 'Нет данных' : incomplete ? 'Неполные данные' : 'Не найден'}
              </b>
            </div>
          ))}
          {matches.some((item) => item.incomplete) && (
            <p role="status">
              Проверка неполная.
              {matches.some((item) => item.unavailable) && ' Часть файлов недоступна на узле.'}
              {matches.some((item) => item.incomplete && !item.unavailable) &&
                ' Учтены только строки IPv4 и CIDR. ASN, исключения и другие записи требуют отдельной проверки.'}
            </p>
          )}
        </div>
      )}
    </section>
  )
}

export default function RouteDesk({ data, onToggle, onManage, locked }: Props) {
  const stats = data.route_stats
  const scope = JSON.stringify([data.node_id, data.timestamp, data.providers.map((p) => [p.filename, p.enabled, p.cidr_count, p.has_source]), stats])
  return (
    <div className="rt-grid">
      <RouteComparison key={scope} data={data} />
      <section className="rt-list">
        <div className="rt-title">
          <Layers aria-hidden />
          <h2>Списки провайдеров</h2>
          <button type="button" onClick={onManage}>Управление <ChevronRight aria-hidden /></button>
        </div>
        {data.providers.map((provider) => (
          <div className="rt-entry" key={provider.filename}>
            <Switch
              aria-label={`Список ${provider.name}`}
              checked={provider.enabled}
              disabled={locked || (!provider.has_source && !provider.enabled)}
              onCheckedChange={(next) => onToggle(provider.filename, next, provider.name)}
            />
            <b>{provider.name}</b>
            <code>{provider.filename}</code>
            <span>{provider.has_source || provider.enabled ? `${provider.cidr_count.toLocaleString('ru-RU')} CIDR` : 'Нет файла'}</span>
            <small>{provider.enabled ? 'Включён' : 'Выключен'}</small>
          </div>
        ))}
      </section>
    </div>
  )
}
