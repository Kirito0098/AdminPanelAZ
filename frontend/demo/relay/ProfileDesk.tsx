// Standalone Relay preview. Never invoke WebAuthn, send chat messages or retain passwords.
import {useEffect,useState} from 'react'
import {Moon,Sun,SlidersHorizontal,Clock3,ShieldCheck,KeyRound,Fingerprint,Send,CalendarClock,Smartphone,ChevronRight,Eye,EyeOff,Pencil,Trash2,Copy,Plus,UserRound} from 'lucide-react'
import {useTimezone} from '@/context/TimezoneContext'
import {useAuth} from '@/context/AuthContext'
import {useFeatureModules} from '@/context/FeatureModulesContext'
import {updateSettings,getTelegramBotInfo} from '@/api/client'
import {newPasswordError} from '@/lib/passwordPolicy'
import {useIntervalWhenVisible} from '@/hooks/useIntervalWhenVisible'
import {Dialog,DialogContent,DialogTitle,DialogDescription} from '@/components/ui/dialog'
import {Button} from '@/components/ui/button'
import {Input} from '@/components/ui/input'
import {Select,SelectContent,SelectItem,SelectTrigger,SelectValue} from '@/components/ui/select'

const days=['Воскресенье','Понедельник','Вторник','Среда','Четверг','Пятница','Суббота']
const profiles=new Map()
function Box({icon:Icon,title,extra,children}){
 return <section><header><Icon size={17}/><h2>{title}</h2>{extra}</header><div className="pf-body">{children}</div></section>
}
function Row({icon:Icon,title,hint,onClick,active}){
 return <button className="pf-row" onClick={onClick}><Icon size={17}/><span><b>{title}</b><small data-ok={active}>{hint}</small></span><ChevronRight size={16}/></button>
}
function Secret({label,value,set,code=false}){
 const [show,toggle]=useState(false)
 return <label>{label}<span className="pf-secret"><Input autoComplete="off" type={show||code?'text':'password'} value={value} onChange={e=>set(e.target.value)} placeholder={code?'123456':'Только тестовые данные'}/>{!code&&<button type="button" aria-label={(show?'Скрыть':'Показать')+' · '+label} onClick={()=>toggle(!show)}>{show?<EyeOff size={16}/>:<Eye size={16}/>}</button>}</span></label>
}
export default function ProfileDesk({theme,onThemeChange}){
 const {user,refreshUser}=useAuth()
 const [message,success]=useState('')
 const [bot,setBot]=useState('')
 const [expires,expire]=useState(0),[seconds,remain]=useState(0)
 const command='/link DEMO-'+String(expires).slice(-5)
 useEffect(()=>{
  if(!message)return
  const timer=setTimeout(()=>success(''),2400)
  return ()=>clearTimeout(timer)
 },[message])
 useEffect(()=>{
  if(!expires)return
  const timer=setInterval(()=>remain(Math.max(0,Math.ceil((expires-Date.now())/1000))),1000)
  return ()=>clearInterval(timer)
 },[expires])
 const {isEnabled}=useFeatureModules()
 const {timeZone,effectiveTimeZone,browserTimeZone,options,setTimeZone}=useTimezone()
 const [now,tick]=useState(()=>new Date())
 useIntervalWhenVisible(()=>tick(new Date()),15000,{runOnMount:true})
 const telegram=isEnabled('telegram')
 useEffect(()=>{
  if(telegram)getTelegramBotInfo().then(x=>setBot(x.bot_username||'')).catch(()=>setBot(''))
 },[telegram])
 const admin=user?.role==='admin',linked=!!user?.telegram_id
 const [profile,render]=useState(()=>profiles.get(user.id)||{two:false,keys:[{id:1,name:'Ноутбук',created:'Добавлен 24 декабря',last:'Последний вход 28 декабря'}],batch:0})
 function patch(data){if('two' in data)void updateSettings({relay_totp:data.two}).then(()=>refreshUser());const next={...profile,...data};profiles.set(user.id,next);render(next)}
 const [mode,setMode]=useState(''),[busy,wait]=useState(false),[issue,fail]=useState('')
 const [current,old]=useState(''),[next,change]=useState(''),[repeat,confirm]=useState(''),[code,verify]=useState('')
 const [target,pick]=useState(null),[name,rename]=useState('')
 const [daily,setDaily]=useState(''),[weekly,setWeekly]=useState(''),[day,setDay]=useState('1')
 const codes=Array.from({length:6},(_,i)=>'DEMO-'+profile.batch+'-'+(i+1))
 const dailyTime=user.noc_daily_time||'',weeklyTime=user.noc_weekly_time||'',dow=String(user.noc_weekly_dow||'1')
 function open(id='',key=null){
  if(busy)return
  if(id==='pair'){expire(Date.now()+300000);remain(300)}else expire(0)
  if(id)success('')
  fail('');old('');change('');confirm('');verify('');pick(key);rename(key?.name||'')
  setDaily(dailyTime||'11:00');setWeekly(weeklyTime||'12:00');setDay(dow);setMode(id)
 }
 async function copy(value){
  try{await navigator.clipboard.writeText(value);success('Скопировано')}catch{fail('Выделите текст и скопируйте вручную.')}
 }
 async function save(values,msg){
  wait(true)
  try{await updateSettings(values);await refreshUser();open();success(msg)}
  catch{fail('Не удалось сохранить. Проверьте значения и повторите попытку.')}
  finally{wait(false)}
 }
 const titles={
  password:['Изменить пароль','Сохранить пароль'],setup:['Двухфакторная защита','Продолжить'],verify:['Код из приложения','Подтвердить и включить'],
  two:['Двухфакторная защита','Готово'],disable:['Отключить второй фактор?','Отключить'],renew:['Заменить резервные коды?','Заменить коды'],codes:['Резервные коды','Готово'],
  keys:['Ключи входа','Готово'],add:['Новый ключ входа','Добавить ключ'],rename:['Название ключа','Сохранить'],remove:['Удалить ключ?','Удалить'],
  bot:['Бот Telegram','Готово'],unlink:['Отвязать Telegram?','Отвязать'],link:['Привязка Telegram','Получить код'],pair:['Подтверждение привязки','Имитировать привязку'],
  daily:['Ежедневная сводка','Сохранить'],weekly:['Недельный отчёт','Сохранить']
 }
 const schedule=['daily','weekly'].includes(mode),keyAction=['add','rename','remove'].includes(mode)
 function submit(e){
  e.preventDefault();if(busy)return
  fail('')
  if(mode==='password'){
   const message=!current?'Укажите текущий пароль':newPasswordError(next,repeat)
   if(message)return fail(message)
   patch({changed:true});success('Демо · смена пароля проверена');return open()
  }
  if(mode==='setup')return open('verify')
  if(['verify','renew','disable'].includes(mode)){
   if(code!=='123456'&&!(mode!=='verify'&&codes.includes(code)))return fail('Введите тестовый код 123456.')
   if(mode==='disable'){patch({two:false});return open()}
   patch({two:true,batch:profile.batch+1});return open('codes')
  }
  if(keyAction){
   if(mode!=='remove'&&!name.trim())return fail('Введите название ключа.')
   const keys=mode==='add'?[...profile.keys,{id:Date.now(),name:name.trim(),created:'Добавлен сейчас',last:'Ещё не использован'}]:mode==='remove'?profile.keys.filter(k=>k.id!==target.id):profile.keys.map(k=>k.id===target.id?{...k,name:name.trim()}:k)
   patch({keys});return open('keys')
  }
  if(mode==='link')return current?open('pair'):fail('Введите вымышленный пароль для демо.')
  if(mode==='pair'&&Date.now()>=expires)return fail('Срок действия истёк. Получите новый код.')
  if(mode==='pair'||mode==='unlink')return save({relay_telegram:mode==='pair'},mode==='pair'?'Демо · Telegram привязан':'Демо · Telegram отвязан')
  if(schedule){
   if(!(mode==='daily'?daily:weekly))return fail('Укажите время.')
   return save(mode==='daily'?{noc_daily_time:daily}:{noc_weekly_time:weekly,noc_weekly_dow:day},'Расписание сохранено')
  }
  open()
 }
 const cancel=()=>open(keyAction?'keys':['disable','renew'].includes(mode)?'two':'')
 const count=profile.keys.length
 const back=['two','codes','keys','bot'].includes(mode)
 return <div className="pf-grid">
 <span role="status" className="pf-feedback">{!mode&&message}</span>
 <Box title="Интерфейс" icon={SlidersHorizontal} extra={<time><Clock3 size={14}/>{now.toLocaleTimeString('ru-RU',{timeZone:effectiveTimeZone,hour:'2-digit',minute:'2-digit'})}</time>}>
 <div className="pf-fields"><fieldset><legend>Тема</legend><div className="pf-themes">{[['light','Светлая',Sun],['dark','Тёмная',Moon]].map(([v,label,Icon])=><label key={v} data-selected={v===theme}><input className="sr-only" type="radio" name="panel-theme" checked={v===theme} onChange={()=>onThemeChange(v)}/><Icon size={16}/>{label}</label>)}</div></fieldset>
 <div><label htmlFor="timezone-select">Часовой пояс</label>
 <Select value={timeZone||'auto'} onValueChange={v=>setTimeZone(v==='auto'?'':v)}><SelectTrigger id="timezone-select"><SelectValue/></SelectTrigger><SelectContent><SelectItem value="auto">Как в браузере · {browserTimeZone}</SelectItem>{options.map(x=><SelectItem key={x.value} value={x.value}>{x.label}</SelectItem>)}</SelectContent></Select></div></div>
 </Box>
 <Box title="Вход и безопасность" icon={ShieldCheck}>
 <Row icon={KeyRound} title="Пароль" hint={profile.changed?'Изменён в демо':'Сменить пароль панели'} onClick={()=>open('password')}/>
 <Row icon={Smartphone} title="Двухфакторная защита" active={profile.two} hint={profile.two?'Включена · осталось 6 резервных кодов':'Выключена · настроить 2FA'} onClick={()=>open(profile.two?'two':'setup')}/>
 <Row icon={Fingerprint} title="Ключи входа" hint={count?count===1?profile.keys[0].name:'Ключей в профиле · '+count:'Добавить ключ или биометрию'} onClick={()=>open('keys')}/>
 </Box>
 {admin&&<Box icon={CalendarClock} title="Сводки NOC" extra={<small>{effectiveTimeZone}</small>}>
 <Row icon={Clock3} title="Ежедневная сводка" hint={dailyTime||'По системному расписанию'} onClick={()=>open('daily')}/>
 <Row icon={CalendarClock} title="Недельный отчёт" hint={weeklyTime?days[Number(dow)]+' · '+weeklyTime:'По системному расписанию'} onClick={()=>open('weekly')}/>
 </Box>}
 {telegram&&<Box icon={Send} title="Telegram" extra={<small data-ok={linked}>{linked?'Привязан':'Не привязан'}</small>}>
 <div className="pf-tg"><span><UserRound size={17}/><b>{linked?'ID '+user.telegram_id:'Личный аккаунт'}</b></span>
 <p>{linked?'Бот узнаёт ваш аккаунт и может отправлять личные сводки.':'Привяжите аккаунт, чтобы получать сообщения от бота.'}</p>
 <div className="pf-buttons">{bot&&<Button variant="outline" size="sm" onClick={()=>open('bot')}>@{bot}</Button>}<Button variant="outline" size="sm" onClick={()=>open(linked?'unlink':'link')}>{linked?'Отвязать':'Привязать Telegram'}</Button></div></div></Box>}
 {mode&&<Dialog open onOpenChange={v=>{if(!v)open()}}><DialogContent className="pf-dialog">
 <DialogTitle>{titles[mode][0]}</DialogTitle>
 <DialogDescription>{schedule?'Время по вашему часовому поясу · '+effectiveTimeZone:mode==='password'||mode==='setup'||mode==='disable'||mode==='renew'?'Демо. Используйте вымышленные данные. Пароли не сохраняются.':mode==='keys'||keyAction?'Демо · ключи на устройстве не изменяются.':mode==='bot'||mode==='link'||mode==='pair'||mode==='unlink'?'Демо · сообщения в Telegram не отправляются.':'Демо · используйте только тестовые коды.'}</DialogDescription>
 <form onSubmit={submit}>
 {['password','setup','disable','renew'].includes(mode)&&<Secret label={mode==='password'?'Текущий пароль':'Текущий пароль, если задан'} value={current} set={old}/>}
 {mode==='password'&&<><Secret label="Новый пароль" value={next} set={change}/><Secret label="Повторите пароль" value={repeat} set={confirm}/><p>Для проверки формы достаточно четырёх символов.</p></>}
 {mode==='verify'&&<><p>В панели здесь появятся QR-код и ключ для ручной настройки. Для проверки демо введите 123456.</p><div className="pf-copy">DEMO ONLY<Button type="button" size="sm" variant="outline" onClick={()=>copy('DEMO ONLY')}>Копировать</Button></div></>}
 {mode==='renew'&&<p>Прежние резервные коды перестанут действовать.</p>}
 {mode==='disable'&&<p>При следующем входе второй фактор не потребуется.</p>}
 {['verify','disable','renew'].includes(mode)&&<Secret code label="Код из приложения · в демо 123456" value={code} set={verify}/>}
 {mode==='two'&&<><p>Защита включена. Осталось 6 резервных кодов.</p><Button type="button" variant="outline" onClick={()=>open('renew')}>Заменить резервные коды</Button><Button type="button" variant="outline" onClick={()=>open('disable')}>Отключить защиту</Button></>}
 {mode==='codes'&&<><p>Сохраните коды до закрытия окна. Повторно увидеть их нельзя.</p><div className="pf-codes">{codes.map(k=><code key={k}>{k}</code>)}</div><Button type="button" variant="outline" onClick={()=>copy(codes.join('\n'))}><Copy size={15}/>Скопировать коды</Button></>}
 {mode==='keys'&&<>{!count&&<p>Ключей пока нет.</p>}{profile.keys.map(k=><div key={k.id} className="pf-key"><span><b>{k.name}</b><small>{k.created} · {k.last}</small></span>{[['rename','Переименовать',Pencil],['remove','Удалить',Trash2]].map(([id,t,Icon])=><Button type="button" key={id} size="icon" variant="ghost" aria-label={t+' · '+k.name} onClick={()=>open(id,k)}><Icon size={16}/></Button>)}</div>)}<Button type="button" variant="outline" onClick={()=>open('add')}><Plus size={16}/>Добавить ключ</Button></>}
 {['add','rename'].includes(mode)&&<label>Название устройства<Input placeholder="Например, рабочий телефон" maxLength={60} value={name} onChange={e=>rename(e.target.value)}/></label>}
 {mode==='remove'&&<p>Вход с ключом «{target.name}» станет недоступен.</p>}
 {mode==='unlink'&&<p>Бот перестанет узнавать аккаунт {user.telegram_id} до следующей привязки.</p>}
 {mode==='bot'&&<p>@{bot} · {linked?'Аккаунт привязан к профилю '+user.username:'Сначала привяжите личный аккаунт'}. В автономной версии переход во внешний чат отключён.</p>}
 {mode==='link'&&<><p>Для привязки к боту @{bot||'demo'} используйте вымышленный пароль.</p><Secret label="Текущий пароль" value={current} set={old}/></>}
 {mode==='pair'&&<><p>{seconds?'Тестовая команда действует ещё '+seconds+' сек.':'Срок действия истёк'}</p><div className="pf-copy">{command}<Button type="button" size="sm" variant="outline" disabled={!seconds} onClick={()=>copy(command)}>Копировать</Button></div><Button type="button" variant="outline" onClick={()=>open('link')}>Новый код</Button></>}
 {schedule&&<>{!timeZone&&<p>Сейчас используется пояс браузера. Для точного времени сводок выберите часовой пояс в профиле.</p>}
 {mode==='weekly'&&<label>День недели<Select value={day} onValueChange={setDay}><SelectTrigger><SelectValue/></SelectTrigger><SelectContent>{days.map((d,i)=><SelectItem value={String(i)} key={d}>{d}</SelectItem>)}</SelectContent></Select></label>}
 <label>Время отправки<Input type="time" value={mode==='daily'?daily:weekly} onChange={e=>(mode==='daily'?setDaily:setWeekly)(e.target.value)}/></label></>}
 {issue&&<p role="alert">{issue}</p>}
 {message&&<small role="status">{message}</small>}
 <footer>{!back&&<Button disabled={busy} type="button" variant="outline" onClick={cancel}>Отмена</Button>}<Button type="submit" disabled={busy||(mode==="pair"&&!seconds)} variant={['disable','remove','unlink'].includes(mode)?'destructive':'default'}>{busy?'Сохранение…':titles[mode][1]}</Button></footer>
 </form></DialogContent></Dialog>}
 </div>
}
