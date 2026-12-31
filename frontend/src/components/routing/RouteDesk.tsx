import { useEffect, useState } from 'react'
import { ArrowRightLeft, ChevronRight, Globe2, Layers, Search } from 'lucide-react'
import { getRoutingOverview, getRoutingProviderContent, getRoutingResultContent } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { useLatestRequest } from '@/hooks/useLatestRequest'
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

function IpLookup({ data }: Pick<Props, 'data'>) {
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [matches, setMatches] = useState<FileMatch[] | null>(null)
  const latest = useLatestRequest<number | null | undefined>(data.node_id)
  useEffect(() => () => latest.reset(null), [latest])
  const ip = parseIpv4(query.trim())

  // В API нет единого снимка. Читаем файлы только по команде, последовательно,
  // и не выдаём состав списков за прогноз работы уже применённых правил.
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
  const enabled = data.providers.filter((p) => p.enabled).length
  const scope = JSON.stringify([data.node_id, data.providers.map((p) => [p.filename, p.enabled, p.cidr_count, p.has_source]), stats])
  return (
    <div className="rt-grid">
      <section>
        <div className="rt-title"><ArrowRightLeft aria-hidden /><h2>Сети на узле</h2></div>
        <div className="rt-comparison">
          <div>
            <span>В итоговом файле</span>
            <strong>{stats.result_route_ips_exists ? stats.result_route_ips_count.toLocaleString('ru-RU') : 'Нет данных'}</strong>
          </div>
          <div>
            <span>Во входных списках</span>
            <strong>{stats.config_include_total.toLocaleString('ru-RU')}</strong>
          </div>
        </div>
        <p>Включено списков провайдеров · {enabled} из {data.providers.length}</p>
        <p>Строки могут пересекаться. Точный состав сетей после применения неизвестен.</p>
      </section>
      <IpLookup key={scope} data={data} />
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
