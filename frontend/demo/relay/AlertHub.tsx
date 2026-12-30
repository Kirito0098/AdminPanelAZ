import {useState,useEffect} from 'react'
import {Link,useLocation,useNavigate} from 'react-router-dom'
import {Bell,PauseCircle,Activity,CalendarClock,History,Send,ShieldCheck,ChevronRight,Wrench,Clock,Users,CheckCircle2,AlertTriangle,ArrowRight} from 'lucide-react'
import {getAlertRules,getAdminNotifySettings,getMonitorSettings,getNodes} from '@/api/client'
import {fetchBellNotifyAdmins} from '@/api/notifications'
import {useUnsavedGuard} from '@/hooks/useUnsavedGuard'
import {useFeatureModules} from '@/context/FeatureModulesContext'
import {useHaReplicaReadonly} from '@/hooks/useHaReplicaReadonly'
import {Button} from '@/components/ui/button'
import {Switch} from '@/components/ui/switch'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {sim,now,time,levels,channels,statuses,assess,deliver,advance,severity,signs,ruleUnit,ruleMax} from './alertSimulation'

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
 return <><div className="ah-cols ah-schedule" data-quiet={settings.quiet}><section><h2><CalendarClock/>Тихие часы</h2>
 {toggle('quiet','Приостанавливать доставку')}
 {settings.quiet?<><fieldset disabled={locked}>
 <label>Часовой пояс<select value={settings.clock} onChange={e=>patch('clock',e.target.value)}>{names({'Europe/Moscow':'Москва','Asia/Yekaterinburg':'Екатеринбург','Asia/Novosibirsk':'Новосибирск','Asia/Vladivostok':'Владивосток','Europe/Berlin':'Берлин',UTC:'UTC'})}</select></label>
 <label>Дни<select value={settings.days} onChange={e=>patch('days',e.target.value)}>{names({all:'Ежедневно',week:'Будни',weekend:'Выходные'})}</select></label>
 <div className="ah-pair">{field('from','Начало','time')}{field('to','Конец','time')}</div>
 {toggle('urgent','Пропускать критические события')}{toggle('digest','Сводка после тихих часов')}</fieldset>
 <small>День определяется по началу интервала. Сводка попадёт в категорию «Задачи».</small></>:<small>Тихие часы выключены. Доставка доступна в любое время суток.</small>}</section>
 <section><h2><ShieldCheck/>Защита от спама</h2>
 {toggle('merge','Объединять повторы за 5 минут')}{toggle('group','Группировать сбои одного узла')}{toggle('recovery','Сообщать о восстановлении')}
 <fieldset disabled={locked}>{field('limit','Лимит за час на канал · 1–500')}</fieldset>
 </section><section><h2><Clock/>Эскалация</h2>{toggle('escalate','Напоминать о критических событиях')}
 {settings.escalate&&<><fieldset className="ah-pair" disabled={locked}>{field('repeat','Повтор через, мин')}{field('all','Всем через, мин')}</fieldset>
 <small>Сначала выбранному получателю, затем всем подписанным администраторам. Восстановление отменяет повторы.</small></>}
 </section></div>
 <div className="ah-line"><small role="status">{bad?'Проверьте лимит, время и порядок повторов от 1 до 1440 минут.':dirty?'Есть несохранённые настройки':saved||'Настройки действуют в рамках сеанса демо.'}</small>{dirty&&<Button variant="outline" onClick={()=>{edit({...sim});note('')}}>Отменить</Button>}<Button disabled={locked||bad||!dirty} onClick={()=>{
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
 return <section><h2><Users/>Доставка по уровню события</h2><small>Выберите получателей и каналы для каждого уровня. Изменения сразу видны в предпросмотре и действуют до перезагрузки.</small>
 {Object.entries(sim.routes).map(([k,r])=><div key={k} id={'ah-route-'+k} className="ah-route"><Level value={k}/>
 <select disabled={locked} aria-label={'Получатели · '+levels[k]} value={r.who} onChange={e=>{r.who=e.target.value;update('')}}><option value="all">Все подписанные</option>{ctx.admins.map(a=><option key={a.user_id}>{a.username}</option>)}</select>
 {Object.entries(channels).map(([id,t])=><label key={id}>{t}<Switch aria-label={levels[k]+' · '+t} disabled={locked} checked={r[id]} onCheckedChange={v=>{r[id]=v;update('')}}/></label>)}
 {!Object.keys(channels).some(id=>r[id])&&<small className="ah-muted"><AlertTriangle size={15}/>Оба канала отключены. Уведомления этого уровня не придут.</small>}</div>)}
 </section>
}

function Log({ctx,update,filter,setFilter,locked}){
 const [channel,setChannel]=useState(''),[q,search]=useState('')
 const rows=sim.log.filter(l=>now()-l.at<86400000&&(!filter||l.status===filter)&&(!channel||l.channel===channel)&&[l.name,l.node,l.who,l.reason].join(' ').toLowerCase().includes(q.trim().toLowerCase()))
 return <section><div className="ah-line"><h2><History/>История доставки · {rows.length}</h2>
 {(filter||channel||q)&&<Button variant="outline" onClick={()=>{search('');setChannel('');setFilter('')}}>Сбросить фильтры</Button>}</div>
 <small>Одно событие может отправляться нескольким получателям по разным каналам.</small>
 <div className="ah-filters"><input type="search" aria-label="Поиск по истории" placeholder="Событие, узел, получатель или причина" value={q} onChange={e=>search(e.target.value)}/>
 <select aria-label="Канал" value={channel} onChange={e=>setChannel(e.target.value)}><option value="">Все каналы</option>{names(channels)}</select>
 <select aria-label="Результат" value={filter} onChange={e=>setFilter(e.target.value)}><option value="">Все результаты</option>{names(statuses)}</select></div>
 {!!rows.length&&<div className="ah-columns" aria-hidden="true"><span/>Время<span>Событие</span><span>Получатель</span><span>Канал</span><span>Результат</span></div>}
 {!rows.length&&<small>Нет событий с такими параметрами.</small>}
 {rows.map(l=><details key={l.id} className="ah-event"><summary><ChevronRight size={14}/><small>{time(l.at)}</small><b>{l.name}{l.status!=='ok'&&<small>{l.node||'Панель'} · {l.reason}</small>}</b><span>{l.who}</span><span>{channels[l.channel]}</span><span data-result={l.status}>{statuses[l.status]}</span></summary>
 <div className="ah-detail"><Level value={l.level}/><span>{l.status==='ok'?(l.node||'Панель')+' · '+l.reason:channels[l.channel]+' → '+l.who}</span>
 {l.status==='error'&&<Button disabled={locked||l.retried} variant="outline" onClick={()=>{l.retried=true;deliver({...l,step:true},ctx,now(),l.channel);update('Повторная попытка записана в историю.');setFilter('')}}>{l.retried?'Повтор выполнен':'Повторить в демо'}</Button>}</div>
 </details>)}</section>
}

function savedRules(ctx){
 return [...(ctx.settings?['cpu','ram'].map(k=>({name:'Нагрузка '+k.toUpperCase(),threshold:ctx.settings[k+'_threshold'],operator:'gte',enabled:true,event:'high_'+k,cooldown_minutes:ctx.settings.cooldown_minutes})):[]),...ctx.rules]
}

function ChannelResults({results}){
 return <div className="ah-results" aria-live="polite">{results.map(r=>
  <div key={r.channel} className="ah-line">
   <div><b>{channels[r.channel]}</b><small>{r.reason||r.who}</small></div>
   <span data-result={r.reason?'skip':'ok'}>{r.reason?<PauseCircle size={16}/>:<CheckCircle2 size={16}/>}{r.reason?'Пропуск':'Готово'}</span>
  </div>)}</div>
}

export function Audience({ctx,locked}){
 const options=savedRules(ctx)
 const [selected,choose]=useState('')
 const rule=options.find(r=>(r.event||String(r.id))===selected)||options[0]
 if(!rule)return <section><h2><Send/>Кто получит сигнал</h2><small>{ctx.settings===undefined?'Загружаем правила…':'Нет доступных правил для проверки.'}</small></section>
 const event=ruleEvent(rule,ctx)
 return <section className="ah-audience">
  <h2><Send/>Кто получит сигнал</h2>
  <small>Если условие выполнено сейчас. Без отправки.</small>
  <select aria-label="Правило для предпросмотра" value={rule.event||rule.id} onChange={e=>choose(e.target.value)}>
   {options.map(r=><option key={r.event||r.id} value={r.event||r.id}>{r.name}</option>)}
  </select>
  <div className="ah-line"><Level value={event.level}/><small>{event.node||'Панель и сеть'}</small></div>
  <small>Подписка в панели · {event.category==='nodes'?'Узлы':'Сервисы и сеть'}</small>
  <ChannelResults results={assess(event,ctx)}/>
  {!locked&&<button className="ah-channel-link" onClick={()=>document.getElementById('ah-route-'+event.level)?.querySelector('select')?.focus()}>К каналам этого уровня <ArrowRight size={16}/></button>}
 </section>
}

function ruleEvent(rule,ctx,matched=true,host='',priority=''){
 const node=rule.node_id?ctx.nodes.find(x=>x.id===rule.node_id)?.name:rule.event?host:''
 return {name:rule.name,category:rule.node_id?'nodes':'services',node,matched,level:priority||rule.level||severity(rule.metric),pause:rule.cooldown_minutes,enabled:rule.enabled,event:rule.event||'alert_rule'}
}

function Probe({ctx,close,update,locked}){
 const options=savedRules(ctx)
 const [index,select]=useState(0),[reading,enter]=useState(''),[host,pick]=useState(''),[priority,rank]=useState('')
 const rule=options[index]
 if(!rule)return <DialogHeader><DialogTitle>Нет доступных правил</DialogTitle><DialogDescription>Включите мониторинг в функциях панели.</DialogDescription></DialogHeader>
 const {operator:op,threshold:n}=rule
 const max=ruleMax(rule),unit=ruleUnit(rule)
 const value=reading===''?Math.min(max,Math.max(0,+n+({gt:1,lt:-1}[op]||0))):+reading
 const invalid=value<0||value>max
 const matched={gt:value>n,gte:value>=n,lt:value<n,lte:value<=n,eq:value===+n}[op]
 const event=ruleEvent(rule,ctx,matched,host,priority)
 const {node}=event
 const result=assess(event,ctx)
 return <><DialogHeader><DialogTitle>Проверка доставки</DialogTitle><DialogDescription>Сохранённые условия · тестовые значения. Внешних отправок нет.</DialogDescription></DialogHeader>
 <label>Правило<select value={index} onChange={e=>{select(+e.target.value);rank('');enter('')}}>{options.map((r,i)=><option key={i} value={i}>{r.name}</option>)}</select></label>
 {rule.event&&<label>Источник<select value={host} onChange={e=>pick(e.target.value)}><option value="">Панель</option>{ctx.nodes.map(x=><option key={x.id}>{x.name}</option>)}</select></label>}
 <div className="ah-pair"><label>Значение{unit&&', '+unit}<input type="number" min={0} max={max} aria-invalid={invalid} value={reading} placeholder={String(value)} onChange={e=>enter(e.target.value)}/></label>
 <label>Уровень<select value={event.level} onChange={e=>rank(e.target.value)}>{names(levels)}</select></label></div>
 {invalid?<small role="alert">Введите значение от 0 до {max.toLocaleString('ru-RU')} {unit}.</small>:<><small>{node||'Панель и сеть'} · {value} {signs[op]} {n}{rule.event?' · считаем, что выдержано '+ctx.settings.sustained_seconds+' с':''}</small>
 <b>{!rule.enabled?'Правило выключено':matched?'Условие выполнено':'Условие не выполнено'}</b>
 <ChannelResults results={result}/></>}
 <Link to={people} onClick={close}>Проверить подписки</Link><Link to={ctx.tg?'/telegram?tab=notify':'/settings/modules'} onClick={close}>{ctx.tg?'Настроить Telegram':'Проверить модуль Telegram'}</Link>
 <DialogFooter><Button variant="outline" onClick={close}>Закрыть</Button><Button disabled={locked||invalid} onClick={()=>{deliver(event,ctx);close();update('Проверка записана в историю.')}}>Записать в историю</Button></DialogFooter></>
}

export function AlertHub({children}){
 const {isEnabled,isSettingsTabEnabled}=useFeatureModules(),locked=useHaReplicaReadonly()
 const loc=useLocation(),[ctx,set]=useState({nodes:[],admins:[],rules:[]})
 const [probe,show]=useState(false),[msg,tell]=useState(''),[,tick]=useState(0)
 const rules=isSettingsTabEnabled('monitoring'),home=rules?base:people
 const urls={rules:base,people,schedule:home+'?view=schedule',history:home+'?view=history'}
 const navigate=useNavigate()
 const params=new URLSearchParams(loc.search),v=params.get('view')
 const result=params.get('result')
 const filter=Object.hasOwn(statuses,result)?result:''
 const historyUrl=id=>urls.history+(id?'&result='+id:'')
 const setFilter=id=>navigate(historyUrl(id),{replace:true})
 const tab=['schedule','history'].includes(v)?v:loc.pathname.endsWith('panel_notify')?'people':'rules'
 const update=text=>{tell(text);tick(x=>x+1)}
 async function load(test=false){
  try{
   const [nodes,admins,tg,settings,list]=await Promise.all([getNodes(),fetchBellNotifyAdmins(),isEnabled('telegram')?getAdminNotifySettings():null,rules?getMonitorSettings():null,isEnabled('alert_rules')&&rules?getAlertRules():[]])
   set({nodes,admins,tg,settings,rules:list})
   if(test)show(true)
  }catch{tell('Не удалось получить данные для проверки. Обновите страницу.')}
 }
 useEffect(()=>{void load();tell('')},[tab,loc.pathname])
 const last=sim.log.filter(l=>now()-l.at<86400000)
 const failure=last.find(l=>l.status==='error')
 const [revision,resetLog]=useState(0)
 function selectResult(){resetLog(x=>x+1)}
 const summary=[['','События',new Set(last.map(x=>x.deliveryGroup)).size],['ok','Доставлено'],['error','Ошибки'],['skip','Подавлено']]
 return <div className="rnotify ah">
 <section className="ah-overview"><div className="ah-line"><h2><Activity/>За последние 24 часа</h2><Button variant="outline" onClick={()=>load(true)}><Send size={14}/>Проверить доставку</Button></div>
 <div className="ah-summary">{summary.map(([id,text,count])=>{
  const Icon=({'':Bell,ok:CheckCircle2,error:AlertTriangle,skip:PauseCircle})[id]
  return <Link key={id} to={historyUrl(id)} onClick={selectResult} aria-current={tab==='history'&&filter===id?'true':undefined}>
   <Icon size={18} data-result={id}/><span>{text}</span><b>{count??last.filter(x=>x.status===id).length}</b>
  </Link>
 })}</div>
 {failure&&tab!=='history'&&<Link className="ah-failure" to={historyUrl('error')}>
  <AlertTriangle size={17}/><div><b>Ошибка доставки · {failure.node||'Панель'}</b><small>{failure.name} · {failure.reason}</small></div>
  <span>К ошибкам</span><ChevronRight size={16}/>
 </Link>}
 </section>
 <nav className="sh-sub" aria-label="Уведомления">{Object.entries(tabs).filter(([id])=>id!=='rules'||rules).map(([id,t])=><Link key={id} to={urls[id]} aria-current={tab===id?'page':undefined}>{t}</Link>)}</nav>
 {msg&&<small role="status">{msg}</small>}
 {['schedule','history'].includes(tab)&&<section><div className="ah-line"><small>Время демо · {time(now())} · {sim.clock}<br/>Перемещайте время кнопками для проверки расписания.</small><div className="ah-buttons">{[15,60,720].map(m=><button key={m} disabled={locked} onClick={()=>{advance(m,ctx);update('Время демо изменено.')}}>+{m===15?'15 мин':m/60+' ч'}</button>)}</div></div>
 {sim.pending.map((j,i)=><div key={i} className="ah-line"><small>{j.event.name} · {j.sent?'Всем':'Повтор'} в {time(j.sent?j.all:j.repeat)}</small><Button disabled={locked} variant="outline" onClick={()=>{sim.pending.splice(i,1);deliver({...j.event,name:'Восстановление · '+j.event.name,level:'recovery'},ctx);update('Эскалация остановлена.')}}>Проблема решена</Button></div>)}</section>}
 {tab==='schedule'?<Schedule ctx={ctx} locked={locked} update={update}/>:tab==='history'?<Log key={revision} ctx={ctx} update={update} locked={locked} filter={filter} setFilter={setFilter}/>:<>{typeof children==='function'?children(ctx):children}{tab==='people'&&<Routes ctx={ctx} locked={locked} update={update}/>}</>}
 <Dialog open={probe} onOpenChange={show}><DialogContent className="rnotify-dialog ah-dialog"><Probe ctx={ctx} locked={locked} close={()=>show(false)} update={update}/></DialogContent></Dialog>
 </div>
}
