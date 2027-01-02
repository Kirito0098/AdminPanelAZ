import { useCallback, useEffect, useRef, useState } from 'react'
import { Globe, Library, Network, Plus, RefreshCw, Search, Trash2 } from 'lucide-react'
import { ApiError, getWarperCatalogInstalled, warperExitAction } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import Spinner from '@/components/ui/Spinner'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { useNode } from '@/context/NodeContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import type { WarperCatalogInstalledResponse } from '@/types'
import './exitRules.css'

interface ExitRulesProps {
  exitId: string
  onUpdated: () => void
  onClose: () => void
  disabled?: boolean
}
interface Rules {
  name?: string
  custom_domains: string[]
  ip_ranges: string[]
  lists: string[]
  catalogs: string[]
}
const builtins = { gemini: 'Gemini', chatgpt: 'ChatGPT' }
type Kind = 'domains' | 'ips'
const kinds: Kind[] = ['domains', 'ips']

function normalize(value: string, kind: Kind) {
  if (kind === 'domains') {
    const domain = value.trim().toLowerCase().replace(/\.$/, '')
    if (domain.length > 253 || !domain.includes('.') || !/^[a-z0-9._-]+$/.test(domain)) return null
    if (domain.split('.').some((s) => !s || s.length > 63 || s.startsWith('-') || s.endsWith('-')))
      return null
    return domain
  }
  const match = /^(\d{1,3}(?:\.\d{1,3}){3})(?:\/(\d{1,2}))?$/.exec(value.trim())
  if (!match) return null
  const octets = match[1].split('.').map(Number)
  const [first, second] = octets
  const mask = Number(match[2] ?? 32)
  if (
    octets.some((n) => n > 255) ||
    !first ||
    first === 127 ||
    first >= 224 ||
    (first === 169 && second === 254) ||
    mask < 1 ||
    mask > 32
  )
    return null
  return octets.join('.') + '/' + mask
}

function errorMessage(error: unknown) {
  if (error instanceof ApiError && error.status === 501)
    return 'Версия AZ-WARP на этом узле не поддерживает правила выходов.'
  return error instanceof Error ? error.message : 'Не удалось получить ответ от узла.'
}

