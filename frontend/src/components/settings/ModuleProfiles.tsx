import { useEffect, useMemo, useState } from 'react'
import { Bookmark, Building2, ChevronRight, House, Leaf, Undo2 } from 'lucide-react'
import { previewScenarioPreset } from '@/api/client'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog'
import { useAuth } from '@/context/AuthContext'
import { useNotifications } from '@/context/NotificationContext'
import type { FeatureToggleItem, ScenarioPresetItem, ScenarioPresetPreview } from '@/types'

type Values = Record<string, boolean>
export type ModuleEntry = { title: string; values: Values; at: string; after?: Values }
type View = 'profiles' | 'compare' | 'saveSet' | 'history'
type Props = {
  view: View | null
  close: () => void
  presets: ScenarioPresetItem[]
  items: FeatureToggleItem[]
  draft: Values
  apply: (key: string) => void
  restore: (values: Values) => void
  history: ModuleEntry[]
}
const headings = {
  profiles: ['Сценарии нагрузки', 'Выберите набор для сравнения с сохранёнными настройками.'],
  compare: ['Сравнение сценариев', 'Сравните состав и выберите сценарий для предварительного просмотра.'],
  saveSet: [
    'Сохранить свой сценарий',
    'Текущий выбор функций, включая черновик, сохранится в этом браузере для вашей учётной записи.',
  ],
  history: [
    'История изменений',
    'История этой вкладки. Возврат меняет только переключатели. Ограничения сценария и срок хранения остаются прежними.',
  ],
}
const descriptions: Record<string, string> = {
  panel_only: 'Отдельный сервер панели. Минимум фоновых задач.',
  home: 'Для семьи и личного VPN. Опрос узлов и мониторинг.',
  commercial: 'Для работы с абонентами, лимитами и порталом.',
}
const mainKeys = [
  'user_provisioning',
  'client_portal',
  'traffic_sync',
  'resource_monitor',
  'telegram',
  'alert_rules',
  'node_health',
  'openvpn',
  'access_expiry',
]
const cleanLabel = (text: string) => text.replace(/^[^а-яёa-z0-9]+/i, '')

function readSets(key: string): ModuleEntry[] {
  const stored: unknown = JSON.parse(localStorage.getItem(key) ?? '[]')
  if (
    !Array.isArray(stored) ||
    !stored.every(
      (x) =>
        x &&
        typeof x.title === 'string' &&
        typeof x.at === 'string' &&
        x.values &&
        typeof x.values === 'object' &&
        Object.values(x.values).every((v) => typeof v === 'boolean'),
    )
  )
    throw Error('Invalid module sets')
  return stored
}

type PreviewCache = Map<string, Promise<ScenarioPresetPreview>>

export default function ModuleProfiles(props: Props) {
  // При сохранении или обновлении панели родитель заново получает список сценариев.
  const previews = useMemo(() => {
    const cache: PreviewCache = new Map()
    return () =>
      Promise.allSettled(
        props.presets.map((p) => {
          let task = cache.get(p.key)
          if (!task) {
            task = previewScenarioPreset(p.key).catch((err) => {
              cache.delete(p.key)
              throw err
            })
            cache.set(p.key, task)
          }
          return task
        }),
      )
  }, [props.presets])
  return props.view ? <ProfileDialog {...props} previews={previews} key={props.view} view={props.view} /> : null
}

