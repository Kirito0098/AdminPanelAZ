import { useCallback, useEffect, useState } from 'react'
import { Cloud } from 'lucide-react'
import { ApiError, getCloudflareProxySettings, refreshCloudflareProxy, updateCloudflareProxySettings } from '@/api/client'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { useNotifications } from '@/context/NotificationContext'
import { formatDateTime } from '@/lib/datetime'
import { Button } from '@/components/ui/button'
import type { CloudflareProxySettings } from '@/types'
import { PublicationReview, PublicationToggle } from './SharedDomainPublishSection'

type Props = { readonly:boolean; nginx:boolean; onEnabled:(enabled:boolean)=>void; onDirty:(dirty:boolean)=>void }
const flag = (value:boolean) => value ? 'Вкл' : 'Выкл'

export default function CloudflareProxyCard({ readonly, nginx, onEnabled, onDirty }:Props) {
  const { success, error } = useNotifications()
  const [saved, save] = useState<CloudflareProxySettings>()
  const [proxy, setProxy] = useState(false)
  const [lock, setLock] = useState(false)
  const [auto, setAuto] = useState(false)
  const [days, setDays] = useState('')
  const [review, show] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failure, fail] = useState('')
  const hydrate = useCallback((value:CloudflareProxySettings) => {
    save(value); setProxy(value.enabled); onEnabled(value.enabled)
    setLock(value.origin_lock_enabled); setAuto(value.auto_update); setDays(String(value.interval_days))
  }, [onEnabled])
  const load = useCallback(async () => {
    fail('')
    try { hydrate(await getCloudflareProxySettings()) }
    catch (err) { fail(err instanceof ApiError ? err.message : 'Не удалось получить настройки Cloudflare') }
  }, [hydrate])
  useEffect(() => { void load() }, [load])
  const changes = saved ? [
    ['Реальный IP',flag(saved.enabled),flag(proxy)],
    ['Только Cloudflare',flag(saved.origin_lock_enabled),flag(lock)],
    ['Обновление IP',flag(saved.auto_update),flag(auto)],
    ...(auto ? [['Интервал, дн.',String(saved.interval_days),days]] : []),
  ].filter(([,a,b]) => a!==b) : []
  const dirty = changes.length>0
  useUnsavedGuard(dirty)
  useEffect(() => onDirty(dirty), [dirty,onDirty])
  const issue = auto && (!Number.isInteger(+days) || +days<1 || +days>90) ? 'Укажите интервал от 1 до 90 дней.' : ''
  const disabled = busy || readonly || !nginx
  async function submit(update:boolean) {
    if (!saved || disabled || issue) return
    setBusy(true)
    try {
      if (update) {
        const result = await refreshCloudflareProxy(false)
        hydrate(result.state)
        if (!result.success) error(result.error || 'Не удалось обновить адреса')
        else success(result.message || 'Диапазоны проверены')
      } else {
        hydrate(await updateCloudflareProxySettings({
          ...(saved.enabled!==proxy ? {enabled:proxy} : {}),
          ...(saved.origin_lock_enabled!==lock ? {origin_lock_enabled:lock} : {}),
          ...(saved.auto_update!==auto ? {auto_update:auto} : {}),
          ...(auto && +days!==saved.interval_days ? {interval_days:+days} : {}),
        }))
        success('Настройки Cloudflare сохранены')
      }
    } catch (err) { error(err instanceof ApiError ? err.message : 'Не удалось обновить Cloudflare') }
    finally { setBusy(false); show(false) }
  }
  if (!saved) return <section>{failure || 'Загрузка Cloudflare…'}{failure && <Button onClick={() => void load()}>Повторить</Button>}</section>
  return <div className="space-y-4"><section>
    <h2><Cloud/>Cloudflare</h2>
    <p>{nginx ? 'Для домена панели с включённым проксированием Cloudflare.' : 'Сначала опубликуйте панель через Nginx.'}</p>
    <PublicationToggle label="Учитывать реальный IP клиента" hint="Для журнала входов и ограничений по адресам." value={proxy}
      change={v => {setProxy(v); if (!v) {setLock(false); setAuto(false)}}} disabled={disabled}/>
    <PublicationToggle label="Доступ только через Cloudflare" hint="Закроет прямой публичный доступ к панели. Сохраните резервный способ входа."
      value={lock} change={setLock} disabled={disabled || !proxy}/>
    <PublicationToggle label="Обновлять списки IP автоматически" hint="Диапазоны адресов Cloudflare."
      value={auto} change={setAuto} disabled={disabled || !proxy}/>
    {auto && <label className="pd-field">Интервал в днях · от 1 до 90<input type="number" min={1} max={90} disabled={disabled || !proxy}
      value={days} onChange={e => setDays(e.target.value)}/></label>}
    <div className="pd-inline"><Button variant="outline" disabled={disabled || dirty || !proxy} onClick={() => void submit(true)}>Обновить сейчас</Button>
      <small>{saved.last_success_at ? 'Последнее обновление · '+formatDateTime(saved.last_success_at) : 'Обновлений пока нет'}</small></div>
    {saved.last_error && <p className="pd-warn">{saved.last_error}</p>}
    {saved.last_hash && <details><summary>Контрольная сумма списка</summary><code>{saved.last_hash}</code></details>}
  </section>
  <footer><div aria-live="polite">{issue || (dirty ? 'Есть несохранённые изменения' : 'Настройки сохранены')}</div>
    {dirty && <Button variant="outline" disabled={busy} onClick={() => hydrate(saved)}>Отменить</Button>}
    <Button disabled={disabled || !dirty || !!issue} onClick={() => show(true)}>Проверить изменения</Button>
  </footer>
  {review && <PublicationReview title="Изменения Cloudflare"
    hint={(lock ? 'Прямой доступ по публичному IP будет закрыт. Проверьте проксирование домена. ' : '')+
      (saved.enabled!==proxy || saved.origin_lock_enabled!==lock ? 'При перезапуске Nginx возможен краткий перерыв в работе панели и портала.' : 'Настройки применятся к спискам IP Cloudflare.')}
    changes={changes} busy={busy} onClose={() => show(false)} apply={() => void submit(false)}/>}
  </div>
}
