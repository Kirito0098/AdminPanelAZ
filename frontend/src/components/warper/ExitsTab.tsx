import { useState, useCallback, useEffect, useRef, type FormEvent } from 'react'
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Cable,
  CheckCircle2,
  ListFilter,
  Pencil,
  Plus,
  RefreshCw,
  Route,
  Trash2,
} from 'lucide-react'
import { ApiError, getWarperSettingsOptions, warperExitAction } from '@/api/client'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import type { WarperHealthResponse, WarperSettingsOptionsResponse } from '@/types'
import ExitRules from './ExitRules'
import WarperSection from './WarperSection'
import { isWarperDisabled } from './utils'
import './exits.css'

const protocols = {
  vless: 'VLESS / Reality',
  hy2: 'Hysteria2',
  ss: 'Shadowsocks',
  slave: 'WARPERSLAVE',
  wg: 'WireGuard',
  openvpn: 'OpenVPN',
  warp: 'Cloudflare WARP',
}
type Protocol = keyof typeof protocols
type Exit = {
  id: string
  name: string
  enabled: boolean
  protocol: Protocol
  protocol_label: string
  server?: string
  port?: number
  dns_server?: string | null
  dns_transport?: string | null
  mtu?: number | null
  domains_count: number
  ip_ranges_count: number
  lists?: string[]
  catalogs?: string[]
}
type Conflict = {
  type: string
  higher_entry: string
  lower_entry: string
  higher_exit: string
  lower_exit: string
}
type TestResult = { ok: boolean; ip?: string; http_code?: number; latency_ms?: number }
type Props = { health: WarperHealthResponse | null; onUpdated: () => void; disabled?: boolean }
type Payload = Record<string, unknown>
const reserved = new Set(
  'default direct local proxy warp wg slave server-slave dns-in tun-in real-dns fakeip-dns all none'.split(
    ' ',
  ),
)
const sourceHint = {
  vless: 'vless://…',
  hy2: 'hy2://… или hysteria2://…',
  ss: 'ss://…',
  slave: 'ss://…',
  wg: '',
  openvpn: '',
  warp: '',
}
const field = (data: FormData, key: string) => String(data.get(key) ?? '').trim()

