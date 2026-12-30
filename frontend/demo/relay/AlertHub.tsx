import {useState,useEffect} from 'react'
import {Link,useLocation} from 'react-router-dom'
import {Activity,CalendarClock,History,Send,ShieldCheck,ChevronRight,Wrench,Clock,Users,CheckCircle2,AlertTriangle,ArrowRight} from 'lucide-react'
import {getAlertRules,getAdminNotifySettings,getMonitorSettings,getNodes} from '@/api/client'
import {fetchBellNotifyAdmins} from '@/api/notifications'
import {useUnsavedGuard} from '@/hooks/useUnsavedGuard'
import {useFeatureModules} from '@/context/FeatureModulesContext'
import {useHaReplicaReadonly} from '@/hooks/useHaReplicaReadonly'
import {Button} from '@/components/ui/button'
import {Switch} from '@/components/ui/switch'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {sim,now,time,levels,channels,statuses,assess,deliver,advance,severity,signs} from './alertSimulation'

const tabs={rules:'Правила',people:'Получатели',schedule:'Расписание',history:'История'}
const base='/settings/monitoring',people='/settings/panel_notify'
const names=(o)=>Object.entries(o).map(([v,t])=><option key={v} value={v}>{t}</option>)
const num=(n,a,b)=>Number.isInteger(+n)&&+n>=a&&+n<=b
function Level({value}){return <span className="ah-level" data-level={value}><i/>{levels[value]}</span>}
function CheckRow({label,on,change,disabled=false}){
 return <div className="ah-line">{label}<Switch aria-label={label} checked={on} onCheckedChange={change} disabled={disabled}/></div>
}
function Schedule({ctx,update,locked}){
 const [node,setNode]=useState(''),[duration,setDuration]=useState(60),[text,type]=useState('')
 const [settings,edit]=useState({...sim})
 const bad=!num(settings.limit,1,500)||settings.quiet&&(!settings.from||!settings.to||settings.from===settings.to)||settings.escalate&&(!num(settings.repeat,1,1439)||!num(settings.all,+settings.repeat+1,1440))
 const [saved,note]=useState('')
 const keys=['clock','days','from','to','quiet','urgent','digest','merge','group','limit','recovery','escalate','repeat','all']
 const dirty=keys.some(k=>settings[k]!==sim[k])
 useUnsavedGuard(dirty)
 function patch(k,v){edit({...settings,[k]:v});note('')}
 const toggle=(k,t)=><CheckRow label={t} on={settings[k]} change={v=>patch(k,v)} disabled={locked}/>
 const field=(k,label,t='number')=><label>{label}<input type={t} value={settings[k]} onChange={e=>patch(k,e.target.value)}/></label>
 const server=node||ctx.nodes[0]?.name
 function start(){
  sim.work.unshift({node:server,reason:text.trim(),start:now(),end:now()+duration*60000})
  type('');update('Технические работы начаты в демо.')
 }
 function finish(w){
  w.end=now()
  advance(0,ctx);update('Проверка завершена. Отчёт в истории.')
 }
 return <><div className="ah-cols"><section><h2><CalendarClock/>Тихие часы</h2>
 {toggle('quiet','Приостанавливать доставку')}
 <fieldset disabled={locked||!settings.quiet}>
 <label>Часовой пояс<select value={settings.clock} onChange={e=>patch('clock',e.target.value)}>{names({'Europe/Moscow':'Москва','Asia/Yekaterinburg':'Екатеринбург','Asia/Novosibirsk':'Новосибирск','Asia/Vladivostok':'Владивосток','Europe/Berlin':'Берлин',UTC:'UTC'})}</select></label>
 <label>Дни<select value={settings.days} onChange={e=>patch('days',e.target.value)}>{names({all:'Ежедневно',week:'Будни',weekend:'Выходные'})}</select></label>
 <div className="ah-pair">{field('from','Начало','time')}{field('to','Конец','time')}</div>
 {toggle('urgent','Пропускать критические события')}{toggle('digest','Сводка после тихих часов')}</fieldset>
 <small>День определяется по началу интервала. Сводка попадёт в категорию «Задачи».</small></section>
 <section><h2><ShieldCheck/>Защита от спама</h2>
 {toggle('merge','Объединять повторы за 5 минут')}{toggle('group','Группировать сбои одного узла')}{toggle('recovery','Сообщать о восстановлении')}
 <fieldset disabled={locked}>{field('limit','Лимит за час на канал · 1–500')}</fieldset>
 <h2><Clock/>Эскалация</h2>{toggle('escalate','Напоминать о критических событиях')}
 <fieldset className="ah-pair" disabled={locked||!settings.escalate}>{field('repeat','Повтор через, мин')}{field('all','Всем через, мин')}</fieldset>
 <small>Сначала выбранному получателю, затем всем подписанным администраторам. Восстановление отменяет повторы.</small>
 </section></div>
 <div className="ah-line"><small role="status">{bad?'Проверьте лимит, время и порядок повторов от 1 до 1440 минут.':dirty?'Есть несохранённые настройки':saved||'Настройки действуют в рамках сеанса демо.'}</small><Button disabled={locked||bad||!dirty} onClick={()=>{
  for(const k of keys)sim[k]=['limit','repeat','all'].includes(k)?+settings[k]:settings[k]
  if(!sim.escalate)sim.pending=[]
  edit({...sim});note('Настройки сохранены.');update('')
 }}>Сохранить расписание</Button></div>
 <section><h2><Wrench/>Технические работы</h2><small>На время работ сигналы выбранного узла останутся в истории без доставки. Остальные узлы работают как обычно.</small>
 <fieldset disabled={locked} className="ah-work"><label>Узел<select value={server||''} onChange={e=>setNode(e.target.value)}>{ctx.nodes.map(x=><option key={x.id}>{x.name}</option>)}</select></label>
 <label>Длительность, мин<input type="number" value={duration} onChange={e=>setDuration(e.target.value)}/></label>
 <label>Причина<input maxLength={100} value={text} onChange={e=>type(e.target.value)} placeholder="Обновление узла"/></label>
 <Button disabled={!server||!text.trim()||!num(duration,1,1440)||sim.work.some(w=>w.node===server&&!w.report)} onClick={start}>Начать работы</Button></fieldset>
 {sim.work.map((w,i)=><div key={i} className="ah-line"><div><b>{w.node} · {w.reason}</b><small>{w.report?'Завершено · подавлено событий '+w.count:'До '+time(w.end)}</small></div>{!w.report&&<Button disabled={locked} variant="outline" onClick={()=>finish(w)}>Завершить</Button>}</div>)}</section></>
}