function ProfileDialog({
  view,
  close,
  presets,
  items,
  draft,
  apply,
  restore,
  history,
  previews,
}: Props & { view: View; previews: () => Promise<PromiseSettledResult<ScenarioPresetPreview>[]> }) {
  const { user } = useAuth()
  const { success, error } = useNotifications()
  const scope = 'relay:modules:sets:v1:' + (window.__PANEL_ACCESS_PATH__ || '/') + ':' + user?.id
  const [custom] = useState(() => {
    try {
      return readSets(scope)
    } catch {
      return null
    }
  })
  const [name, setName] = useState('')
  const [target, setTarget] = useState<ModuleEntry | null>(null)
  const [compare, setCompare] = useState(view === 'compare')
  const [all, setAll] = useState(false)
  const [plans, setPlans] = useState<ScenarioPresetPreview[] | null>(null)
  const [attempt, retry] = useState(0)
  useEffect(() => {
    if (!compare && view !== 'profiles') return
    setPlans(null)
    let active = true
    void previews().then((results) => {
      if (active) setPlans(results.flatMap((result) => (result.status === 'fulfilled' ? [result.value] : [])))
    })
    return () => {
      active = false
    }
  }, [previews, compare, attempt, view])
  const title = name.trim()
  const duplicate = [...(custom ?? []).map((x) => x.title), ...presets.map((x) => cleanLabel(x.label))].some(
    (x) => x.toLowerCase() === title.toLowerCase(),
  )
  function save() {
    if (!title || duplicate || !user) return
    try {
      const latest = readSets(scope)
      if (latest.some((x) => x.title.toLowerCase() === title.toLowerCase())) {
        error('Выберите другое название.')
        return
      }
      localStorage.setItem(scope, JSON.stringify([{ title, at: new Date().toISOString(), values: draft }, ...latest]))
    } catch {
      error('Не удалось сохранить набор в браузере.')
      return
    }
    close()
    success('Набор сохранён. Откройте «Выбрать сценарий», чтобы его применить.')
  }
  function pick(key: string) {
    close()
    apply(key)
  }
  const changed = target
    ? items.filter((x) => typeof target.values[x.key] === 'boolean' && target.values[x.key] !== draft[x.key])
    : []
  const locked = changed.filter(
    (x) => x.locked && !target?.values[x.key] && !['openvpn', 'wireguard', 'amneziawg', 'awg2'].includes(x.key),
  )
  const [heading, description] = target
    ? ['Проверить набор', 'Изменения попадут в черновик. Для применения их нужно будет сохранить.']
    : headings[compare ? 'compare' : view]
  return (
    <Dialog
      open
      onOpenChange={(v) => {
        if (!v) close()
      }}
    >
      <DialogContent className={'fm-dialog max-h-[90dvh] overflow-y-auto ' + (compare ? 'fm-wide' : '')}>
        <DialogHeader className="pr-7">
          <DialogTitle>{heading}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {target ? (
          <div className="fm-scroll">
            <b>{target.title}</b>
            {items.some((x) => x.enabled !== draft[x.key]) && <p role="alert">Текущий черновик будет заменён.</p>}
            {locked.length > 0 && (
              <p role="alert">
                Сначала снимите ограничения сценария для функций «{locked.map((x) => x.label).join('», «')}».
              </p>
            )}
            {!changed.length && <small>Выбор функций уже совпадает.</small>}
            {changed.map((x) => (
              <div key={x.key}>
                {target.values[x.key] ? 'Включить' : 'Выключить'} · {x.label}
              </div>
            ))}
          </div>
        ) : view === 'saveSet' ? (
          <label>
            Название сценария
            <input
              className="fm-input"
              maxLength={45}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Например, Основной сервер"
            />
            {duplicate && <small>Выберите другое название.</small>}
          </label>
        ) : view === 'history' ? (
          <div className="fm-scroll">
            {!history.length && <small>Изменений пока нет.</small>}
            {history.map((entry, i) => (
              <div className="fm-log" key={i}>
                <b>{entry.title}</b>
                <small>
                  {entry.at.includes('T') ? new Date(entry.at).toLocaleString('ru-RU') : entry.at} · {user?.username}
                </small>
                {entry.after &&
                  items
                    .filter((x) => entry.values[x.key] !== entry.after?.[x.key])
                    .map((x) => (
                      <small key={x.key}>
                        {entry.after?.[x.key] ? 'Включено' : 'Отключено'} · {x.label}
                      </small>
                    ))}
                {entry.after && items.some((x) => entry.values[x.key] !== entry.after?.[x.key]) ? (
                  <button className="fm-link" onClick={() => setTarget(entry)}>
                    <Undo2 size={14} />
                    Вернуть прежние настройки
                  </button>
                ) : (
                  <small>Переключатели не изменились.</small>
                )}
              </div>
            ))}
          </div>
        ) : compare ? (
          presets.length ? (
            <>
              <div className="fm-matrix">
                <div>
                  <b>Функция</b>
                  {presets.map((p) => (
                    <button key={p.key} aria-label={cleanLabel(p.label)} onClick={() => pick(p.key)}>
                      <span>{cleanLabel(p.label)}</span>
                      <b>{p.key === 'home' ? 'Дом' : p.key === 'panel_only' ? 'Панель' : 'Бизнес'}</b>
                    </button>
                  ))}
                </div>
                {items
                  .filter((x) => all || mainKeys.includes(x.key))
                  .map((x) => (
                    <div key={x.key}>
                      <span>{x.label}</span>
                      {presets.map((preset) => {
                        const p = plans?.find((x) => x.preset === preset.key)
                        if (!p) return <span key={preset.key}>{plans ? 'Нет данных' : '…'}</span>
                        const locked = p.required_keys?.includes(x.key)
                        const value =
                          locked ||
                          p.will_enable_keys.includes(x.key) ||
                          (!p.will_disable_keys.includes(x.key) && x.enabled)
                        return (
                          <span data-on={value} key={p.preset}>
                            {locked ? 'Обяз.' : value ? 'Вкл.' : 'Выкл.'}
                          </span>
                        )
                      })}
                    </div>
                  ))}
              </div>
              <small>
                Показано состояние после применения к сохранённым настройкам. Обязательные функции защищены от
                отключения. Выберите заголовок для проверки сценария.
              </small>
              <button className="fm-link" onClick={() => setAll(!all)}>
                {all ? 'Только основные' : 'Все функции · ' + items.length}
              </button>
            </>
          ) : null
        ) : (
          <>
            <div className="fm-scroll !gap-0">
              {presets.map((p) => {
                const Icon = p.key === 'panel_only' ? Leaf : p.key === 'home' ? House : Building2
                const plan = plans?.find((x) => x.preset === p.key)
                return (
                  <button key={p.key} className="fm-preset" onClick={() => pick(p.key)}>
                    <Icon size={20} />
                    <div>
                      <b>
                        {cleanLabel(p.label)} {p.active && '· текущий'}
                      </b>
                      <small>{descriptions[p.key] ?? p.description}</small>
                      <small>
                        {[
                          p.recommended_ram_gb ? 'Память от ' + p.recommended_ram_gb + ' ГБ' : '',
                          plan ? plan.will_disable_keys.length + plan.will_enable_keys.length + ' изм.' : '',
                        ]
                          .filter(Boolean)
                          .join(' · ')}
                      </small>
                    </div>
                    <ChevronRight size={16} />
                  </button>
                )
              })}
              {custom?.map((entry) => (
                <button key={entry.title} className="fm-preset" onClick={() => setTarget(entry)}>
                  <Bookmark size={18} />
                  <div>{entry.title}</div>
                  <ChevronRight size={15} />
                </button>
              ))}
            </div>
            <button className="fm-link" onClick={() => setCompare(true)}>
              Сравнить сценарии
            </button>
          </>
        )}
        {!custom && (view === 'saveSet' || view === 'profiles') && (
          <small role="alert">Сохранённые в браузере наборы недоступны.</small>
        )}
        {(compare || (view === 'profiles' && !target)) && !plans && <small role="status">Загружаем сценарии…</small>}
        {(compare || (view === 'profiles' && !target)) && plans && plans.length < presets.length && (
          <p role="alert">
            Не удалось получить состав некоторых сценариев.{' '}
            <button
              className="fm-link"
              onClick={() => {
                retry((n) => n + 1)
              }}
            >
              Повторить
            </button>
          </p>
        )}
        <DialogFooter>
          <Button
            variant="outline"
            onClick={() => (target ? setTarget(null) : compare && view === 'profiles' ? setCompare(false) : close())}
          >
            {target || (compare && view === 'profiles') ? 'Назад' : 'Закрыть'}
          </Button>
          {view === 'saveSet' && (
            <Button disabled={!title || duplicate || !user || !custom} onClick={save}>
              Сохранить
            </Button>
          )}
          {target && (
            <Button
              disabled={!changed.length || locked.length > 0}
              onClick={() => {
                const next = { ...draft }
                for (const x of changed) next[x.key] = target.values[x.key]
                close()
                restore(next)
              }}
            >
              В черновик
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