function Source({ protocol }: { protocol: Protocol }) {
  const [manual, setManual] = useState(protocol === 'slave')
  const [options, setOptions] = useState<WarperSettingsOptionsResponse | null>(null)
  const [failed, setFailed] = useState(false)
  const file = protocol === 'wg' || protocol === 'openvpn'
  const shadowsocks = protocol === 'ss' || protocol === 'slave'
  useEffect(() => {
    if (!file && protocol !== 'warp') return
    let active = true
    void getWarperSettingsOptions()
      .then((data) => {
        if (active) setOptions(data)
      })
      .catch(() => {
        if (active) setFailed(true)
      })
    return () => {
      active = false
    }
  }, [file, protocol])
  if (file) {
    const wg = protocol === 'wg'
    const paths = wg ? (options?.wg_configs ?? []) : (options?.ovpn_configs ?? []).map((x) => x.path)
    return (
      <>
        <label className="wp-ex-wide">
          Файл на узле
          <select name="source" required defaultValue="">
            <option value="" disabled>
              {failed
                ? 'Не удалось получить список файлов'
                : !options
                  ? 'Загрузка…'
                  : paths.length
                    ? 'Выберите файл'
                    : 'Файлы не найдены'}
            </option>
            {paths.map((path) => (
              <option key={path} value={path}>
                {path}
              </option>
            ))}
          </select>
        </label>
        {options && !paths.length && (
          <p className="wp-ex-wide">
            Поместите файл {wg ? '.conf' : '.ovpn'} в /root или /root/warper на узле и заново откройте форму.
          </p>
        )}
        {!wg && (
          <>
            <label>
              Логин OpenVPN
              <Input autoComplete="off" name="username" />
            </label>
            <label>
              Пароль OpenVPN
              <Input type="password" autoComplete="new-password" name="password" />
            </label>
            <p className="wp-ex-wide">Заполните оба поля, если провайдер требует авторизацию.</p>
          </>
        )}
      </>
    )
  }
  if (protocol === 'warp')
    return (
      <label className="wp-ex-wide">
        Источник ключа WARP
        <select name="source" required defaultValue="">
          <option value="" disabled>
            Выберите источник
          </option>
          <option value="wgcf">Локальный профиль wgcf</option>
          <option value="system">AntiZapret · warp.conf</option>
          <option value="root">/root/wgcf-profile.conf</option>
          {options?.warp_keys
            ?.filter(
              (path) => /^\/root\/(warper\/)?[^/]+\.conf$/.test(path) && path !== '/root/wgcf-profile.conf',
            )
            .map((path) => (
              <option key={path} value={path}>
                {path}
              </option>
            ))}
        </select>
      </label>
    )
  return (
    <>
      {shadowsocks && (
        <label className="wp-ex-wide wp-ex-check">
          <input type="checkbox" checked={manual} onChange={(e) => setManual(e.target.checked)} />
          Указать сервер, порт и ключ вручную
        </label>
      )}
      {manual ? (
        <>
          <label>
            Сервер
            <Input required name="source" autoComplete="off" placeholder="IP или домен" />
          </label>
          <label>
            Порт
            <Input required type="number" min={1} max={65535} name="port" defaultValue={8444} />
          </label>
          <label className="wp-ex-wide">
            Ключ Shadowsocks
            <Input required type="password" name="password" autoComplete="new-password" />
          </label>
        </>
      ) : (
        <label className="wp-ex-wide">
          Ссылка подключения
          <Input
            type="password"
            autoComplete="new-password"
            required
            name="source"
            placeholder={sourceHint[protocol]}
          />
        </label>
      )}
    </>
  )
}