function Routes({ctx,locked,update}){
 return <section><h2><Users/>Доставка по уровню события</h2><small>Дополнительный фильтр демо. Учитываются подписки выше и настройки Telegram. Изменения действуют сразу.</small>
 {Object.entries(sim.routes).map(([k,r])=><div key={k} className="ah-route"><Level value={k}/>
 <select disabled={locked} aria-label={'Получатели · '+levels[k]} value={r.who} onChange={e=>{r.who=e.target.value;update('')}}><option value="all">Все подписанные</option>{ctx.admins.map(a=><option key={a.user_id}>{a.username}</option>)}</select>
 {Object.entries(channels).map(([id,t])=><label key={id}>{t}<Switch aria-label={levels[k]+' · '+t} disabled={locked} checked={r[id]} onCheckedChange={v=>{r[id]=v;update('')}}/></label>)}</div>)}
 </section>
}

function Log({ctx,update,filter,setFilter,locked}){
 const [channel,setChannel]=useState(''),[q,search]=useState('')
 const rows=sim.log.filter(l=>now()-l.at<86400000&&(!filter||l.status===filter)&&(!channel||l.channel===channel)&&[l.name,l.node,l.who,l.reason].join(' ').toLowerCase().includes(q.trim().toLowerCase()))
 return <section><h2><History/>История доставки за 24 часа · {rows.length}</h2>
 <div className="ah-filters"><input aria-label="Поиск по истории" placeholder="Событие, узел или получатель" value={q} onChange={e=>search(e.target.value)}/>
 <select aria-label="Канал" value={channel} onChange={e=>setChannel(e.target.value)}><option value="">Все каналы</option>{names(channels)}</select>
 <select aria-label="Результат" value={filter} onChange={e=>setFilter(e.target.value)}><option value="">Все результаты</option>{names(statuses)}</select></div>
 {!rows.length&&<small>Нет событий с такими параметрами.</small>}
 {rows.map(l=><details key={l.id} className="ah-event"><summary><ChevronRight size={14}/><small>{time(l.at)}</small><b>{l.name}</b><span>{l.who}</span><span>{channels[l.channel]}</span><span data-result={l.status}>{statuses[l.status]}</span></summary>
 <div className="ah-detail"><Level value={l.level}/><span>{l.node||'Панель'} · {l.reason}</span>
 {l.status==='error'&&<Button disabled={locked||l.retried} variant="outline" onClick={()=>{l.retried=true;deliver({...l,step:true},ctx,now(),l.channel);update('Повторная попытка записана в историю.');setFilter('')}}>{l.retried?'Повтор выполнен':'Повторить в демо'}</Button>}</div>
 </details>)}</section>
}

