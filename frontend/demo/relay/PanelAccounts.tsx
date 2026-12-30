import {useEffect,useState} from 'react'
import {Link,useLocation} from 'react-router-dom'
import {Search,Plus,ChevronLeft,ChevronRight,ShieldCheck,UserRound,KeyRound,Trash2,X,Pencil,Eye,EyeOff,ArrowUpRight,AlertTriangle} from 'lucide-react'
import {Button} from '@/components/ui/button'
import {Input} from '@/components/ui/input'
import {Switch} from '@/components/ui/switch'
import {Dialog,DialogContent,DialogTitle,DialogDescription} from '@/components/ui/dialog'
import {Select,SelectTrigger,SelectValue,SelectContent,SelectItem} from '@/components/ui/select'
import {useFeatureModules} from '@/context/FeatureModulesContext'
import {useAuth} from '@/context/AuthContext'
import {createUser,updateUser,getSelfServiceLimits,updateSelfServiceLimits} from '@/api/client'
import {deleteProvisionedUser} from '@/api/users'
import {PANEL_USER_DELETE_CONFIG_WARNING} from '@/lib/panelUserDelete'
import {newPasswordError} from '@/lib/passwordPolicy'

import {MoreHorizontal,Columns3,Monitor,LogOut,ArrowDownUp,History,UserCheck,UserMinus} from 'lucide-react'
import {DropdownMenu,DropdownMenuTrigger,DropdownMenuContent,DropdownMenuItem,DropdownMenuSeparator} from '@/components/ui/dropdown-menu'
import {getActiveWebSessions,revokeActiveWebSession} from '@/api/auth'
import {getUserHistory} from '@/api/users'
import {formatDateTime} from '@/lib/datetime'