type EditorProps = {
  entry?: Exit
  close: () => void
  save: (payload: Payload) => Promise<void>
  busy: boolean
  disabled: boolean
}
function ExitEditor({ entry, close, save, busy, disabled }: EditorProps) {
  const [replace, setReplace] = useState(!entry)
  const [proto, setProto] = useState<Protocol>(entry?.protocol ?? 'vless')
  const [problem, setProblem] = useState('')
  const layer3 = ['wg', 'warp', 'openvpn'].includes(proto)
  const original = proto === entry?.protocol ? entry : undefined
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || disabled) return
    const data = new FormData(event.currentTarget)
    const id = entry?.id ?? field(data, 'id')
    if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(id) || reserved.has(id))
      return setProblem(
        'Укажите свободный ID до 32 символов. Начните с латинской буквы в нижнем регистре или цифры. Допустимы дефис и подчёркивание.',
      )
    const payload: Payload = { exit_id: id }
    const name = field(data, 'name')
    if (name !== (entry?.name ?? '')) payload.name = name
    if (!entry) payload.disabled = !data.has('enabled')
    if (replace) {
      const source = field(data, 'source')
      const port = field(data, 'port')
      const username = field(data, 'username')
      const password = String(data.get('password') ?? '')
      if (!source) return setProblem('Укажите источник подключения.')
      if (
        (proto === 'vless' && !/^vless:\/\/.+/i.test(source)) ||
        (proto === 'hy2' && !/^(hy2|hysteria2):\/\/.+/i.test(source)) ||
        (['ss', 'slave'].includes(proto) && !port && !/^ss:\/\/.+/i.test(source))
      )
        return setProblem('Проверьте формат ссылки для выбранного протокола.')
      if (port && /[\s/@]/.test(source)) return setProblem('Укажите IP или домен без протокола и порта.')
      if (proto === 'openvpn' && !!username !== !!password)
        return setProblem('Укажите и логин, и пароль OpenVPN.')
      Object.assign(payload, { protocol: proto, source })
      if (port) payload.port = Number(port)
      if (username) payload.username = username
      if (password) payload.password = password
    }
    if (layer3) {
      const dns = field(data, 'dns')
      if ((dns && !/^(?:\d{1,3}\.){3}\d{1,3}$/.test(dns)) || dns.split('.').some((s) => Number(s) > 255))
        return setProblem('Укажите IPv4-адрес DNS-сервера.')
      if (dns !== (original?.dns_server ?? '')) payload.dns = dns
      const transport = field(data, 'dns_transport')
      if (transport !== (original?.dns_transport ?? '')) payload.dns_transport = transport
      const mtu = field(data, 'mtu')
      if (mtu !== String(original?.mtu ?? '')) payload.mtu = mtu ? Number(mtu) : ''
    }
    if (entry && Object.keys(payload).length === 1) return setProblem('Измените хотя бы один параметр.')
    setProblem('')
    try {
      await save(payload)
    } catch (err) {
      setProblem(actionError(err))
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(v) => {
        if (!v && !busy) close()
      }}
    >
      <DialogContent hideClose={busy} className="wp-ex-dialog">
        <DialogHeader>
          <DialogTitle>{entry ? 'Изменить выход · ' + entry.id : 'Новый выход'}</DialogTitle>
          <DialogDescription>
            {entry
              ? 'Ключи и пароли не отображаются. Для изменения параметров текущего подключения повторно вводить их не нужно.'
              : 'После создания добавьте домены и IP-подсети в «Правилах».'}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} autoComplete="off">
          <fieldset disabled={busy || disabled} className="wp-ex-fields">
            {!entry && (
              <label>
                ID выхода
                <Input required name="id" maxLength={32} placeholder="eu-1" autoCapitalize="none" />
              </label>
            )}
            <label className={entry ? 'wp-ex-wide' : ''}>
              Название
              <Input
                name="name"
                defaultValue={entry?.name}
                placeholder="Например, Амстердам"
                maxLength={128}
              />
            </label>
            {entry && (
              <label className="wp-ex-check wp-ex-wide">
                <input
                  type="checkbox"
                  checked={replace}
                  onChange={(e) => {
                    setReplace(e.target.checked)
                    setProto(entry.protocol)
                    setProblem('')
                  }}
                />
                Заменить подключение · {entry.protocol_label}
              </label>
            )}
            {replace && (
              <>
                <label className="wp-ex-wide">
                  Протокол
                  <select
                    value={proto}
                    onChange={(e) => {
                      setProto(e.target.value as Protocol)
                      setProblem('')
                    }}
                  >
                    {Object.entries(protocols).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </label>
                <Source key={proto} protocol={proto} />
              </>
            )}
            {layer3 && (
              <div className="wp-ex-wide wp-ex-l3" key={proto}>
                <label>
                  DNS-сервер
                  <Input name="dns" defaultValue={original?.dns_server ?? ''} placeholder="Авто" />
                </label>
                <label>
                  Транспорт DNS
                  <select name="dns_transport" defaultValue={original?.dns_transport ?? ''}>
                    <option value="">Общий</option>
                    <option value="tcp">TCP</option>
                    <option value="udp">UDP</option>
                  </select>
                </label>
                <label>
                  MTU
                  <Input
                    name="mtu"
                    type="number"
                    min={1280}
                    max={1500}
                    placeholder="1280–1500"
                    defaultValue={original?.mtu ?? ''}
                  />
                </label>
              </div>
            )}
            {!entry && (
              <label className="wp-ex-wide wp-ex-check">
                <input type="checkbox" name="enabled" defaultChecked />
                Включить после создания
              </label>
            )}
          </fieldset>
          {problem && (
            <p role="alert" className="text-sm text-destructive">
              {problem}
            </p>
          )}
          <DialogFooter>
            <Button type="button" disabled={busy} variant="outline" onClick={close}>
              Отменить
            </Button>
            <Button type="submit" disabled={busy || disabled}>
              {busy ? 'Сохранение…' : entry ? 'Сохранить' : 'Создать выход'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
function actionError(err: unknown) {
  if (err instanceof ApiError) {
    if (err.status === 501)
      return 'Узел не поддерживает дополнительные выходы. Проверьте версию агента и обновите WARPER до 1.6.0 или новее.'
    if (err.status === 409) return 'Состояние узла изменилось. Обновите список выходов и повторите действие.'
    if (err.status === 403) return 'Недостаточно прав для этого действия на узле.'
    if ([400, 422].includes(err.status))
      return 'Узел отклонил параметры. Проверьте ID, настройки и источник подключения.'
  }
  return 'Не удалось выполнить действие. Проверьте доступность узла и состояние WARPER.'
}

export default function ExitsTab({ health, onUpdated, disabled }: Props) {
  const { activeNode, activeNodeHa, activeNodeChangedElsewhere } = useNode()
  if (
    !health?.installed ||
    (health.node_id != null && activeNode?.id != null && health.node_id !== activeNode.id)
  )
    return <Spinner label="Проверка узла…" />
  return (
    <ExitList
      key={activeNode?.id ?? health.node_id}
      onUpdated={onUpdated}
      disabled={
        disabled ||
        isWarperDisabled(health) ||
        activeNodeHa?.role === 'replica' ||
        !!activeNodeChangedElsewhere
      }
    />
  )
}

function ExitList({ onUpdated, disabled }: Omit<Props, 'health'>) {
  const { success, error: notifyError } = useNotifications()
  const [items, setItems] = useState<Exit[]>([])
  const [conflicts, setConflicts] = useState<Conflict[] | null>(null)
  const [loadError, setLoadError] = useState('')
  const [loading, setLoading] = useState(true)
  const [action, setAction] = useState('')
  const [editor, setEditor] = useState<Exit | 'new' | null>(null)
  const [rules, setRules] = useState('')
  const [removing, setRemoving] = useState<Exit | null>(null)
  const [test, setTest] = useState<{ id: string; result: TestResult } | null>(null)
  const serial = useRef(0)
  const mounted = useRef(false)
  const reload = useCallback(async () => {
    const n = ++serial.current
    setLoading(true)
    setLoadError('')
    try {
      const list = await warperExitAction<Exit[]>('list_exits')
      if (!mounted.current || n !== serial.current) return
      setItems(list.data)
      setConflicts(null)
      if (list.data.length > 1) {
        const info = await warperExitAction<Conflict[]>('get_exit_conflicts').catch(() => null)
        if (mounted.current && n === serial.current) setConflicts(info?.data ?? null)
      }
    } catch (err) {
      if (mounted.current && n === serial.current) setLoadError(actionError(err))
    } finally {
      if (mounted.current && n === serial.current) setLoading(false)
    }
  }, [])
  useEffect(() => {
    mounted.current = true
    void reload()
    return () => {
      mounted.current = false
    }
  }, [reload])
  const busy = loading || !!action
  const frozen = !!disabled || busy
  async function mutate(method: string, payload: Payload, message: string) {
    if (frozen) return
    setAction(method)
    try {
      await warperExitAction(method, payload)
      if (!mounted.current) return
      setTest(null)
      setEditor(null)
      setRemoving(null)
      success(message)
      await reload()
      if (mounted.current) onUpdated()
    } finally {
      if (mounted.current) setAction('')
    }
  }
  function run(method: string, payload: Payload, message: string) {
    void mutate(method, payload, message).catch((err) => {
      if (mounted.current) notifyError(actionError(err))
    })
  }
  async function check(id: string) {
    if (frozen) return
    setAction('test-' + id)
    setTest(null)
    try {
      const result = await warperExitAction<TestResult>('test_exit', { exit_id: id })
      if (mounted.current) setTest({ id, result: result.data })
    } catch (err) {
      if (mounted.current) notifyError(actionError(err))
    } finally {
      if (mounted.current) setAction('')
    }
  }
  const add = (
    <Button disabled={frozen} onClick={() => setEditor('new')}>
      <Plus size={16} />
      Добавить выход
    </Button>
  )
  const refresh = (
    <Button
      variant="outline"
      disabled={busy}
      onClick={() => {
        setTest(null)
        void reload()
      }}
    >
      <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
      Обновить
    </Button>
  )
  return (
    <WarperSection
      icon={Route}
      title="Дополнительные выходы"
      description="Правила проверяются сверху вниз. Если совпадений нет, используется основной выход."
    >
      <div className="wp-exits">
        {loadError ? (
          <div role="alert" className="wp-groupbar">
            <span>{loadError}</span>
            {refresh}
          </div>
        ) : loading && !items.length ? (
          <Spinner label="Загрузка выходов…" />
        ) : !items.length ? (
          <EmptyState
            icon={Route}
            title="Дополнительных выходов пока нет"
            description="Добавьте выход для отдельных доменов, каталогов или IP-подсетей. Остальной трафик продолжит идти по основному маршруту."
            action={
              <div className="wp-ex-actions">
                {refresh}
                {add}
              </div>
            }
          />
        ) : (
          <>
            <div className="wp-groupbar">
              <span>
                Включено{' '}
                <b>
                  {items.filter((x) => x.enabled).length} из {items.length}
                </b>
              </span>
              <div className="wp-ex-actions">
                {refresh}
                {add}
              </div>
            </div>
            {conflicts?.length ? (
              <details className="wp-ex-conflict">
                <summary>
                  <AlertTriangle size={16} />
                  Пересечения правил · {conflicts.length}
                </summary>
                {conflicts.map((c, i) => (
                  <div key={i}>
                    <p>
                      {c.type.endsWith('_duplicate')
                        ? 'Повторяется правило ' + c.lower_entry
                        : c.lower_entry +
                          (c.type === 'cidr_partial_overlap'
                            ? ' частично перекрывается правилом '
                            : ' перекрывается правилом ') +
                          c.higher_entry}
                    </p>
                    <small>
                      При совпадении сработает «{c.higher_exit}» раньше «{c.lower_exit}».
                    </small>
                  </div>
                ))}
              </details>
            ) : (
              items.length > 1 &&
              !loading && (
                <small>
                  {conflicts
                    ? 'Пересечений активных правил нет.'
                    : 'Не удалось проверить пересечения правил.'}
                </small>
              )
            )}
            {items.map((item, index) => {
              const id = item.id
              const name = item.name || id
              const result = test?.id === id ? test.result : null
              const move = (position: number) =>
                run('move_exit', { exit_id: id, position }, 'Приоритет выхода изменён.')
              const endpoint =
                item.server && !/[\s@/]/.test(item.server)
                  ? item.server + (item.port ? ':' + item.port : '')
                  : ''
              return (
                <article className="wp-ex-row" key={id}>
                  <div className="wp-ex-order">
                    <span>{index + 1}</span>
                    <button
                      aria-label={'Выше · ' + name}
                      title="Повысить приоритет"
                      disabled={frozen || !index}
                      onClick={() => move(index)}
                    >
                      <ArrowUp size={15} />
                    </button>
                    <button
                      aria-label={'Ниже · ' + name}
                      title="Понизить приоритет"
                      disabled={frozen || index === items.length - 1}
                      onClick={() => move(index + 2)}
                    >
                      <ArrowDown size={15} />
                    </button>
                  </div>
                  <div className="wp-ex-main">
                    <div className="wp-ex-name">
                      <b>{name}</b>
                      {id !== name && <code>{id}</code>}
                    </div>
                    <small>
                      {[item.protocol_label || protocols[item.protocol], endpoint]
                        .filter(Boolean)
                        .join(' · ')}
                    </small>
                  </div>
                  <div className="wp-ex-count">
                    <span>
                      Домены <b>{item.domains_count}</b>
                    </span>
                    <span>
                      Подсети <b>{item.ip_ranges_count}</b>
                    </span>
                  </div>
                  <div className="wp-ex-toggle">
                    <small>{item.enabled ? 'Включён' : 'Выключен'}</small>
                    <Switch
                      checked={item.enabled}
                      aria-label={'Включить выход · ' + name}
                      disabled={frozen}
                      onCheckedChange={(v) =>
                        run(
                          v ? 'enable_exit' : 'disable_exit',
                          { exit_id: id },
                          v ? 'Выход включён.' : 'Выход выключен.',
                        )
                      }
                    />
                  </div>
                  <div className="wp-ex-actions wp-ex-controls">
                    <Button size="sm" variant="outline" disabled={busy} onClick={() => setRules(id)}>
                      <ListFilter size={15} />
                      Правила
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={frozen}
                      title="Проверить подключение через api.ipify.org"
                      onClick={() => void check(id)}
                    >
                      <Cable size={15} />
                      {action === 'test-' + id ? 'Проверяем…' : 'Проверить'}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      title="Изменить"
                      aria-label={'Изменить выход · ' + name}
                      disabled={frozen}
                      onClick={() => setEditor(item)}
                    >
                      <Pencil size={15} />
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-destructive"
                      title="Удалить"
                      aria-label={'Удалить выход · ' + name}
                      disabled={frozen}
                      onClick={() => setRemoving(item)}
                    >
                      <Trash2 size={15} />
                    </Button>
                  </div>
                  {result && (
                    <div role="status" className="wp-ex-result" data-ok={result.ok}>
                      {result.ok ? <CheckCircle2 size={16} /> : <AlertTriangle size={16} />}
                      {[
                        result.ok ? 'Выход доступен' : 'Подключиться не удалось',
                        result.ip,
                        result.http_code ? 'HTTP ' + result.http_code : '',
                        result.latency_ms != null ? result.latency_ms + ' мс' : '',
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </div>
                  )}
                </article>
              )
            })}
          </>
        )}
        {editor && (
          <ExitEditor
            entry={editor === 'new' ? undefined : editor}
            close={() => setEditor(null)}
            busy={!!action}
            disabled={!!disabled}
            save={(p) =>
              mutate(
                editor === 'new' ? 'add_exit' : 'update_exit',
                p,
                editor === 'new' ? 'Выход создан.' : 'Выход обновлён.',
              )
            }
          />
        )}
        {rules && (
          <ExitRules exitId={rules} disabled={!!disabled} onUpdated={reload} onClose={() => setRules('')} />
        )}
        {removing && (
          <Dialog
            open
            onOpenChange={(v) => {
              if (!v && !busy) setRemoving(null)
            }}
          >
            <DialogContent className="wp-ex-dialog" hideClose={busy}>
              <DialogHeader>
                <DialogTitle>Удалить выход «{removing.name || removing.id}»?</DialogTitle>
                <DialogDescription>
                  Трафик перейдёт к следующему подходящему правилу или основному выходу. Параметры подключения
                  будут удалены.
                </DialogDescription>
              </DialogHeader>
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  run(
                    'remove_exit',
                    { exit_id: removing.id, keep_files: new FormData(e.currentTarget).has('keep') },
                    'Выход удалён.',
                  )
                }}
              >
                <label className="wp-ex-check">
                  <input name="keep" type="checkbox" defaultChecked />
                  Оставить файлы доменов и подсетей на узле
                </label>
                <DialogFooter>
                  <Button type="button" disabled={busy} variant="outline" onClick={() => setRemoving(null)}>
                    Отменить
                  </Button>
                  <Button disabled={frozen} type="submit" variant="destructive">
                    Удалить выход
                  </Button>
                </DialogFooter>
              </form>
            </DialogContent>
          </Dialog>
        )}
      </div>
    </WarperSection>
  )
}