function Probe({ctx,close,update,locked}){
 const options=[...(ctx.settings?['cpu','ram'].map(k=>({name:'Нагрузка '+k.toUpperCase(),threshold:ctx.settings[k+'_threshold'],operator:'gte',enabled:true,event:'high_'+k,cooldown_minutes:ctx.settings.cooldown_minutes})):[]),...ctx.rules]
 const [index,select]=useState(0),[reading,enter]=useState(''),[host,pick]=useState(''),[priority,rank]=useState('')
 const rule=options[index]
 if(!rule)return <DialogHeader><DialogTitle>Нет доступных правил</DialogTitle><DialogDescription>Включите мониторинг в функциях панели.</DialogDescription></DialogHeader>
 const {operator:op,threshold:n}=rule
 const value=reading===''?Math.max(0,+n+({gt:1,lt:-1}[op]||0)):+reading
 const matched={gt:value>n,gte:value>=n,lt:value<n,lte:value<=n,eq:value===+n}[op]
 const node=rule.node_id?ctx.nodes.find(x=>x.id===rule.node_id)?.name:rule.event?host:''
 const event={name:rule.name,category:rule.node_id?'nodes':'services',node,matched,level:priority||rule.level||severity(rule.metric),pause:rule.cooldown_minutes,enabled:rule.enabled,event:rule.event||'alert_rule'}
 const result=assess(event,ctx)
 return <><DialogHeader><DialogTitle>Проверка доставки</DialogTitle><DialogDescription>Сохранённые условия · тестовые значения. Внешних отправок нет.</DialogDescription></DialogHeader>
 <label>Правило<select value={index} onChange={e=>{select(+e.target.value);rank('');enter('')}}>{options.map((r,i)=><option key={i} value={i}>{r.name}</option>)}</select></label>
 {rule.event&&<label>Источник<select value={host} onChange={e=>pick(e.target.value)}><option value="">Панель</option>{ctx.nodes.map(x=><option key={x.id}>{x.name}</option>)}</select></label>}
 <div className="ah-pair"><label>Значение<input type="number" min={0} value={reading} placeholder={String(value)} onChange={e=>enter(e.target.value)}/></label>
 <label>Уровень<select value={event.level} onChange={e=>rank(e.target.value)}>{names(levels)}</select></label></div>
 <small>{node||'Панель и сеть'} · {value} {signs[op]} {n}{rule.event?' · считаем, что выдержано '+ctx.settings.sustained_seconds+' с':''}</small>
 <b>{!rule.enabled?'Правило выключено':matched?'Условие выполнено':'Условие не выполнено'}</b>
 {result.map(r=><div key={r.channel} className="ah-line"><div><b>{channels[r.channel]} · {r.who}</b><small>{r.reason||'Готово к доставке'}</small></div>{r.reason?<AlertTriangle size={16}/>:<CheckCircle2 size={16}/>}</div>)}
 <Link to={people} onClick={close}>Проверить подписки</Link><Link to={ctx.tg?'/telegram?tab=notify':'/settings/modules'} onClick={close}>{ctx.tg?'Настроить Telegram':'Проверить модуль Telegram'}</Link>
 <DialogFooter><Button variant="outline" onClick={close}>Закрыть</Button><Button disabled={locked||value<0||!!rule.event&&value>100} onClick={()=>{deliver(event,ctx);close();update('Проверка записана в историю.')}}>Записать в историю</Button></DialogFooter></>
}