export default function ExitRules({ exitId, onUpdated, onClose, disabled }: ExitRulesProps) {
  const { activeNode } = useNode()
  const replica = useHaReplicaReadonly()
  const [nodeId] = useState(activeNode?.id)
  const [initialExit] = useState(exitId)
  const [tab, setTab] = useState('domains')
  const [rules, setRules] = useState<Rules | null>(null)
  const [catalog, setCatalog] = useState<WarperCatalogInstalledResponse['items']>([])
  const [catalogError, setCatalogError] = useState('')
  const [draft, setDraft] = useState({ domains: '', ips: '' })
  const [search, setSearch] = useState('')
  const [limit, setLimit] = useState(40)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [remove, setRemove] = useState('')
  const [discard, setDiscard] = useState(false)
  const mounted = useRef(false)
  const current = useRef<symbol | null>(null)
  const readonly = replica || disabled || nodeId !== activeNode?.id
  const locked = busy || loading || readonly
  const dirty = Boolean(draft.domains.trim() || draft.ips.trim())

  const load = useCallback(async () => {
    const id = Symbol()
    current.current = id
    setLoading(true)
    setError('')
    try {
      const { data } = await warperExitAction<Rules>('get_exit', { exit_id: exitId })
      if (id !== current.current) return
      if (!data || !Array.isArray(data.custom_domains) || !Array.isArray(data.ip_ranges)) {
        throw new Error('Узел не вернул правила выхода.')
      }
      setRules({ ...data, lists: data.lists ?? [], catalogs: data.catalogs ?? [] })
    } catch (reason) {
      if (id === current.current) {
        setRules(null)
        setError(errorMessage(reason))
      }
    } finally {
      if (id === current.current) setLoading(false)
    }
  }, [exitId])

  useEffect(() => {
    mounted.current = true
    void load()
    return () => {
      mounted.current = false
      current.current = null
    }
  }, [load])

  useEffect(() => {
    if (nodeId !== activeNode?.id || exitId !== initialExit) onClose()
  }, [nodeId, activeNode?.id, exitId, initialExit, onClose])

  const [retry, setRetry] = useState(0)
  const [fetching, setFetching] = useState(false)
  useEffect(() => {
    if (tab !== 'lists') return
    let cancelled = false
    setFetching(true)
    setCatalogError('')
    getWarperCatalogInstalled()
      .then((data) => {
        if (!cancelled) setCatalog(data.items)
      })
      .catch((reason) => {
        if (!cancelled) {
          setCatalog([])
          setCatalogError(errorMessage(reason))
        }
      })
      .finally(() => {
        if (!cancelled) setFetching(false)
      })
    return () => {
      cancelled = true
    }
  }, [tab, retry, nodeId])

  async function mutate(action: string, payload: Record<string, unknown>, clear?: Kind) {
    if (locked || !rules) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const { message } = await warperExitAction(action, { exit_id: exitId, ...payload })
      if (!mounted.current) return
      if (clear) setDraft((old) => ({ ...old, [clear]: '' }))
      setRemove('')
      setNotice(message || 'Правила обновлены')
      await load()
      if (mounted.current) onUpdated()
    } catch (reason) {
      if (mounted.current) setError(errorMessage(reason))
    } finally {
      if (mounted.current) setBusy(false)
    }
  }

  async function add(kind: Kind, existing: string[]) {
    if (locked) return
    setError('')
    setNotice('')
    const entries = new Set<string>()
    const lines = draft[kind].split(/\r?\n/)
    for (const [i, line] of lines.entries()) {
      if (!line.trim()) continue
      const value = normalize(line, kind)
      if (!value) {
        setError(
          'Строка ' +
            (i + 1) +
            ' · ' +
            (kind === 'domains'
              ? 'Укажите домен без протокола и пути.'
              : 'Укажите IPv4 или допустимую подсеть с маской от /1 до /32.'),
        )
        return
      }
      entries.add(value)
    }
    for (const value of existing) entries.delete(value)
    if (!entries.size) {
      setNotice('Все записи уже добавлены.')
      return
    }
    const [value] = entries
    if (entries.size === 1) {
      return kind === 'domains'
        ? mutate('add_exit_domain', { domain: value }, kind)
        : mutate('add_exit_ip', { cidr: value }, kind)
    }
    return mutate('append_exit_' + kind + '_text', { text: [...entries].join('\n') }, kind)
  }

  function resetView() {
    setSearch('')
    setRemove('')
    setNotice('')
    setLimit(40)
    setError('')
  }

  function close() {
    if (busy) return
    if (dirty) setDiscard(true)
    else onClose()
  }

  const query = search.trim().toLowerCase()
  const matches = (value: string) => value.toLowerCase().includes(query)
  const filter = (label: string) => (
    <label className="er-search">
      <Search size={15} />
      <Input
        type="search"
        aria-label={label}
        placeholder={label}
        value={search}
        onChange={(event) => {
          setSearch(event.target.value)
          setRemove('')
          setLimit(40)
        }}
      />
    </label>
  )
  const more = (total: number) =>
    limit < total && (
      <Button variant="ghost" size="sm" onClick={() => setLimit((n) => n + 40)}>
        Показать ещё · {total - limit}
      </Button>
    )

  function addresses(kind: Kind, values: string[]) {
    const domains = kind === 'domains'
    const shown = values.filter(matches)
    const label = domains ? 'Домены' : 'IPv4-подсети'
    return (
      <TabsContent key={kind} value={kind}>
        {!readonly && (
          <form
            onSubmit={(event) => {
              event.preventDefault()
              void add(kind, values)
            }}
          >
            <Textarea
              aria-label={domains ? 'Новые домены' : 'Новые IPv4-подсети'}
              spellCheck={false}
              autoCapitalize="off"
              placeholder={domains ? 'example.org' : '192.0.2.0/24'}
              value={draft[kind]}
              disabled={busy}
              onChange={(event) => {
                setDraft({ ...draft, [kind]: event.target.value })
                setError('')
                setNotice('')
                setRemove('')
              }}
            />
            <div className="er-row">
              <small>
                {domains
                  ? 'По одному домену в строке, без протокола и пути.'
                  : 'По одной подсети в строке. Одиночный IP получит маску /32.'}
              </small>
              <Button size="sm" type="submit" disabled={locked || !draft[kind].trim()}>
                <Plus size={15} />
                Добавить
              </Button>
            </div>
          </form>
        )}
        <h3>
          {label} · {values.length}
        </h3>
        {values.length > 0 && filter(domains ? 'Поиск по доменам' : 'Поиск по подсетям')}
        <div className="er-list">
          {!shown.length && (
            <small>
              {query ? 'Нет совпадений' : domains ? 'Свои домены не добавлены' : 'Подсети не добавлены'}
            </small>
          )}
          {shown.slice(0, limit).map((value) => (
            <div key={value} className="er-row">
              <code>{value}</code>
              {!readonly &&
                (remove === value ? (
                  <div className="er-inline">
                    <Button size="sm" variant="outline" disabled={busy} onClick={() => setRemove('')}>
                      Отмена
                    </Button>
                    <Button
                      size="sm"
                      variant="destructive"
                      aria-label={'Подтвердить удаление ' + value}
                      disabled={locked}
                      onClick={() =>
                        void (domains
                          ? mutate('remove_exit_domain', { domain: value })
                          : mutate('remove_exit_ip', { cidr: value }))
                      }
                    >
                      Удалить
                    </Button>
                  </div>
                ) : (
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={'Удалить ' + value}
                    disabled={locked}
                    onClick={() => {
                      setRemove(value)
                      setNotice('')
                      setError('')
                    }}
                  >
                    <Trash2 size={15} />
                  </Button>
                ))}
            </div>
          ))}
          {more(shown.length)}
        </div>
      </TabsContent>
    )
  }

  function binding(name: string, builtin: boolean, count?: number) {
    const bound = (builtin ? rules?.lists : rules?.catalogs)?.includes(name)
    const title = builtin ? builtins[name as keyof typeof builtins] : name
    const action = (bound ? 'unbind' : 'bind') + (builtin ? '_exit_list' : '_exit_catalog')
    const verb = bound ? 'Отвязать' : 'Привязать'
    return (
      <div key={name} className="er-row">
        <div>
          <b>{title}</b>
          <small>
            {bound ? 'Привязан' : 'Не привязан'}
            {count != null ? ' · доменов ' + count : ''}
          </small>
        </div>
        {!readonly && (
          <Button
            variant={bound ? 'ghost' : 'outline'}
            size="sm"
            aria-label={verb + ' ' + title}
            disabled={locked}
            onClick={() => void mutate(action, builtin ? { list_name: name } : { catalog_name: name })}
          >
            {verb}
          </Button>
        )}
      </div>
    )
  }
  const installed = new Map(catalog.map((item) => [item.name, item.domains_count]))
  const catalogs = [...new Set([...(rules?.catalogs ?? []), ...installed.keys()])].filter(matches)
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
    >
      <DialogContent
        className="er-dialog"
        hideClose={busy}
        onEscapeKeyDown={(event) => {
          if (discard || remove) {
            event.preventDefault()
            setDiscard(false)
            setRemove('')
          }
        }}
      >
        <DialogHeader>
          <DialogTitle>Правила выхода · {rules?.name || exitId}</DialogTitle>
          <DialogDescription>
            {activeNode?.name || exitId} ·{' '}
            {replica
              ? 'На реплике доступен только просмотр.'
              : disabled
                ? 'Только просмотр.'
                : 'Изменения применяются сразу.'}
          </DialogDescription>
        </DialogHeader>
        {discard ? (
          <div className="er-discard">
            <p>Закрыть окно и потерять введённые адреса?</p>
            <div className="er-inline">
              <Button variant="outline" onClick={() => setDiscard(false)}>
                Продолжить
              </Button>
              <Button variant="destructive" onClick={onClose}>
                Закрыть
              </Button>
            </div>
          </div>
        ) : (
          <>
            {error && (
              <div className="er-error" role="alert">
                {error}
              </div>
            )}
            {busy ? (
              <small role="status">Обновляем правила…</small>
            ) : (
              notice && <small role="status">{notice}</small>
            )}
            {loading && !rules ? (
              <Spinner label="Загрузка правил" />
            ) : rules ? (
              <Tabs
                value={tab}
                onValueChange={(value) => {
                  resetView()
                  setTab(value)
                }}
              >
                <TabsList aria-label="Правила выхода">
                  <TabsTrigger value="domains">
                    <Globe size={15} />
                    Домены
                  </TabsTrigger>
                  <TabsTrigger value="ips">
                    <Network size={15} />
                    Подсети
                  </TabsTrigger>
                  <TabsTrigger value="lists">
                    <Library size={15} />
                    Списки
                  </TabsTrigger>
                </TabsList>
                {kinds.map((kind) =>
                  addresses(kind, kind === 'domains' ? rules.custom_domains : rules.ip_ranges),
                )}
                <TabsContent value="lists">
                  <h3>Встроенные списки</h3>
                  <div className="er-list">{Object.keys(builtins).map((name) => binding(name, true))}</div>
                  <h3>Каталоги v2fly · привязано {rules.catalogs.length}</h3>
                  {filter('Найти установленный каталог')}
                  {catalogError && (
                    <div className="er-row">
                      <small role="alert">{catalogError}</small>
                      <Button variant="outline" size="sm" onClick={() => setRetry((n) => n + 1)}>
                        Повторить
                      </Button>
                    </div>
                  )}
                  {fetching ? (
                    <Spinner label="Загрузка каталогов" />
                  ) : (
                    <div className="er-list">
                      {!catalogs.length && !catalogError && (
                        <small>
                          {query
                            ? 'Нет совпадений'
                            : 'Сначала установите нужные каталоги на вкладке «Каталог».'}
                        </small>
                      )}
                      {catalogs.slice(0, limit).map((name) => binding(name, false, installed.get(name)))}
                      {more(catalogs.length)}
                    </div>
                  )}
                </TabsContent>
              </Tabs>
            ) : null}
            <div className="er-footer">
              <Button
                size="sm"
                variant="ghost"
                disabled={loading || busy}
                onClick={() => {
                  resetView()
                  void load()
                  if (tab === 'lists') setRetry((n) => n + 1)
                }}
              >
                <RefreshCw size={14} />
                Обновить
              </Button>
              <Button size="sm" variant="outline" disabled={busy} onClick={close}>
                Закрыть
              </Button>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
