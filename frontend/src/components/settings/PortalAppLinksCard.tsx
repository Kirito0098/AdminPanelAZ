import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, Smartphone, Undo2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import './storage.css'
import './delivery.css'
import { getPortalAppLinks, updatePortalAppLinks } from '@/api/portal'
import {
  PORTAL_APP_PROTOCOLS as protocols,
  PORTAL_OS_OPTIONS as systems,
  type PortalAppLinks,
} from '@/lib/portalAppDownloads'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'

import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNotifications } from '@/context/NotificationContext'

function Retry({ retry }: { retry: () => void }) {
  return (
    <section>
      <span role="alert">Не удалось загрузить ссылки</span>
      <Button variant="outline" onClick={retry}>
        Повторить
      </Button>
    </section>
  )
}
export default function PortalAppLinksCard() {
  const { isEnabled } = useFeatureModules()
  const [active, pick] = useState(protocols[0])
  const [saved, setSaved] = useState<PortalAppLinks>({}),
    [draft, setDraft] = useState<PortalAppLinks>({})
  const [defaults, setDefaults] = useState<PortalAppLinks>({})
  const [state, set] = useState('loading')
  const [savedNow, mark] = useState(false)
  const { error, warning } = useNotifications()
  function apply(data: Awaited<ReturnType<typeof getPortalAppLinks>>) {
    setSaved(data.links || {})
    setDraft(data.links || {})
    setDefaults(data.defaults || {})
    set('ready')
  }
  function load() {
    set('loading')
    getPortalAppLinks()
      .then(apply)
      .catch(() => set('failed'))
  }
  useEffect(load, [])
  const cells = protocols.flatMap((p) =>
    systems.map((os) => {
      const value = draft[p.id]?.[os.id] || ''
      const changed = value !== (saved[p.id]?.[os.id] || '')
      const invalid = value && (value.length > 500 || !/^https?:\/\/[^\s]+$/.test(value) || !URL.canParse(value))
      return { p, os, value, changed, invalid }
    }),
  )
  const changes = cells.filter((c) => c.changed)
  const invalid = cells.filter((c) => c.invalid)
  useUnsavedGuard(changes.length > 0)
  const busy = state === 'saving'
  async function save() {
    set('saving')
    const links: PortalAppLinks = {}
    for (const { p, os, value } of cells) if (value) (links[p.id] ??= {})[os.id] = value
    try {
      const data = await updatePortalAppLinks(links)
      apply(data)
      if (data.warnings?.length) warning(data.warnings.join('; '))
      else mark(true)
    } catch {
      set('ready')
      error('Не удалось сохранить ссылки')
    }
  }
  if (state === 'failed') return <Retry retry={load} />
  if (state === 'loading') return <p>Загрузка ссылок…</p>
  return (
    <section>
      <div className="st-line">
        <h2>
          <Smartphone />
          Ссылки на приложения
        </h2>
        {isEnabled('client_portal') && (
          <Link to="/users?tab=portal">
            Портал и коды <ArrowRight />
          </Link>
        )}
      </div>
      <small>
        Эти ссылки видят все абоненты на портале. Оставьте поле пустым, чтобы использовать официальный адрес.
      </small>
      <div className="st-picks" role="group" aria-label="Протокол">
        {protocols.map((p) => (
          <button key={p.id} aria-pressed={p === active} onClick={() => pick(p)}>
            {p.label}
            {invalid.some((c) => c.p === p) ? ' !' : changes.some((c) => c.p === p) ? ' •' : ''}
          </button>
        ))}
      </div>
      <div className="st-line">
        <b>{active.hint}</b>
        <Button
          variant="ghost"
          disabled={busy || !cells.some((c) => c.p === active && c.value)}
          onClick={() => setDraft({ ...draft, [active.id]: {} })}
        >
          <Undo2 size={15} />
          Сбросить для {active.label}
        </Button>
      </div>
      <div>
        {cells
          .filter((c) => c.p === active)
          .map(({ os, value, changed, invalid }) => (
            <label key={active.id + os.id} className="vd-cell">
              <span>
                <b>{os.label}</b>
                <small>{changed ? 'Изменено' : value ? 'Своя ссылка' : 'Официальная'}</small>
              </span>
              <div>
                <Input
                  type="url"
                  disabled={busy}
                  placeholder={defaults[active.id]?.[os.id]}
                  value={value}
                  aria-invalid={!!invalid}
                  onChange={(e) => {
                    mark(false)
                    setDraft({ ...draft, [active.id]: { ...draft[active.id], [os.id]: e.target.value.trim() } })
                  }}
                />
                {invalid && (
                  <small role="alert">
                    {value.length > 500 ? 'Допустимо до 500 символов' : 'Укажите полный адрес с https:// или http://'}
                  </small>
                )}
              </div>
            </label>
          ))}
      </div>
      <details key={active.id}>
        <summary>Какие ссылки увидят абоненты после сохранения</summary>
        {cells
          .filter((c) => c.p === active)
          .map(({ os, invalid, value }) => (
            <div key={os.id} className="vd-cell">
              <b>{os.label}</b>
              <small>{invalid ? 'Исправьте адрес' : value || defaults[active.id]?.[os.id]}</small>
            </div>
          ))}
      </details>
      <div className="st-line">
        <small aria-live="polite">
          {invalid.length
            ? 'Проверьте адреса · ' + invalid.map((c) => c.p.label + ' / ' + c.os.label).join(', ')
            : changes.length
              ? 'Изменено ссылок · ' + changes.length
              : savedNow
                ? 'Ссылки сохранены'
                : 'Нет изменений'}
        </small>
        <div className="vd-buttons">
          <Button variant="outline" disabled={!changes.length || busy} onClick={() => setDraft(saved)}>
            Отменить
          </Button>
          <Button disabled={!changes.length || busy || !!invalid.length} onClick={save}>
            {busy ? 'Сохранение…' : 'Сохранить ссылки'}
          </Button>
        </div>
      </div>
    </section>
  )
}