export function AlertHub({children}){
 const {isEnabled,isSettingsTabEnabled}=useFeatureModules(),locked=useHaReplicaReadonly()
 const loc=useLocation(),[ctx,set]=useState({nodes:[],admins:[],rules:[]})
 const [probe,show]=useState(false),[filter,setFilter]=useState(''),[msg,tell]=useState(''),[,tick]=useState(0)
 const rules=isSettingsTabEnabled('monitoring'),home=rules?base:people
 const urls={rules:base,people,schedule:home+'?view=schedule',history:home+'?view=history'}
 const v=new URLSearchParams(loc.search).get('view')
 const tab=['schedule','history'].includes(v)?v:loc.pathname.endsWith('panel_notify')?'people':'rules'
 const update=text=>{tell(text);tick(x=>x+1)}
 async function load(test=false){
  try{
   const [nodes,admins,tg,settings,list]=await Promise.all([getNodes(),fetchBellNotifyAdmins(),isEnabled('telegram')?getAdminNotifySettings():null,rules?getMonitorSettings():null,isEnabled('alert_rules')&&rules?getAlertRules():[]])
   set({nodes,admins,tg,settings,rules:list})
   if(test)show(true)
  }catch{tell('Не удалось получить данные для проверки. Обновите страницу.')}
 }
 useEffect(()=>{void load();tell('')},[loc.search,loc.pathname])
 const last=sim.log.filter(l=>now()-l.at<86400000)
 const summary=[['','События',new Set(last.map(x=>x.deliveryGroup)).size],['ok','Доставлено'],['error','Ошибки'],['skip','Подавлено']]
 return <div className="rnotify ah">
 <section className="ah-overview"><div className="ah-line"><small>За 24 часа · демо · одно событие может иметь несколько доставок</small><Button variant="outline" onClick={()=>load(true)}><Send size={14}/>Проверить доставку</Button></div>
 <div className="ah-summary">{summary.map(([id,text,count])=><Link key={id} to={urls.history} onClick={()=>setFilter(id)}><span>{text}</span><b data-result={id}>{count??last.filter(x=>x.status===id).length}</b></Link>)}</div></section>
 <nav className="sh-sub">{Object.entries(tabs).filter(([id])=>id!=='rules'||rules).map(([id,t])=><Link key={id} to={urls[id]} onClick={()=>setFilter('')} aria-current={tab===id?'page':undefined}>{t}</Link>)}</nav>
 {msg&&<small role="status">{msg}</small>}
 {['schedule','history'].includes(tab)&&<section><div className="ah-line"><small>Время демо · {time(now())} · {sim.clock}<br/>Перемещайте время кнопками для проверки расписания.</small><div className="ah-buttons">{[15,60,720].map(m=><button key={m} disabled={locked} onClick={()=>{advance(m,ctx);update('Время демо изменено.')}}>+{m===15?'15 мин':m/60+' ч'}</button>)}</div></div>
 {sim.pending.map((j,i)=><div key={i} className="ah-line"><small>{j.event.name} · {j.sent?'Всем':'Повтор'} в {time(j.sent?j.all:j.repeat)}</small><Button disabled={locked} variant="outline" onClick={()=>{sim.pending.splice(i,1);deliver({...j.event,name:'Восстановление · '+j.event.name,level:'recovery'},ctx);update('Эскалация остановлена.')}}>Проблема решена</Button></div>)}</section>}
 {tab==='schedule'?<Schedule ctx={ctx} locked={locked} update={update}/>:tab==='history'?<Log ctx={ctx} update={update} locked={locked} filter={filter} setFilter={setFilter}/>:<>{children}{tab==='people'&&<Routes ctx={ctx} locked={locked} update={update}/>}</>}
 <Dialog open={probe} onOpenChange={show}><DialogContent className="rnotify-dialog ah-dialog"><Probe ctx={ctx} locked={locked} close={()=>show(false)} update={update}/></DialogContent></Dialog>
 </div>
}
