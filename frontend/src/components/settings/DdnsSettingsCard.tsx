import { useCallback, useEffect, useState } from 'react'
import { Globe } from 'lucide-react'
import { ApiError, getDdnsSettings, runDdnsUpdate, updateDdnsSettings } from '@/api/client'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { useNotifications } from '@/context/NotificationContext'
import { Button } from '@/components/ui/button'
import { PublicationReview, PublicationToggle } from './SharedDomainPublishSection'
import type { DdnsProvider, DdnsSettings } from '@/types'

type Props = { onSuggestDomain:(host:string)=>void; onDirty:(dirty:boolean)=>void; readonly:boolean }
const labels = { none:'Отключён', duckdns:'DuckDNS', noip:'No-IP' }

export default function DdnsSettingsCard({ onSuggestDomain, onDirty, readonly }: Props) {
  const { success, error } = useNotifications()
  const [saved, save] = useState<DdnsSettings>()
  const [provider, choose] = useState<DdnsProvider>('none')
  const [name, rename] = useState('')
  const [login, setLogin] = useState('')
  const [secret, setSecret] = useState('')
  const [timer, setTimer] = useState(false)
  const [review, show] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failure, fail] = useState('')
  const hydrate = useCallback((data:DdnsSettings) => {
    save(data)
    choose(data.provider)
    rename(data.provider==='duckdns' ? data.subdomain : data.hostname || data.domain)
    setLogin(data.username)
    setTimer(data.timer_enabled)
    setSecret('')
  }, [])
  const load = useCallback(async () => {
    fail('')
    try { hydrate(await getDdnsSettings()) }
    catch (err) { fail(err instanceof ApiError ? err.message : 'Не удалось получить настройки DDNS') }
  }, [hydrate])
  useEffect(() => { void load() }, [load])
  const enabled = provider !== 'none'
  const duck = provider === 'duckdns'
  const sub = name.trim().replace(/\.duckdns\.org$/i,'')
  const host = !enabled ? '' : duck ? sub+'.duckdns.org' : name.trim()
  const configured = provider===saved?.provider && (duck ? saved.token_configured : saved.password_configured)
  const issue = !enabled ? '' : !host.includes('.') || host.length>253 || !host.split('.').every(p => /^(?!-)[a-z0-9-]{1,63}(?<!-)$/i.test(p)) || (duck && sub.includes('.'))
    ? 'Укажите корректное имя хоста.' : !duck && !login.trim() ? 'Укажите логин No-IP.'
    : !secret.trim() && !configured ? (duck ? 'Укажите токен DuckDNS.' : 'Укажите пароль No-IP.') : ''
  const changes = saved ? [
    ['Провайдер', labels[saved.provider], labels[provider]],
    ['Адрес', saved.domain, host],
    ...(provider==='noip' ? [['Логин',saved.username,login.trim()]] : []),
    ...(enabled && secret.trim() ? [['Секрет','','Будет заменён']] : []),
    ['Автообновление',saved.timer_enabled ? 'Вкл' : 'Выкл',enabled && timer ? 'Вкл' : 'Выкл'],
  ].filter(([,a,b]) => a!==b) : []
  const dirty = changes.length>0
  useUnsavedGuard(dirty)
  useEffect(() => onDirty(dirty), [dirty,onDirty])
  async function submit(update:boolean) {
    if (busy || readonly || issue) return
    setBusy(true)
    try {
      const result = update ? await runDdnsUpdate() : await updateDdnsSettings({
        provider, subdomain:duck ? sub : null, token:duck ? secret || null : null,
        hostname:provider==='noip' ? host : null, username:provider==='noip' ? login.trim() : null,
        password:provider==='noip' ? secret || null : null, enable_timer:enabled && timer, run_update:enabled,
      })
      hydrate(result.settings)
      success(result.message)
    } catch (err) { error(err instanceof ApiError ? err.message : 'Не удалось обновить DDNS') }
    finally { setBusy(false); show(false) }
  }
  if (!saved) return <section>{failure || 'Загрузка DDNS…'}{failure && <Button onClick={() => void load()}>Повторить</Button>}</section>
  return <div className="space-y-4"><section>
    <h2><Globe/>Динамический DNS</h2>
    <p>Поддерживайте актуальный IP домена при смене адреса сервера.</p>
    <div className="pd-seg">{(Object.keys(labels) as DdnsProvider[]).map(id =>
      <button key={id} disabled={busy || readonly} aria-pressed={provider===id} onClick={() => {
        if (id===provider) return
        choose(id); setSecret(''); rename(id===saved.provider ? id==='duckdns' ? saved.subdomain : saved.hostname : '')
        setTimer(id===saved.provider ? saved.timer_enabled : true)
      }}>{labels[id]}</button>)}</div>
    {enabled && <>
      <fieldset className="pd-fields" disabled={busy || readonly}>
        <label className="pd-field">{duck ? 'Поддомен DuckDNS':'Имя хоста No-IP'}<input value={name} onChange={e => rename(e.target.value)}/></label>
        {!duck && <label className="pd-field">Логин No-IP<input value={login} onChange={e => setLogin(e.target.value)}/></label>}
        <label className="pd-field">{duck ? 'Токен DuckDNS':'Пароль No-IP'}<input type="password" autoComplete="new-password" value={secret}
          placeholder={configured ? 'Оставьте пустым, чтобы сохранить' : ''} onChange={e => setSecret(e.target.value)}/></label>
      </fieldset>
      <PublicationToggle label="Обновлять каждые 5 минут" hint={host} value={timer} change={setTimer} disabled={busy || readonly}/>
      <div className="pd-inline">
        <Button variant="outline" disabled={busy || dirty || readonly || !saved.configured} onClick={() => void submit(true)}>Обновить сейчас</Button>
        <Button variant="outline" disabled={busy || dirty || !host || !!issue} onClick={() => onSuggestDomain(host)}>Подставить в публикацию</Button>
      </div>
    </>}
    {saved.configured && <small>Сейчас · {saved.domain} · {saved.timer_active ? 'Таймер работает' : saved.timer_detail || 'Таймер остановлен'}</small>}
  </section>
  <footer><div aria-live="polite">{issue || (dirty ? 'Есть несохранённые изменения' : 'Настройки сохранены')}</div>
    {dirty && <Button variant="outline" disabled={busy} onClick={() => hydrate(saved)}>Отменить</Button>}
    <Button disabled={busy || !dirty || readonly || !!issue} onClick={() => show(true)}>Проверить изменения</Button>
  </footer>
  {review && <PublicationReview title="Изменения DDNS" hint={enabled ? 'Сохраним параметры и отправим обновление провайдеру. Панель не будет опубликована автоматически.' : 'Обновление IP будет остановлено.'}
    changes={changes} busy={busy} onClose={() => show(false)} apply={() => void submit(false)}/>}
  </div>
}