const returnState=new Map()
const fields=[
 ['role','Роль','1.1fr'],['login','Последний вход','1.25fr'],['created','Создана','1.25fr'],
 ['sessions','Сессии','.65fr'],['two','2FA','.6fr'],['telegram','Telegram','.85fr'],['state','Состояние','1fr']
]
const defaults=fields.map(f=>f[0]).filter(id=>id!=='created')
const dateLabel=v=>v?formatDateTime(v,{year:'2-digit',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'Нет данных'
const orders=[['id','По умолчанию'],['name','По логину'],['role','По роли'],['activity','По активности'],['sessions','По сессиям'],['login','По входу'],['created','По созданию']]
function AccountsHistory({account}){
 const [rows,load]=useState(null)
 useEffect(()=>{
  let live=true
  getUserHistory(account.id).then(items=>{
   if(!live)return
   const events=items.map(x=>({date:x.created_at||x.timestamp,title:({panel_update:x.details,panel_revoke:x.details,create:'Запись создана',extend:'Доступ продлён',suspend:'Доступ приостановлен',resume:'Доступ возобновлён'})[x.action]||x.action,by:x.actor_username}))
   for(const [i,date] of (account.relay_signins||[]).entries())events.push({date,title:i?'Вход в панель':'Последний вход в панель',by:account.username})
   if(!events.some(x=>x.title==='Запись создана'))events.push({date:account.created_at,title:'Запись создана'})
   load(events.sort((a,b)=>Date.parse(b.date)-Date.parse(a.date)))
  }).catch(()=>{if(live)load(false)})
  return ()=>{live=false}
 },[account.id])
 if(!rows)return <p>{rows===null?'Загрузка истории…':'Не удалось загрузить историю.'}</p>
 return <div className="pa-history">{rows.map((event,i)=><div key={i}><History size={15}/><span><b>{event.title}</b><small>{dateLabel(event.date)}{event.by&&' · '+event.by}</small></span></div>)}</div>
}
function AccountActions({u,me,open,provisioning,available}){
 return <DropdownMenu><DropdownMenuTrigger asChild><button type="button" className="pa-more" aria-label={'Действия '+u.username}><MoreHorizontal size={18}/></button></DropdownMenuTrigger>
 <DropdownMenuContent align="end" className="pa-menu">
 <DropdownMenuItem onSelect={()=>open('edit',u)}><Pencil/>Редактировать</DropdownMenuItem>
 {me?<DropdownMenuItem asChild><Link to="/settings/personal"><KeyRound/>Мой профиль</Link></DropdownMenuItem>:u.panel_login_enabled&&<DropdownMenuItem onSelect={()=>open('reset',u)}><KeyRound/>Сбросить пароль</DropdownMenuItem>}
 {available>0&&<DropdownMenuItem onSelect={()=>open('end',u)}><LogOut/>{me?'Завершить другие сессии':'Завершить сессии'}</DropdownMenuItem>}
 {provisioning&&u.role!=='admin'&&<DropdownMenuItem asChild><Link to='/users' state={{relayAccount:u.id}}><ArrowUpRight/>Открыть абонента</Link></DropdownMenuItem>}
 {!me&&<><DropdownMenuSeparator/>
 <DropdownMenuItem onSelect={()=>open('access',u)}>{u.panel_login_enabled?<UserMinus/>:<UserCheck/>}{u.panel_login_enabled?'Отключить вход':'Разрешить вход'}</DropdownMenuItem>
 <DropdownMenuItem onSelect={()=>open('delete',u)} className="text-destructive"><Trash2/>Удалить</DropdownMenuItem></>}
 </DropdownMenuContent></DropdownMenu>
}

const role=u=>u.role==='admin'?'Администратор':'Пользователь'
const status=u=>!u.is_active?'Отключена':!u.panel_login_enabled?'Вход закрыт':u.must_change_password?'Смена пароля':'Активна'
const blank={username:'',role:'user',telegram_id:'',is_active:true,panel_login_enabled:true}
const pageSize=10
const accountCount=n=>n+' '+(n%100>=11&&n%100<=14?'учётных записей':n%10===1?'учётная запись':n%10>=2&&n%10<=4?'учётные записи':'учётных записей')
function Option({title,hint,value,change,disabled=false}){
 return <div className="pa-switch"><span><b>{title}</b><small>{hint}</small></span><Switch aria-label={title} checked={value} onCheckedChange={change} disabled={disabled}/></div>
}
function Filter({label,value,set,options}){
 return <Select value={value} onValueChange={set}><SelectTrigger aria-label={label}><SelectValue/></SelectTrigger><SelectContent>{options.map(([id,text])=><SelectItem key={id} value={id}>{text}</SelectItem>)}</SelectContent></Select>
}
export default function PanelAccounts({users,loading,loadError,onReload,currentUserId}){
 const {isEnabled}=useFeatureModules(),{refreshUser}=useAuth()
 const provisioning=isEnabled('user_provisioning')
 const {key:locationKey}=useLocation()
 const prior=returnState.get(currentUserId)
 const from=prior?.locationKey===locationKey?prior:{}
 const [term,search]=useState(from.term||''),[group,filter]=useState(from.group||'all'),[state,select]=useState(from.state||'all'),[page,move]=useState(from.page||0)
 const [mode,show]=useState(''),[source,pick]=useState(blank),[draft,set]=useState(blank)
 const [pwd,password]=useState(''),[visible,reveal]=useState(false),[busy,wait]=useState(false),[issue,fail]=useState(''),[notice,announce]=useState('')
 const [policy,setPolicy]=useState(null),[required,requireChange]=useState(false)
 const self=source.id===currentUserId
 const canDemote=users.some(u=>u.id!==source.id&&u.role==='admin'&&u.is_active)
 const onlyAdmin=source.role==='admin'&&!canDemote
 const storageKey='relay:accounts:columns:'+currentUserId
 const [cols,columns]=useState(()=>{try{const saved=JSON.parse(localStorage.getItem(storageKey));if(Array.isArray(saved))return saved}catch{}return defaults})
 const [order,sort]=useState(from.order||'id'),[reverse,flip]=useState(from.reverse||false)
 useEffect(()=>{returnState.set(currentUserId,{locationKey,term,group,state,page,order,reverse})},[locationKey,currentUserId,term,group,state,page,order,reverse])
 const [sessions,setSessions]=useState(null),[tab,choose]=useState('main'),[choice,decide]=useState(''),[ending,end]=useState(null)
 const byLogin=new Map()
 for(const session of sessions||[]){
  if(!byLogin.has(session.username))byLogin.set(session.username,[])
  byLogin.get(session.username).push(session)
 }
 const active=u=>byLogin.get(u.username)||[]
 const revocable=u=>active(u).filter(s=>!s.is_current)
 const loadSessions=()=>getActiveWebSessions().then(setSessions).catch(()=>setSessions(false))
 useEffect(()=>{void loadSessions()},[])
 const shown=fields.filter(([k])=>cols.includes(k))
 const accounts=users.filter(u=>state==='Вход отключён'?!u.panel_login_enabled:u.role==='admin'||u.panel_login_enabled)
 const q=term.trim().toLowerCase()
 const matches=accounts.filter(u=>(group==='all'||group===u.role)&&(state==='all'||state==='Вход отключён'||state===status(u))&&(!q||[u.username,u.telegram_id,role(u),'ID '+u.id].join(' ').toLowerCase().includes(q)))
 const compare=(a,b)=>{
  if(order==='name')return a.username.localeCompare(b.username,'ru',{numeric:true})
  if(order==='role')return a.role.localeCompare(b.role)
  if(order==='created')return Date.parse(b.created_at)-Date.parse(a.created_at)
  if(order==='login')return (Date.parse(b.panel_last_login)||0)-(Date.parse(a.panel_last_login)||0)
  if(order==='sessions')return active(b).length-active(a).length
  if(order==='activity')return Number(b.is_active)-Number(a.is_active)||Number(b.panel_login_enabled)-Number(a.panel_login_enabled)
  return a.id-b.id
 }
 matches.sort((a,b)=>(reverse?-1:1)*compare(a,b)||a.id-b.id)
 function toggleCol(id){
  const next=cols.includes(id)?cols.filter(x=>x!==id):[...cols,id]
  columns(next)
  try{localStorage.setItem(storageKey,JSON.stringify(next))}catch{announce('Выбор столбцов действует до перезагрузки.')}
 }
 const revoked=revocable(source)
 const hasPlan=source.relay_has_plan
 const total=source.relay_config_count||0

 const confirmEnd=async list=>{
  if(busy||!list.length)return
  wait(true);fail('')
  const results=await Promise.allSettled(list.map(s=>revokeActiveWebSession(s.session_id)))
  await loadSessions()
  wait(false);end(null)
  if(results.some(x=>x.status==='rejected'))return fail('Часть сеансов завершить не удалось. Список обновлён.')
  if(mode==='end'){show('');announce('Завершено сеансов · '+list.length)}
 }

 const pages=Math.max(1,Math.ceil(matches.length/pageSize)),index=Math.min(pages-1,page),start=index*pageSize
 const editing=mode==='edit',creating=mode==='create'
 const hides=editing&&draft.role!=='admin'&&!draft.panel_login_enabled
 const dirty=!!pwd||['role','is_active','panel_login_enabled','telegram_id'].some(k=>draft[k]!==source[k])
 useEffect(()=>{let alive=true
  getSelfServiceLimits().then(data=>{if(alive)setPolicy(Boolean(data.require_password_change))}).catch(()=>{if(alive)setPolicy('error')})
  return ()=>{alive=false}
 },[])
 function open(next='',account=blank){
  if(busy)return
  choose(['reset','security'].includes(next)?'security':'main');decide('');end(null)
  if(next==='security')next='edit'
  const u={...account,telegram_id:account.telegram_id||''}
  pick(u);set(u);password('');reveal(false);fail('');show(next);requireChange(policy===true)
  if(next)announce('')
 }
 function patch(values){set(d=>({...d,...values}));fail('')}
 function reset(){search('');filter('all');select('all');move(0)}
 async function save(e){
  e.preventDefault()
  if(busy)return
  if(mode==='end')return confirmEnd(revoked)
  if(mode==='delete'&&!choice||editing&&!dirty)return
  if(mode==='reset'&&!pwd.trim())return fail('Введите новый пароль.')
  const login=draft.username.trim(),tg=draft.telegram_id.trim()
  if(creating&&!login)return fail('Введите логин.')
  if(creating&&users.some(x=>x.username.toLowerCase()===login.toLowerCase()))return fail('Этот логин уже занят.')
  if(creating||mode==='reset'||editing&&pwd){
   const msg=newPasswordError(pwd.trim())
   if(msg)return fail(msg)
  }
  if(editing&&tg&&tg!==source.telegram_id){
   if(!/^\d+$/.test(tg))return fail('Telegram ID должен содержать только цифры.')
   if(users.some(x=>x.id!==source.id&&String(x.telegram_id)===tg))return fail('Этот Telegram ID уже привязан к другой записи.')
  }
  wait(true);fail('')
  try{
   let message=''
   if(mode==='policy'){
    const result=await updateSelfServiceLimits({require_password_change:required})
    setPolicy(!!result.require_password_change);message='Правило смены пароля сохранено.'
   }else if(mode==='delete'&&choice!=='pause'){
    await deleteProvisionedUser(source.id,choice!=='transfer')
    message='Запись «'+login+'» удалена.'+(choice==='transfer'?' Конфиги переданы вам.':'')
   }else if(mode==='access'||mode==='delete'){
    await updateUser(source.id,mode==='delete'?{is_active:false}:{panel_login_enabled:!source.panel_login_enabled})
    message=mode==='delete'?'Учётная запись отключена.':source.panel_login_enabled?'Вход отключён. Вернуть доступ можно через фильтр «Вход отключён».':'Вход разрешён.'
    if(mode==='access')select(source.panel_login_enabled?'Вход отключён':'all')
   }else if(mode==='reset'){
    await updateUser(source.id,{password:pwd.trim()});message='Пароль сброшен в демо.'
   }else if(creating){
    await createUser({username:login,password:pwd.trim(),role:draft.role})
    reset();search(login);message='Создана учётная запись «'+login+'».'
   }else{
    const payload={}
    for(const field of ['role','is_active','panel_login_enabled'])if(draft[field]!==source[field])payload[field]=draft[field]
    if(tg!==source.telegram_id)payload.telegram_id=tg
    if(pwd)payload.password=pwd.trim()
    await updateUser(source.id,payload)
    message=hides?'Вход отключён. Вернуть доступ можно через фильтр «Вход отключён».':'Изменения для «'+login+'» сохранены.'
    if(hides)select('Вход отключён')
    if(state==='Вход отключён'&&draft.panel_login_enabled)select('all')
    if(self)await refreshUser()
   }
   if(mode!=='policy'){onReload();void loadSessions()}
   open();announce(message)
  }catch(err){fail(err.message||'Не удалось сохранить данные. Повторите попытку.')}
  finally{wait(false)}
 }
 return <div className="pa">
 <div className="pa-top"><span><b>{accountCount(accounts.length)}</b> <i/> Администраторов <b>{accounts.filter(u=>u.role==='admin').length}</b></span>
 <Button variant="outline" onClick={()=>open('policy')}><KeyRound size={15}/>Правило пароля</Button>
 <Button onClick={()=>open('create')}><Plus size={16}/>Создать</Button></div>
 {notice&&<div className="pa-notice" role="status">{notice}<button aria-label="Закрыть сообщение" onClick={()=>announce('')}><X size={16}/></button></div>}
 <section style={{'--pa-cols':['minmax(135px,1.35fr)',...shown.map(x=>x[2]),'36px'].join(' ')}}>
 <div className="pa-tools">
 <div className="sh-search"><Search size={16}/><input aria-label="Поиск пользователей" placeholder="Логин, ID или Telegram" value={term} onChange={e=>{search(e.target.value);move(0)}}/>{term&&<button aria-label="Очистить поиск" onClick={()=>{search('');move(0)}}><X size={15}/></button>}</div>
 <Filter label="Роль" value={group} set={v=>{filter(v);move(0)}} options={[['all','Все роли'],['admin','Администратор'],['user','Пользователь']]}/>
 <Filter label="Состояние" value={state} set={v=>{select(v);move(0)}} options={[['all','В панели'],['Активна','Активна'],['Отключена','Отключена'],['Вход отключён','Вход отключён'],['Смена пароля','Смена пароля']]}/>
 <div className="pa-sort"><Filter label="Сортировка" value={order} options={orders} set={v=>{sort(v);move(0)}}/><button aria-label="Обратить сортировку" title="Обратить сортировку" aria-pressed={reverse} onClick={()=>{flip(!reverse);move(0)}}><ArrowDownUp size={15}/></button></div>
 <DropdownMenu><DropdownMenuTrigger asChild><button className="pa-columns" title="Столбцы" aria-label="Столбцы"><Columns3 size={16}/></button></DropdownMenuTrigger>
 <DropdownMenuContent align="end" className="pa-menu">{fields.map(([id,label])=><DropdownMenuItem key={id} onSelect={e=>{e.preventDefault();toggleCol(id)}}><input readOnly tabIndex={-1} type="checkbox" checked={cols.includes(id)}/>{label}</DropdownMenuItem>)}</DropdownMenuContent></DropdownMenu>
 </div>
 {loadError?<div className="pa-empty" role="alert">Список не загрузился<Button variant="outline" onClick={onReload}>Повторить</Button></div>:loading?<div className="pa-empty" role="status">Загрузка пользователей…</div>:!matches.length?<div className="pa-empty"><Search/>{accounts.length?'Никого не нашли':'Пока нет учётных записей'}{!!accounts.length&&<Button variant="outline" onClick={reset}>Сбросить фильтры</Button>}</div>:<>
 <div className="pa-line pa-head" aria-hidden="true"><span>Учётная запись</span>{shown.map(([k,label])=><span key={k}>{label}</span>)}</div>
 {matches.slice(start,start+pageSize).map(u=>{
 const me=u.id===currentUserId,admin=u.role==='admin'
 const values={
 role:role(u),login:dateLabel(u.panel_last_login),created:dateLabel(u.created_at),
 sessions:<button className="pa-session" aria-label={'Сессии '+u.username} onClick={()=>open('security',u)}><Monitor size={14}/>{sessions?active(u).length:'—'}</button>,
 two:<span className="pa-2fa" data-on={!!u.totp_enabled}>{u.totp_enabled?'Вкл.':'Выкл.'}</span>,
 telegram:<span title={u.telegram_id||undefined}>{u.telegram_id?'Привязан':'Нет'}</span>,
 state:<span className="pa-badge" data-status={status(u)}>{status(u)}</span>}
 return <div className="pa-line pa-account" key={u.id}>
 <button className="pa-name" onClick={()=>open('edit',u)}><span className="pa-avatar" data-admin={admin}>{admin?<ShieldCheck size={18}/>:u.username[0]?.toUpperCase()}</span><span><b>{u.username}</b><small>ID {u.id}{me?' · Вы':''}</small></span></button>
 {shown.map(([id,label])=><div className={'pa-value pa-v-'+id} key={id}><small>{label}</small>{values[id]}</div>)}
 <AccountActions u={u} me={me} open={open} provisioning={provisioning} available={revocable(u).length}/>
 </div>})}

 <footer><span>{start+1}–{Math.min(start+pageSize,matches.length)} из {matches.length}</span>
 <button aria-label="Предыдущая страница" disabled={!index} onClick={()=>move(index-1)}><ChevronLeft size={17}/></button>
 <span>{index+1} / {pages}</span>
 <button aria-label="Следующая страница" disabled={index+1===pages} onClick={()=>move(index+1)}><ChevronRight size={17}/></button></footer></>}
 </section>
 {provisioning&&<p className="pa-link">Конфигурации VPN и квоты <Link to="/users">Абоненты <ArrowUpRight size={14}/></Link></p>}
 {mode&&<Dialog open onOpenChange={v=>{if(!v)open()}}><DialogContent className="pf-dialog pa-dialog">
 <DialogTitle>{mode==='access'?(source.panel_login_enabled?'Отключить вход?':'Разрешить вход?'):mode==='reset'?'Сбросить пароль':mode==='end'?'Завершить сессии?':creating?'Новая учётная запись':editing?source.username:mode==='policy'?'Правило смены пароля':'Удалить пользователя?'}</DialogTitle>
 <DialogDescription>{editing?'ID '+source.id+(self?' · Ваша учётная запись':' · Права доступа к панели'):creating?'Доступ к панели без создания VPN-конфигов.':mode==='policy'?'Общее правило для паролей, которые назначает администратор.':'Учётная запись · '+source.username}</DialogDescription>
 <form onSubmit={save}>
 {editing&&<nav className="pa-tabs">{[['main','Основное'],['security','Безопасность'],['history','История']].map(([key,title])=><button type="button" aria-pressed={tab===key} key={key} onClick={()=>{choose(key);end(null);fail('')}}>{title}</button>)}</nav>}
 {mode==='delete'?<>
 <div className="pa-warn"><AlertTriangle size={17}/><span>Связанных VPN-конфигов · <b>{total}</b>{total>0&&(hasPlan?' · Есть план':' · Без плана')}</span></div>
 <div className="pa-choices">{[
 ...(source.is_active?[['pause','Отключить учётную запись','Сохранить данные и завершить сеансы.']]:[]),
 ...(!hasPlan&&total?[['transfer','Передать конфиги мне','Удалить запись, сохранить конфиги у администратора.']]:[]),
 ['remove',total?'Удалить вместе с конфигами':'Удалить учётную запись',total&&hasPlan?PANEL_USER_DELETE_CONFIG_WARNING:'Действие нельзя отменить.']
 ].map(([id,title,desc])=><label key={id}><input type="radio" name="delete-choice" checked={choice===id} onChange={()=>decide(id)}/><span><b>{title}</b><small>{desc}</small></span></label>)}</div>
 </>:mode==='access'?<p>{source.panel_login_enabled?'Действующие веб-сессии завершатся. Вернуть вход можно через фильтр «Вход отключён».':source.is_active?'Пользователь снова сможет войти в панель.':'Вход будет разрешён, но для авторизации нужно также активировать запись.'}</p>
 :mode==='end'?<p>Завершить сеансы пользователя «{source.username}» · {revoked.length}? {self&&'Ваш текущий сеанс сохранится.'}</p>
 :editing&&tab==='history'?<AccountsHistory account={source}/>
 :mode==='policy'?
<Option title="Смена пароля при первом входе" hint="Для новых записей и после сброса пароля. До смены пароля доступен только Mini App." value={required} change={requireChange} disabled={typeof policy!=='boolean'||busy}/>:<>
 {(creating||tab==="main")&&<>
 {creating&&<label>Логин<Input value={draft.username} autoComplete="off" placeholder="Например, operator" onChange={e=>patch({username:e.target.value})}/></label>}
 <fieldset><legend>Роль</legend><div className="pa-roles">{[['user','Пользователь',UserRound],['admin','Администратор',ShieldCheck]].map(([id,title,Icon])=><button type="button" disabled={onlyAdmin&&id==='user'} aria-pressed={draft.role===id} key={id} onClick={()=>patch({role:id})}><Icon size={15}/>{title}</button>)}</div></fieldset>
 {onlyAdmin?<p>Снять роль последнего активного администратора нельзя.</p>:draft.role==='admin'&&source.role!=='admin'?<p className="pa-warn">Администратор получит доступ к управлению всей панелью.</p>:self&&draft.role!=='admin'?<p className="pa-warn">Вы потеряете доступ к управлению панелью.</p>:null}
 {editing&&<><label>Telegram ID<Input inputMode="numeric" placeholder="Без привязки" value={draft.telegram_id} onChange={e=>patch({telegram_id:e.target.value})}/></label>
 <p>Очистите поле, чтобы снять привязку.</p>
 <Option title="Активная запись" hint="При отключении завершатся активные сессии." value={draft.is_active} disabled={self||busy} change={v=>patch({is_active:v})}/>
 <Option title="Вход в панель" hint={self?'Свой вход и активность отключить нельзя.':'Разрешить вход под этим логином.'} value={draft.panel_login_enabled} disabled={self||busy} change={v=>{patch({panel_login_enabled:v});if(!v)password('')}}/>
 {hides&&<p className="pa-warn">После сохранения ищите запись в фильтре «Вход отключён».</p>}</>}
 </>}
 {editing&&tab==='security'&&<>
 <div className="pa-fact"><ShieldCheck size={16}/> Двухфакторная защита <b>{source.totp_enabled?'Включена':'Выключена'}</b></div>
 <div className="pa-fact">Последний вход <b>{dateLabel(source.panel_last_login)}</b></div>
 <div className="pa-fact">Запись создана <b>{dateLabel(source.created_at)}</b></div>
 </>}

 {(creating||tab==='security')&&<> {self?<Link className="pa-profile" to="/settings/personal">Изменить свой пароль в профиле →</Link>:draft.panel_login_enabled&&<><label>{creating?'Пароль':'Новый пароль'}<span className="pf-secret"><Input autoComplete="new-password" value={pwd} type={visible?'text':'password'} placeholder={creating?'Только тестовые данные':'Оставьте пустым, чтобы не менять'} onChange={e=>{password(e.target.value);fail('')}}/><button type="button" aria-label={visible?'Скрыть пароль':'Показать пароль'} onClick={()=>reveal(!visible)}>{visible?<EyeOff size={16}/>:<Eye size={16}/>}</button></span></label>
 <p>Демо не хранит пароли.{policy===true?' При первом входе потребуется смена пароля.':''}</p></>}
 </>}
 {editing&&tab==='security'&&<div className="pa-sessions"><b>Веб-сессии</b>
 {sessions===false?<p>Не удалось загрузить сеансы.</p>:!sessions?<p>Загрузка…</p>:!active(source).length?<p>Нет активных сессий</p>:active(source).map(x=><div key={x.session_id}><span>{x.user_agent}<small>{x.remote_addr} · {dateLabel(x.last_seen_at)}</small></span>{x.is_current?<small>Текущая</small>:<button type="button" disabled={busy} onClick={()=>end(x)}>Завершить</button>}</div>)}
 {ending&&<div>Завершить сеанс {ending.user_agent}?<button type="button" onClick={()=>end(null)}>Нет</button><button type="button" disabled={busy} onClick={()=>confirmEnd([ending])}>Да</button></div>}</div>}
 </>}
 {mode==='policy'&&policy==='error'&&<p role="alert">Не удалось загрузить правило.</p>}
 {issue&&<p role="alert">{issue}</p>}
 <footer><Button type="button" disabled={busy} variant="outline" onClick={()=>open()}>Отмена</Button>
 <Button type="submit" variant={mode==='delete'&&choice!=='pause'?'destructive':'default'} disabled={busy||(mode==='delete'&&!choice)||(editing&&!dirty)||(mode==='policy'&&(typeof policy!=='boolean'||required===policy))}>{busy?'Сохранение…':creating?'Создать':mode==='delete'?choice==='pause'?'Отключить':choice==='transfer'?'Передать и удалить':'Удалить':mode==='access'?source.panel_login_enabled?'Отключить':'Разрешить':mode==='end'?'Завершить':mode==='reset'?'Сбросить':'Сохранить'}</Button></footer>
 </form></DialogContent></Dialog>}
 </div>
}
