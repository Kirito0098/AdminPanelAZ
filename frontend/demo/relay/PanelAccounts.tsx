import {useEffect,useState} from 'react'
import {Link} from 'react-router-dom'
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
 const [term,search]=useState(''),[group,filter]=useState('all'),[state,select]=useState('all'),[page,move]=useState(0)
 const [mode,show]=useState(''),[source,pick]=useState(blank),[draft,set]=useState(blank)
 const [pwd,password]=useState(''),[visible,reveal]=useState(false),[busy,wait]=useState(false),[issue,fail]=useState(''),[notice,announce]=useState('')
 const [policy,setPolicy]=useState(null),[required,requireChange]=useState(false)
 const self=source.id===currentUserId
 const canDemote=users.some(u=>u.id!==source.id&&u.role==='admin'&&u.is_active)
 const onlyAdmin=source.role==='admin'&&!canDemote
 const accounts=users.filter(u=>u.role==='admin'||u.panel_login_enabled)
 const q=term.trim().toLowerCase()
 const matches=accounts.filter(u=>(group==='all'||group===u.role)&&(state==='all'||state===status(u))&&(!q||[u.username,u.telegram_id,role(u),'ID '+u.id].join(' ').toLowerCase().includes(q)))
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
  const u={...account,telegram_id:account.telegram_id||''}
  pick(u);set(u);password('');reveal(false);fail('');show(next);requireChange(policy===true)
  if(next)announce('')
 }
 function patch(values){set(d=>({...d,...values}));fail('')}
 function reset(){search('');filter('all');select('all');move(0)}
 async function save(e){
  e.preventDefault()
  if(busy)return
  const login=draft.username.trim(),tg=draft.telegram_id.trim()
  if(creating&&!login)return fail('Введите логин.')
  if(creating&&users.some(x=>x.username.toLowerCase()===login.toLowerCase()))return fail('Этот логин уже занят.')
  if(creating||editing&&pwd){
   const msg=newPasswordError(pwd.trim())
   if(msg)return fail(msg)
  }
  if(editing&&tg){
   if(!/^\d+$/.test(tg))return fail('Telegram ID должен содержать только цифры.')
   if(users.some(x=>x.id!==source.id&&String(x.telegram_id)===tg))return fail('Этот Telegram ID уже привязан к другой записи.')
  }
  wait(true);fail('')
  try{
   let message=''
   if(mode==='policy'){
    const result=await updateSelfServiceLimits({require_password_change:required})
    setPolicy(!!result.require_password_change);message='Правило смены пароля сохранено.'
   }else if(mode==='delete'){
    await deleteProvisionedUser(source.id);message='Учётная запись «'+login+'» удалена из демо.'
   }else if(creating){
    await createUser({username:login,password:pwd.trim(),role:draft.role})
    reset();search(login);message='Создана учётная запись «'+login+'».'
   }else{
    const payload={role:draft.role,is_active:draft.is_active,panel_login_enabled:draft.panel_login_enabled,telegram_id:tg}
    if(pwd)payload.password=pwd.trim()
    await updateUser(source.id,payload)
    message=hides?'Вход для «'+login+'» выключен. Запись скрыта из списка.'+(provisioning?' Вернуть вход можно в «Абонентах».':''):'Изменения для «'+login+'» сохранены.'
    if(self)await refreshUser()
   }
   if(mode!=='policy')onReload()
   open();announce(message)
  }catch(err){fail(err.message||'Не удалось сохранить данные. Повторите попытку.')}
  finally{wait(false)}
 }
 return <div className="pa">
 <div className="pa-top"><span><b>{accountCount(accounts.length)}</b> <i/> Администраторов <b>{accounts.filter(u=>u.role==='admin').length}</b></span>
 <Button variant="outline" onClick={()=>open('policy')}><KeyRound size={15}/>Правило пароля</Button>
 <Button onClick={()=>open('create')}><Plus size={16}/>Создать</Button></div>
 {notice&&<div className="pa-notice" role="status">{notice}<button aria-label="Закрыть сообщение" onClick={()=>announce('')}><X size={16}/></button></div>}
 <section>
 <div className="pa-tools">
 <div className="sh-search"><Search size={16}/><input aria-label="Поиск пользователей" placeholder="Логин, ID или Telegram" value={term} onChange={e=>{search(e.target.value);move(0)}}/>{term&&<button aria-label="Очистить поиск" onClick={()=>{search('');move(0)}}><X size={15}/></button>}</div>
 <Filter label="Роль" value={group} set={v=>{filter(v);move(0)}} options={[['all','Все роли'],['admin','Администратор'],['user','Пользователь']]}/>
 <Filter label="Состояние" value={state} set={v=>{select(v);move(0)}} options={[['all','Все состояния'],['Активна','Активна'],['Отключена','Отключена'],['Вход закрыт','Вход закрыт'],['Смена пароля','Смена пароля']]}/>
 </div>
 {loadError?<div className="pa-empty" role="alert">Список не загрузился<Button variant="outline" onClick={onReload}>Повторить</Button></div>:loading?<div className="pa-empty" role="status">Загрузка пользователей…</div>:!matches.length?<div className="pa-empty"><Search/>{accounts.length?'Никого не нашли':'Пока нет учётных записей'}{!!accounts.length&&<Button variant="outline" onClick={reset}>Сбросить фильтры</Button>}</div>:<>
 <div className="pa-line pa-head" aria-hidden="true"><span>Учётная запись</span><span>Роль</span><span>Telegram ID</span><span>Состояние</span></div>
 {matches.slice(start,start+pageSize).map(u=>{
 const me=u.id===currentUserId,admin=u.role==='admin'
 return <div className="pa-line pa-account" key={u.id}>
 <button className="pa-name" onClick={()=>open('edit',u)}><span className="pa-avatar" data-admin={admin}>{admin?<ShieldCheck size={18}/>:u.username[0]?.toUpperCase()}</span><span><b>{u.username}</b><small>ID {u.id}{me?' · Вы':''}</small></span></button>
 <span className="pa-role">{role(u)}</span><span className="pa-tg">{u.telegram_id||'—'}</span>
 <span className="pa-badge" data-status={status(u)}>{status(u)}</span>
 <div className="pa-actions"><button title="Изменить" aria-label={'Изменить '+u.username} onClick={()=>open('edit',u)}><Pencil size={15}/></button>
 {!me&&<button className="pa-remove" title="Удалить" aria-label={'Удалить '+u.username} onClick={()=>open('delete',u)}><Trash2 size={15}/></button>}</div>
 </div>})}
 <footer><span>{start+1}–{Math.min(start+pageSize,matches.length)} из {matches.length}</span>
 <button aria-label="Предыдущая страница" disabled={!index} onClick={()=>move(index-1)}><ChevronLeft size={17}/></button>
 <span>{index+1} / {pages}</span>
 <button aria-label="Следующая страница" disabled={index+1===pages} onClick={()=>move(index+1)}><ChevronRight size={17}/></button></footer></>}
 </section>
 {provisioning&&<p className="pa-link">Конфигурации VPN и квоты <Link to="/users">Абоненты <ArrowUpRight size={14}/></Link></p>}
 {mode&&<Dialog open onOpenChange={v=>{if(!v)open()}}><DialogContent className="pf-dialog pa-dialog">
 <DialogTitle>{creating?'Новая учётная запись':editing?source.username:mode==='policy'?'Правило смены пароля':'Удалить пользователя?'}</DialogTitle>
 <DialogDescription>{editing?'ID '+source.id+(self?' · Ваша учётная запись':' · Права доступа к панели'):creating?'Доступ к панели без создания VPN-конфигов.':mode==='policy'?'Общее правило для паролей, которые назначает администратор.':'Учётная запись «'+source.username+'» будет удалена.'}</DialogDescription>
 <form onSubmit={save}>
 {mode==='delete'?<div className="pa-warn"><AlertTriangle size={17}/><span>{PANEL_USER_DELETE_CONFIG_WARNING} В демо меняются только локальные данные.</span></div>:mode==='policy'?<Option title="Смена пароля при первом входе" hint="Для новых записей и после сброса пароля. До смены пароля доступен только Mini App." value={required} change={requireChange} disabled={typeof policy!=='boolean'||busy}/>:<>
 {creating&&<label>Логин<Input value={draft.username} autoComplete="off" placeholder="Например, operator" onChange={e=>patch({username:e.target.value})}/></label>}
 <fieldset><legend>Роль</legend><div className="pa-roles">{[['user','Пользователь',UserRound],['admin','Администратор',ShieldCheck]].map(([id,title,Icon])=><button type="button" disabled={onlyAdmin&&id==='user'} aria-pressed={draft.role===id} key={id} onClick={()=>patch({role:id})}><Icon size={15}/>{title}</button>)}</div></fieldset>
 {onlyAdmin?<p>Снять роль последнего активного администратора нельзя.</p>:draft.role==='admin'&&source.role!=='admin'?<p className="pa-warn">Администратор получит доступ к управлению всей панелью.</p>:self&&draft.role!=='admin'?<p className="pa-warn">Вы потеряете доступ к управлению панелью.</p>:null}
 {editing&&<><label>Telegram ID<Input inputMode="numeric" placeholder="Без привязки" value={draft.telegram_id} onChange={e=>patch({telegram_id:e.target.value})}/></label>
 <p>Очистите поле, чтобы снять привязку.</p>
 <Option title="Активная запись" hint="При отключении завершатся активные сессии." value={draft.is_active} disabled={self||busy} change={v=>patch({is_active:v})}/>
 <Option title="Вход в панель" hint={self?'Свой вход и активность отключить нельзя.':'Разрешить вход под этим логином.'} value={draft.panel_login_enabled} disabled={self||busy} change={v=>{patch({panel_login_enabled:v});if(!v)password('')}}/>
 {hides&&<p className="pa-warn">После сохранения запись исчезнет из этого списка.{provisioning?' Вернуть вход можно в «Абонентах».':''}</p>}</>}
 {self?<Link className="pa-profile" to="/settings/personal">Изменить свой пароль в профиле →</Link>:draft.panel_login_enabled&&<><label>{creating?'Пароль':'Новый пароль'}<span className="pf-secret"><Input autoComplete="new-password" value={pwd} type={visible?'text':'password'} placeholder={creating?'Только тестовые данные':'Оставьте пустым, чтобы не менять'} onChange={e=>{password(e.target.value);fail('')}}/><button type="button" aria-label={visible?'Скрыть пароль':'Показать пароль'} onClick={()=>reveal(!visible)}>{visible?<EyeOff size={16}/>:<Eye size={16}/>}</button></span></label>
 <p>Демо не хранит пароли.{policy===true?' При первом входе потребуется смена пароля.':''}</p></>}
 </>}
 {mode==='policy'&&policy==='error'&&<p role="alert">Не удалось загрузить правило.</p>}
 {issue&&<p role="alert">{issue}</p>}
 <footer><Button type="button" disabled={busy} variant="outline" onClick={()=>open()}>Отмена</Button>
 <Button type="submit" variant={mode==='delete'?'destructive':'default'} disabled={busy||(editing&&!dirty)||(mode==='policy'&&(typeof policy!=='boolean'||required===policy))}>{busy?'Сохранение…':creating?'Создать':mode==='delete'?'Удалить':'Сохранить'}</Button></footer>
 </form></DialogContent></Dialog>}
 </div>
}
