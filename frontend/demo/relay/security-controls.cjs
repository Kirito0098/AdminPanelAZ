// Offline Relay controls, injected only into the demo build.
module.exports=source=>{
 let s=source
 function sub(from,to){
  if(typeof from==='string'?!s.includes(from):!from.test(s))throw Error('Security adapter: '+from)
  s=s.replace(from,()=>to)
 }
 s=`import {Smartphone as PhoneIcon, Laptop as LaptopIcon, Trash2 as RemoveIcon} from 'lucide-react'
 import {useFeatureModules as useModules} from '@/context/FeatureModulesContext'
 `+s
 sub('const minutes = Math.floor(seconds / 60)', 'if(seconds%60)return Math.floor(seconds/60)+" мин "+seconds%60+" сек";const minutes = Math.floor(seconds / 60)')
 sub('SecurityTab({part})','SecurityTab({part,delivery,focusPublic})')
 sub('const [allowedIps',`const [pendingIp,setPending]=useState('')
  const [notes,setNotes]=useState({})
  const [term,search]=useState('')
  const [scope,filter]=useState('all')
  const [units,unit]=useState({})
  const openvpn=useModules().isEnabled('openvpn')
  const [allowedIps`)
 sub('setAllowedIps(s.allowed_ips', 'setNotes(s.relay_notes||{});setAllowedIps(s.allowed_ips')
 sub('const ipRestrictionActive = settings?.ip_restriction_enabled ?? false',`const ipRestrictionActive = limitsDraft.ip_restriction_enabled ?? settings?.ip_restriction_enabled ?? false
  const draft=(key,value)=>setLimitsDraft(old=>({...old,[key]:value}))`)
 sub('const allowlistError = allowlistSaveError(allowlistParse, ipRestrictionActive)',`const pending=parseAllowlistInput(pendingIp)
  const allowlistError=allowlistSaveError(parseAllowlistInput(allowedIps+' '+pendingIp),ipRestrictionActive)
  function collect(){
   const list=[...new Set([...allowlistParse.entries,...pending.entries])]
   setAllowedIps(list.join(', '));setPending('')
   return list
  }`)
 sub('allowed_ips: parseAllowlistInput(snapshot.allowedIps).entries,',`allowed_ips: parseAllowlistInput(snapshot.allowedIps).entries,
          relay_notes:Object.fromEntries(parseAllowlistInput(snapshot.allowedIps).entries.map(ip=>[ip,notes[ip]||''])),
          ...(delivery&&openvpn&&part==='security'?{public_download_enabled:!!snapshot.settings.public_download_enabled}:{}),`)
 sub('if (!patch) setLimitsDraft({})','if (!patch){setLimitsDraft({});setNotes(updated.relay_notes||{})}')
 sub(/void persistSettings\(\{ settings: \{ \.\.\.settings, \.\.\.limitsDraft \}, allowedIps \}\)[\s\S]*?(?=  const handleClearBans|  const handleUnban)/,`void persistSettings({settings:{...settings,...limitsDraft},allowedIps:collect().join(', ')})
  }

`)
 sub('!!settings&&allowedIps.trim()!==settings.allowed_ips.join(\', \')',`!!settings&&(!!pendingIp.trim()||allowedIps.trim()!==settings.allowed_ips.join(', ')||allowlistParse.entries.some(ip=>notes[ip]!==settings.relay_notes?.[ip]&&(notes[ip]||settings.relay_notes?.[ip])))`)
 sub('const form = { ...settings, ...limitsDraft }',`const form = { ...settings, ...limitsDraft }
  const dirty=addressesChanged||thresholdsChanged
  const profiles=[['Мягкий',12,60,600],['Обычный',8,60,1800],['Строгий',4,120,3600]]
  const valid=(key,min,max)=>Number.isInteger(form[key])&&form[key]>=min&&form[key]<=max
  const invalid=!valid('scanner_max_attempts',1,20)||!valid('scanner_ban_seconds',60,86400)||!valid('scanner_window_seconds',10,3600)||!valid('ip_blocked_dwell_seconds',30,3600)
  const duration=(key,id,title,min,max)=>{
   const scale=units[key]||(form[key]%3600===0?3600:form[key]%60===0?60:1)
   return <div className="space-y-1.5"><Label htmlFor={id}>{title}</Label>
    <div className="sc-time"><Input id={id} type="number" step="any" min={min/scale} max={max/scale} value={form[key]/scale} onChange={e=>draft(key,Math.round(Number(e.target.value)*scale))}/>
     <select aria-label={'Единица · '+title} value={scale} onChange={e=>unit({...units,[key]:+e.target.value})}><option value={1}>сек</option><option value={60}>мин</option><option value={3600}>ч</option></select></div>
     <small>{min===60?'От 1 мин до 24 ч':'От '+min+' сек до 1 ч'}</small></div>
  }
  const me=sessions.find(x=>x.is_current)?.username
  const others=sessions.filter(x=>me&&x.username===me&&!x.is_current)
  const mobile=x=>/android|iphone|mobile/i.test(x.user_agent)
  const matches=(...parts)=>parts.join(' ').toLowerCase().includes(term.trim().toLowerCase())
  const shown=sessions.filter(x=>matches(x.username,x.remote_addr,x.user_agent)&&(scope==='all'||(scope==='mine'?x.username===me:scope==='mobile'?mobile(x):!mobile(x))))
  const filteredBans=bans.filter(x=>matches(x.ip))
  const endOthers=()=>confirm({title:'Завершить остальные сеансы?',description:'Аккаунт '+me+' · устройств для отключения: '+others.length+'. Этот сеанс и другие пользователи останутся в сети.',confirmLabel:'Завершить сеансы',destructive:true,onConfirm:async()=>{
   try{for(const x of others)await revokeActiveWebSession(x.session_id);success('Остальные сеансы завершены')}
   catch{notifyError('Не все сеансы удалось завершить')}finally{await loadSessions()}
  }})
  const footer=<div className="sc-actions">{dirty&&<><small>Есть изменения</small><Button variant="outline" onClick={()=>{setLimitsDraft({});setNotes(settings.relay_notes||{});setAllowedIps(settings.allowed_ips.join(', '));setPending('')}}>Отменить</Button></>}
    <Button onClick={save} disabled={!dirty||saving||!!allowlistError||(part==='protection'&&invalid)}><Save size={16}/>Сохранить</Button></div>`)

 sub('checked={settings.ip_restriction_enabled}','checked={ipRestrictionActive}')
 sub('onCheckedChange={toggleIpRestriction}',"onCheckedChange={checked=>draft('ip_restriction_enabled',checked)}")
 for(const key of ['whitelist_firewall','block_scanners','block_ip_blocked_dwell']){
  sub('checked={settings.'+key+'}','checked={form.'+key+'}')
  sub('saveWithSettingsPatch({ '+key+': checked })',"draft('"+key+"',checked)")
 }
 sub(/<Label htmlFor="allowed-ips"[\s\S]*?(?=\{allowlistError \?)/,`<Label htmlFor="allowed-ips">Разрешённые адреса · {allowlistParse.entries.length}</Label>
  {allowlistParse.entries.map(ip=><div key={ip} className="sc-entry">
   <div><code>{ip}</code>{ip===clientIp&&<Badge variant="secondary">Ваш IP</Badge>}</div>
   <input type="text" maxLength={70} aria-label={'Комментарий '+ip} placeholder="Комментарий" value={notes[ip]||''} onChange={e=>setNotes({...notes,[ip]:e.target.value})}/>
   <Button size="sm" variant="ghost" aria-label={'Удалить '+ip} onClick={()=>setAllowedIps(allowlistParse.entries.filter(x=>x!==ip).join(', '))}><RemoveIcon size={15}/></Button>
  </div>)}
  <div className="sc-add"><Input id="allowed-ips" value={pendingIp} onChange={e=>setPending(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&pending.entries.length&&!pending.invalid.length){e.preventDefault();collect()}}} placeholder="IP или подсеть"/>
  <Button variant="outline" disabled={!pending.entries.length||!!pending.invalid.length} onClick={collect}>Добавить</Button></div>
  <small>Можно вставить несколько адресов через запятую или пробел.</small>
  `)
 sub(/<div className="flex flex-col-reverse gap-2 border-t[^]*?(?=\s*<\/CardContent>)/,`</>
            )}
            {delivery&&openvpn&&<div ref={el=>{if(el&&focusPublic&&!el.dataset.focused){el.dataset.focused='1';el.scrollIntoView({block:'center'})}}}>
             <ToggleRow id="public-download" label="Маршруты без входа" description={form.public_download_enabled?'Любой, у кого есть ссылка, сможет скачать маршруты активного VPN-узла.':'Для скачивания маршрутов нужен вход в панель.'} checked={!!form.public_download_enabled} onCheckedChange={v=>draft('public_download_enabled',v)}/>
            </div>}
            {footer}`)
 sub('!ipRestrictionActive ?','!settings.ip_restriction_enabled ?')
 sub('Сначала включите ограничение по IP. Затем можно выдать доступ на 1, 12 или 24 часа.', 'Включите ограничение по IP и сохраните настройки.')
 sub('disabled={!ipRestrictionActive || removingTempIp', 'disabled={!settings.ip_restriction_enabled || removingTempIp')
 sub('ipRestrictionActive?\'Ограничение включено\'', "settings.ip_restriction_enabled?'Ограничение включено'")
 sub('{settings.block_scanners && (',`{form.block_scanners&&<div className="sc-presets"><span>Профиль</span>{profiles.map(([label,count,windowSec,seconds])=><button type="button" key={label} aria-pressed={count===form.scanner_max_attempts&&windowSec===form.scanner_window_seconds&&seconds===form.scanner_ban_seconds} onClick={()=>{unit({});setLimitsDraft(prev=>({...prev,scanner_max_attempts:count,scanner_window_seconds:windowSec,scanner_ban_seconds:seconds}))}}>{label}</button>)}</div>}
          {form.block_scanners && (`)
 sub(/<div className="space-y-1.5">\s*<Label htmlFor="scanner-ban"[^]*?(?=\n            <\/div>\n          \)\})/,`{duration('scanner_window_seconds','scanner-window','Период подсчёта',10,3600)}
              {duration('scanner_ban_seconds','scanner-ban','Срок блокировки',60,86400)}`)
 sub(/\{settings.block_ip_blocked_dwell && settings.ip_restriction_enabled[^]*?(?=\n        <\/CardContent>)/,`{form.block_ip_blocked_dwell&&settings.ip_restriction_enabled&&<div className="max-w-sm">{duration('ip_blocked_dwell_seconds','dwell-seconds','Время на странице отказа',30,3600)}</div>}
          {invalid?<p role="alert" className="text-sm text-destructive">Проверьте диапазоны времени и число обращений (от 1 до 20).</p>:form.block_scanners&&<p className="sc-rule">Лимит обращений — {form.scanner_max_attempts} за {formatRemainingSeconds(form.scanner_window_seconds)}. Блокировка на {formatRemainingSeconds(form.scanner_ban_seconds)}.</p>}
          {footer}`)

 sub('Разрешить вход с адреса на ограниченное время — без добавления в постоянный список','Выдача и отзыв действуют сразу. Постоянный список не меняется.')
 sub(/<span>Веб-сессии [^]*?(?=<button type="button" onClick=\{\(\)=>\{void loadSessions)/,`<Input type="search" aria-label="Поиск сессий и блокировок" placeholder="Логин, IP или устройство" value={term} onChange={e=>search(e.target.value)}/>
   <select aria-label="Показать сессии" value={scope} onChange={e=>filter(e.target.value)}><option value="all">Все сессии</option><option value="mine">Мои сессии</option><option value="mobile">Мобильные</option><option value="desktop">Компьютеры</option></select>`)
 sub('sessions.map((s)', 'shown.map((s)')
 sub('bans.map((b)', 'filteredBans.map((b)')
 sub('sessions.length === 0','!shown.length&&sessions.length>0 ? <small>Подходящих сессий нет</small> : sessions.length === 0')
 sub(') : bans.length === 0',') : !filteredBans.length&&bans.length>0 ? <small>Подходящих адресов нет</small> : bans.length === 0')
 sub('<span className="font-medium">{s.username}',`{mobile(s)?<PhoneIcon size={15}/>:<LaptopIcon size={15}/>}<span className="font-medium">{s.username}`)
 sub('key={s.session_id}\n                    action={','key={s.session_id}\n                    action={s.is_current?null:')
 sub(/<\/ul>\s*\)\}\s*<\/CardContent>(?=\s*<\/Card>\s*<Card[^]*?icon=\{Ban\})/,`</ul>
            )}
            {others.length>0&&!sessionsError&&<Button className="sc-end" variant="outline" onClick={endOthers}>Завершить мои другие сеансы ({others.length})</Button>}
          </CardContent>`)
 sub('onClick={() => void handleClearBans()}',`onClick={()=>confirm({title:'Снять все блокировки?',description:'Откроется доступ для всех заблокированных адресов ('+bans.length+'), включая скрытые поиском. Правила защиты сохранятся.',destructive:true,confirmLabel:'Разблокировать все',onConfirm:handleClearBans})}`)
 sub('Разблокирует сразу каждый адрес из списка — новый бан появится только после повторных попыток.', 'Действует на весь список, включая скрытые поиском адреса.')
 sub('События</Label>', 'События · {webhookSettings.events.filter(e=>e.enabled).length} из {webhookSettings.events.length}</Label>')
 sub('webhookSettings.events.map((event) => (',`[['Вход и безопасность',/^(login|security)/],['Клиенты',/^config/],['Инфраструктура',/^(?!login|security|config)/]].map(([heading,pattern])=><fieldset key={heading}><legend>{heading}</legend>{webhookSettings.events.filter(e=>pattern.test(e.key)).map((event) => (`)
 sub(/<\/label>\s*\)\)\}\s*<\/div>\s*<\/div>\s*\) : null\}/,`</label>
                        ))}</fieldset>)}
                      </div>
                    </div>
                  ) : null}`)
 sub('Демо · Данные остаются в браузере. Вводите только тестовые адреса и секреты.', 'Используйте тестовые адреса и ключи. Демо ничего не отправляет.')

 return s
}
