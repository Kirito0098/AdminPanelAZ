import { useEffect, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import {
  BookOpen,
  ChevronDown,
  ChevronRight,
  Search,
  Star,
  ShieldCheck,
  Server,
  SlidersHorizontal,
  Activity,
  X,
  ArrowLeft,
  Info,
  Layers,
} from 'lucide-react'
import { Dialog, DialogContent, DialogTitle, DialogDescription } from '@/components/ui/dialog'
import { useNode } from '@/context/NodeContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useAuth } from '@/context/AuthContext'

import {
  LifeBuoy,
  HardDrive,
  Power,
  RefreshCw,
  Database,
  Settings2,
  Bell,
  Globe,
  FolderDown,
} from 'lucide-react'
import type { RefObject } from 'react'
import type { LucideIcon } from 'lucide-react'
import type { SettingsNavGroup, SettingsSection } from './SettingsNav'
import type { getSectionMeta } from './settingsLabels'
import '@/styles/settings-desk.css'
type Groups = SettingsNavGroup[]
type SearchProps = { term: string; set: (term: string) => void }
type NodeContext = ReturnType<typeof useNode>
const targets: Record<string, SettingsSection> = {
  protection: 'security',
  activity: 'security',
  integrations: 'security',
  secrets: 'security',
  storage: 'maintenance',
  services: 'maintenance',
  reboot: 'maintenance',
  nodeBackup: 'backup',
  apps: 'config_delivery',
  public: 'config_delivery',
  routes: 'config_delivery',
}
const aliases: Record<string, string> = {
  panel_notify: 'monitoring',
  panel_ops: 'updates',
  config_delivery: 'apps',
}
const readPart = (section: SettingsSection, search: string) => {
  const part = new URLSearchParams(search).get('part')
  return part && Object.prototype.hasOwnProperty.call(targets, part) && targets[part] === section
    ? part
    : section
}
const url = (id: string) => '/settings/' + (targets[id] ? targets[id] + '?part=' + id : id)
const available = (groups: Groups, id: string) =>
  groups
    .flatMap((g) => g.items)
    .find(
      (x) =>
        x.id === (targets[id] || id) && !('appsOnly' in x && x.appsOnly && ['routes', 'public'].includes(id)),
    )
const normalize = (s: string) => s.toLowerCase().replace(/ё/g, 'е').trim()
const specs: [string, string, LucideIcon, [string, string, string, string, LucideIcon?][]][] = [
  [
    'Панель',
    'Аккаунт и доступ',
    ShieldCheck,
    [
      [
        'personal',
        'Мой профиль',
        'Тема, часовой пояс, вход и личные сводки',
        '2fa totp passkey пароль telegram noc',
      ],
      ['users', 'Пользователи', 'Учётные записи, роли и права', 'администраторы логин'],
      [
        'apps',
        'Выдача VPN-профилей',
        'Приложения портала и ссылки для абонентов',
        'ссылки на приложения vpn openvpn wireguard awg выдача профилей vpn-профили',
        Layers,
      ],
      [
        'security',
        'Безопасность',
        'Доступ по IP, сессии и блокировки',
        'защита входа бан аудит webhook ротация секретов',
      ],
      ['vpn_network', 'Домен и HTTPS', 'Сертификат, DuckDNS и Cloudflare', 'ssl tls nginx адрес сайта'],
      ['modules', 'Функции панели', 'Модули и сценарии нагрузки', 'разделы отключить функции'],
    ],
  ],
  [
    'Панель',
    'Управление и контроль',
    Activity,
    [
      [
        'monitoring',
        'Уведомления',
        'Пороги, правила и получатели',
        'нагрузка cpu ram колокольчик лента подписки',
        Bell,
      ],
      [
        'storage',
        'Хранение данных',
        'Очистка журналов, метрик и база GeoIP',
        'срок хранение страны трафик',
        Database,
      ],
      [
        'backup',
        'Резервные копии',
        'Архивы панели, восстановление и расписание',
        'бэкап бекап backup telegram',
        HardDrive,
      ],
      [
        'updates',
        'Обслуживание',
        'Обновление, перезапуск и пересборка',
        'версия релиз сборка интерфейс github',
        Settings2,
      ],
      ['tests', 'Диагностика', 'Проверка работы и настройка сервера', 'тесты runbook nginx'],
    ],
  ],
  [
    'Узел',
    'VPN',
    Server,
    [
      [
        'routes',
        'Файлы маршрутов',
        'Скачать файлы для роутеров',
        'скачать keenetic mikrotik tp-link',
        FolderDown,
      ],
      [
        'maintenance',
        'Обслуживание VPN',
        'Полное обновление и профили клиентов',
        'пересоздать openvpn',
        RefreshCw,
      ],
      ['services', 'Службы', 'Перезапуск службы VPN', 'openvpn wireguard awg', Activity],
    ],
  ],
  [
    'Узел',
    'Данные и сервер',
    HardDrive,
    [
      [
        'nodeBackup',
        'Резервные копии',
        'Данные узла и архив AntiZapret',
        'бэкап бекап backup awg маршруты',
        HardDrive,
      ],
      ['reboot', 'Управление сервером', 'Перезагрузка ОС и отложенные операции', 'отмена reboot', Power],
    ],
  ],
]
function useDeliveryGroups(groups: Groups) {
  const { isEnabled } = useFeatureModules()
  return isEnabled('openvpn')
    ? groups
    : groups.map((g) => ({
        ...g,
        items: g.items.map((item) => (item.id === 'config_delivery' ? { ...item, appsOnly: true } : item)),
      }))
}
function organize(groups: Groups, term: string, area: string) {
  const rows = specs
    .map(([scope, label, Icon, entries]) => {
      const items = entries
        .map(([key, title, description, keywords, icon]) => {
          const ids =
            key === 'updates'
              ? ['updates', 'panel_ops']
              : key === 'monitoring'
                ? ['monitoring', 'panel_notify']
                : [key]
          const id = ids.find((k) => available(groups, k))
          if (!id) return null
          const original = available(groups, id)!
          if (id === 'panel_notify') description = 'Получатели уведомлений в панели'
          if (id === 'panel_ops') description = 'Перезапуск и пересборка панели'
          if (id === 'updates' && !available(groups, 'panel_ops'))
            description = 'Проверка и установка обновлений'
          if (id === 'monitoring' && !available(groups, 'panel_notify'))
            description = 'Пороги нагрузки и правила'
          return { ...original, id, label: title, description, keywords, icon: icon || original.icon }
        })
        .filter((x) => x !== null)
      return { scope, label: area === 'both' ? scope + ' · ' + label : label, Icon, items }
    })
    .filter((g) => area === 'both' || g.scope === (area === 'node' ? 'Узел' : 'Панель'))
  if (term.trim() || area === 'both') {
    const extras: [string, string, string, LucideIcon][] = [
      ['activity', 'Сессии и блокировки', 'Входы, устройства и заблокированные адреса', ShieldCheck],
      ['protection', 'Защита от сканирования', 'Лимиты и сроки блокировки', ShieldCheck],
      ['integrations', 'Интеграции', 'Вебхук, Syslog и журнал аудита', Globe],
      ['secrets', 'Замена секретов', 'Ротация ключей и токена', Settings2],
      ['public', 'Публичное скачивание', 'Разрешение на скачивание маршрутов без входа', Globe],
      ['support', 'Поддержка проекта', 'Обратная связь и GitHub', LifeBuoy],
    ]
    rows.push({
      scope: 'Панель',
      label: 'Связанные разделы',
      Icon: BookOpen,
      items: extras
        .filter(([id]) => available(groups, id))
        .map(([id, label, description, icon]) => ({
          id,
          label,
          description,
          icon,
          keywords: id === 'support' ? 'справка помощь донат cloudtips telegram fider автор ошибка идея' : '',
        })),
    })
  }
  const words = normalize(term).split(/\s+/)
  return rows
    .map((g) => ({
      ...g,
      items: g.items.filter((x) =>
        words.every((w) => normalize([g.label, x.label, x.description, x.keywords].join(' ')).includes(w)),
      ),
    }))
    .filter((g) => g.items.length)
}
function NodeLabel({ node, ha }: { node: NodeContext['activeNode']; ha: NodeContext['activeNodeHa'] }) {
  const scope = ha ? (/^HA\b/i.test(ha.group_name) ? ha.group_name : 'HA · ' + ha.group_name) : node?.name
  return (
    <span className="sh-scope">
      <Layers size={14} />
      {scope || 'Узел не выбран'}
      {ha && ' · ' + (ha.role === 'primary' ? 'основной узел' : 'реплика') + ' «' + node?.name + '»'}
    </span>
  )
}

function SearchBox({
  term,
  set,
  root,
  shortcut = false,
}: SearchProps & { root: RefObject<HTMLElement>; shortcut?: boolean }) {
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (!shortcut) return
    function key(e: KeyboardEvent) {
      if (
        e.key === '/' &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey &&
        e.target instanceof Element &&
        !e.target.closest('input,textarea,[contenteditable=true]') &&
        !document.querySelector('[role=dialog],dialog[open]')
      ) {
        e.preventDefault()
        ref.current?.focus()
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [shortcut])
  return (
    <div className="sh-search">
      <Search size={16} />
      <input
        ref={ref}
        aria-label="Поиск раздела настроек"
        placeholder="Поиск по настройкам"
        value={term}
        onChange={(e) => set(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && term) {
            e.stopPropagation()
            set('')
          }
          if (e.key === 'Enter' || e.key === 'ArrowDown') {
            e.preventDefault()
            const link = root.current?.querySelector<HTMLAnchorElement>('a[data-setting]')
            if (e.key === 'Enter') link?.click()
            else link?.focus()
          }
        }}
      />
      {term ? (
        <button
          aria-label="Очистить поиск"
          onClick={() => {
            set('')
            ref.current?.focus()
          }}
        >
          <X size={15} />
        </button>
      ) : (
        shortcut && <kbd>/</kbd>
      )}
    </div>
  )
}
function Empty({ clear }: { clear: () => void }) {
  return (
    <div className="sh-empty">
      <Search size={22} />
      Разделы не найдены<button onClick={clear}>Сбросить поиск</button>
    </div>
  )
}
function Documentation({ href }: { href?: string }) {
  return href ? (
    <a className="sh-doc" href={href} target="_blank" rel="noreferrer">
      <BookOpen size={15} />
      Инструкция
    </a>
  ) : null
}
function SettingsPicker({
  groups: rawGroups,
  close,
  current,
}: {
  groups: Groups
  close: () => void
  current: string
}) {
  const groups = useDeliveryGroups(rawGroups)
  const [term, set] = useState(''),
    root = useRef<HTMLElement>(null)
  const view = organize(groups, term, 'both')
  return (
    <Dialog
      open
      onOpenChange={(v) => {
        if (!v) close()
      }}
    >
      <DialogContent className="sh-picker">
        <DialogTitle>Перейти в раздел</DialogTitle>
        <DialogDescription className="sr-only">Доступные настройки панели</DialogDescription>
        <SearchBox term={term} set={set} root={root} />
        <nav ref={root}>
          {view.map((g) => (
            <div key={g.label}>
              <h3>{g.label}</h3>
              {g.items.map(({ id, icon: Icon, label }) => (
                <Link
                  key={id}
                  data-setting
                  to={url(id)}
                  aria-current={current === id ? 'page' : undefined}
                  onClick={close}
                >
                  <Icon size={16} />
                  {label}
                  <ChevronRight size={14} />
                </Link>
              ))}
            </div>
          ))}
          {!view.length && <Empty clear={() => set('')} />}
        </nav>
      </DialogContent>
    </Dialog>
  )
}
export function SettingsTitle({
  groups: rawGroups,
  section,
  meta,
}: {
  groups: Groups
  section: SettingsSection
  meta: ReturnType<typeof getSectionMeta>
}) {
  const raw = readPart(section, useLocation().search)
  const { isEnabled } = useFeatureModules()
  const part =
    section === 'config_delivery' && (!isEnabled('openvpn') || raw === 'config_delivery') ? 'apps' : raw
  const groups = useDeliveryGroups(rawGroups)
  const [open, show] = useState(false)
  const { activeNode, activeNodeHa: ha } = useNode()
  const { user: account } = useAuth()
  const node = ['routes', 'config_delivery', 'maintenance', 'services', 'nodeBackup', 'reboot'].includes(part)
  const view = organize(groups, '', 'both')
  const selected = part
  const item = view.flatMap((g) => g.items).find((x) => x.id === selected || x.id === aliases[selected])
  const tabs =
    [
      [
        ['monitoring', 'Пороги и правила'],
        ['panel_notify', 'Получатели в панели'],
      ],
      [
        ['updates', 'Обновление'],
        ['panel_ops', 'Перезапуск и пересборка'],
      ],
      [
        ['security', 'Доступ по IP'],
        ['protection', 'Защита'],
        ['activity', 'Сессии и блокировки'],
        ['integrations', 'Интеграции'],
        ['secrets', 'Секреты'],
      ],
      [
        ['routes', 'Файлы маршрутов'],
        ['apps', 'Приложения портала'],
        ['public', 'Публичный доступ'],
      ],
      [
        ['backup', 'Копии панели'],
        ['nodeBackup', 'Данные узла'],
      ],
      [
        ['maintenance', 'Обслуживание VPN'],
        ['services', 'Службы'],
        ['reboot', 'Управление сервером'],
      ],
    ]
      .find((entries) => entries.some(([id]) => id === part))
      ?.filter(([id]) => available(groups, id)) || []
  const desc: Record<string, string> = {
    support: 'Помощь с панелью, обратная связь и участие в проекте.',
    tests: 'Проверка работы панели и настройки её сервера.',
    storage: 'Сроки хранения действуют на всю панель.',
    services: 'Перезапуск затронет подключения к выбранному узлу.',
    reboot: 'Выберите один VPN-сервер. Перезагрузка затронет только его.',
    maintenance: 'Операции выполняются на активном VPN-узле.',
    nodeBackup: 'Архив панели обязателен. Выберите, какие данные узла добавить.',
    backup: 'Архивы панели, восстановление и общее расписание.',
    public: 'Разрешение действует на всю панель. При скачивании файл берётся с активного VPN-узла.',
    routes: 'Источник файла зависит от активного VPN-узла.',
    apps: 'Ссылки на приложения общие для портала.',
  }
  const save: Record<string, string> = {
    updates:
      'После подтверждения панель создаст копию, установит версию и перезапустит службу. Узлы VPN обновляются отдельно.',
    panel_ops:
      'Запускайте одну операцию за раз. Обе команды перезапускают только панель, версия кода сохраняется.',
    backup: 'Расписание применяется после сохранения.',
    nodeBackup: 'Полная копия AntiZapret относится к выбранному VPN-узлу.',
    storage:
      'Сроки хранения и интервал проверки применяются после сохранения.',
    services: 'Служба перезапустится после подтверждения.',
    reboot: 'После подтверждения перезагрузку можно отменить до запуска.',
    maintenance: 'Операции запускаются после подтверждения.',
    public: 'Изменение применяется сразу.',
    apps: 'Изменения применяются по кнопке сохранения.',
    routes: 'Скачивание не меняет настройки.',
    tests: 'Проверка запускается сразу. Изменения сервера применяются отдельной кнопкой.',
  }
  return (
    <header className="sh-title">
      <div className="sh-crumb">
        <Link to={node ? '/settings?scope=node' : '/settings'}>
          <ArrowLeft size={15} />
          Все настройки
        </Link>
        <ChevronRight size={13} />
        <button aria-haspopup="dialog" title="Перейти в другой раздел" onClick={() => show(true)}>
          {section === 'support' ? 'Справка' : node ? 'Узел' : 'Панель'}
          <ChevronDown size={14} />
        </button>
      </div>
      <div className="sh-top">
        <h1>
          {section === 'users'
            ? 'Пользователи панели'
            : section === 'security'
              ? 'Безопасность'
              : ['maintenance', 'services', 'reboot'].includes(part)
                ? 'Обслуживание VPN'
                : section === 'config_delivery'
                  ? 'Выдача VPN-профилей'
                  : item?.label || meta.title}
        </h1>
        {node && <NodeLabel node={activeNode} ha={ha} />}
        <Documentation href={meta.docsHref} />
      </div>
      {section === 'personal' ? (
        <p>
          {account?.username} · {account?.role === 'admin' ? 'Администратор' : 'Пользователь'}
        </p>
      ) : (
        !['maintenance', 'services', 'reboot'].includes(part) &&
        section !== 'config_delivery' &&
        section !== 'users' &&
        section !== 'security' &&
        part !== 'public' && (
          <p>
            {['monitoring', 'panel_notify'].includes(section)
              ? 'Пороги нагрузки, правила и получатели уведомлений'
              : desc[part] || meta.description}
          </p>
        )
      )}
      {section !== 'config_delivery' &&
        !['maintenance', 'services', 'reboot'].includes(part) &&
        section !== 'support' &&
        section !== 'personal' &&
        section !== 'users' &&
        section !== 'security' &&
        part !== 'public' && (
          <details key={part}>
            <summary>
              <Info size={14} />
              Как применяются изменения
              <ChevronDown size={14} />
            </summary>
            <p>{save[part] || meta.saveModeHint}</p>
            {!save[part] && meta.hint && <p>{meta.hint}</p>}
          </details>
        )}
      {tabs.length > 1 && (
        <nav className={section === 'security' ? 'sh-sub sc-nav' : 'sh-sub'}>
          {tabs.map(([id, label]) => (
            <Link key={id} to={url(id)} aria-current={part === id ? 'page' : undefined}>
              {label}
            </Link>
          ))}
        </nav>
      )}
      {open && <SettingsPicker groups={groups} current={selected} close={() => show(false)} />}
    </header>
  )
}

export function SettingsDesk({
  groups: rawGroups,
  docs,
  admin,
}: {
  groups: Groups
  docs?: string
  admin: boolean
}) {
  const [term, set] = useState('')
  const groups = useDeliveryGroups(rawGroups)
  const { user } = useAuth()
  const key = 'relay:settings:pins:v1:' + (window.__PANEL_ACCESS_PATH__ || '/') + ':' + user?.id
  const [pins, change] = useState<string[]>(() => {
    try {
      const data = JSON.parse(localStorage.getItem(key) || '[]')
      return Array.isArray(data) ? data.filter((id) => typeof id === 'string') : []
    } catch {
      return []
    }
  })
  const [temporary, warn] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const query = useLocation().search
  const hasNode = organize(groups, '', 'node').length > 0
  const area = hasNode && new URLSearchParams(query).get('scope') === 'node' ? 'node' : 'panel'
  const view = organize(groups, term, term.trim() ? 'both' : area),
    all = organize(groups, '', area).flatMap((g) => g.items)
  const { activeNode, activeNodeHa } = useNode()
  const choices = [
    ...all,
    ...(area === 'panel'
      ? organize(groups, '', 'both').find((g) => g.label === 'Связанные разделы')?.items || []
      : []),
  ]
  const pinned = [
    ...new Set(
      pins
        .map((id) => choices.find((x) => x.id === id) || choices.find((x) => x.id === aliases[id]))
        .filter((x) => x !== undefined),
    ),
  ]
  function toggle(id: string) {
    const next =
      pins.includes(id) || pinned.some((x) => x.id === id)
        ? pins.filter((k) => k !== id && aliases[k] !== id)
        : [...pins, id]
    change(next)
    try {
      localStorage.setItem(key, JSON.stringify(next))
      warn(false)
    } catch {
      warn(true)
    }
  }
  return (
    <div className="sh-hub">
      <div className="sh-top">
        <h1>{admin ? 'Настройки' : 'Мой профиль'}</h1>
        {(all.length > 1 || admin) && <SearchBox term={term} set={set} root={root} shortcut />}
        <Documentation href={docs} />
      </div>
      {admin && (
        <div className="sh-area">
          <nav aria-label="Область настроек">
            <Link onClick={() => set('')} to="/settings" aria-current={area === 'panel' ? 'page' : undefined}>
              <SlidersHorizontal size={16} />
              Панель
            </Link>
            {hasNode && (
              <Link
                onClick={() => set('')}
                to="/settings?scope=node"
                aria-current={area === 'node' ? 'page' : undefined}
              >
                <Server size={16} />
                Узел
              </Link>
            )}
          </nav>
          {area === 'node' && <NodeLabel node={activeNode} ha={activeNodeHa} />}
          {available(groups, 'support') && (
            <Link className="sh-help" to={url('support')}>
              <LifeBuoy size={15} />
              Поддержка проекта
            </Link>
          )}
        </div>
      )}
      {!!pinned.length && !term && (
        <div className="sh-pins">
          <Star size={15} />
          {pinned.map((x) => (
            <Link key={x.id} to={url(x.id)}>
              {x.label}
            </Link>
          ))}
        </div>
      )}
      {temporary && <small>Избранное доступно до перезагрузки страницы.</small>}
      <div className="sh-grid" ref={root}>
        {view.map(({ label, Icon, items }) => (
          <section key={label}>
            <h2>
              <Icon size={18} />
              {label}
            </h2>
            {items.map(({ id, label, description, icon: Item }) => {
              const saved = pins.includes(id) || pinned.some((x) => x.id === id)
              const action = (saved ? 'Убрать из избранного · ' : 'В избранное · ') + label
              return (
                <div className="sh-row" key={id}>
                  <Link data-setting={id} to={url(id)}>
                    <Item size={17} />
                    <span>
                      <b>{label}</b>
                      <small>{description}</small>
                    </span>
                  </Link>
                  {all.length > 1 && (
                    <button
                      title={action}
                      aria-label={action}
                      aria-pressed={saved}
                      onClick={() => toggle(id)}
                    >
                      <Star size={15} />
                    </button>
                  )}
                </div>
              )
            })}
          </section>
        ))}
        {!view.length && <Empty clear={() => set('')} />}
      </div>
    </div>
  )
}
