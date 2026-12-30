import {useEffect,useState} from 'react'
import {Link} from 'react-router-dom'
import {Activity,MemoryStick,Cpu,Bell,Send,Plus,Pencil,Trash2,RefreshCw,Clock,ArrowRight,Check,SlidersHorizontal} from 'lucide-react'
import {Button} from '@/components/ui/button'
import {Switch} from '@/components/ui/switch'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {useFeatureModules} from '@/context/FeatureModulesContext'
import {useNotificationCenter} from '@/context/NotificationCenterContext'
import {useHaReplicaReadonly} from '@/hooks/useHaReplicaReadonly'
import {useUnsavedGuard} from '@/hooks/useUnsavedGuard'
import {getMonitorSettings,updateMonitorSettings,getAdminNotifySettings,getAlertRules,getAlertMetrics,getNodes,createAlertRule,updateAlertRule,deleteAlertRule} from '@/api/client'
import {fetchBellNotifyAdmins,saveBellNotifyAdmin} from '@/api/notifications'

const symbols={gt:'>',gte:'≥',lt:'<',lte:'≤',eq:'='}
const categories={requests:'Заявки',security:'Безопасность',nodes:'Узлы',services:'Сервисы и сеть',tasks:'Задачи'}
const fields=[
 ['cpu_threshold','Процессор',1,100,[70,80,90,95],Cpu],
 ['ram_threshold','Память',1,100,[70,80,90,95],MemoryStick],
 ['interval_seconds','Частота проверок',10,3600,[30,60,120,300]],
 ['sustained_seconds','Длительность превышения',0,3600,[0,60,180,300,600]],
 ['cooldown_minutes','Пауза между повторами',1,1440,[15,30,60,120]]
]
const dur=n=>n===0?'Сразу':n%60===0?n/60+' мин':n+' с'
const valid=(v,min,max)=>String(v).trim()!==''&&Number.isInteger(+v)&&+v>=min&&+v<=max
function Feedback({error,retry}){
 return <section role="status">{error?<><p>{error}</p><Button variant="outline" onClick={retry}>Повторить загрузку</Button></>:'Загружаем настройки…'}</section>
}
function TelegramLink(){
 const {isEnabled}=useFeatureModules()
 return isEnabled('telegram')?<Link to="/telegram?tab=notify">Настроить Telegram <ArrowRight size={14}/></Link>:<Link to="/settings/modules">Включить Telegram <ArrowRight size={14}/></Link>
}
import {AlertHub,Audience} from './AlertHub'
import {templates,signs,levels,severity,ruleMax,ruleUnit} from './alertSimulation'
export function Thresholds(){return <AlertHub><Rules/></AlertHub>}
function Rules(){
 const {isEnabled}=useFeatureModules(),readonly=useHaReplicaReadonly()
 const rulesOn=isEnabled('alert_rules'),tg=isEnabled('telegram')
 const [saved,save]=useState(null),[draft,set]=useState(null),[delivery,send]=useState(null)
 const [rules,list]=useState([]),[metrics,catalog]=useState([]),[nodes,hosts]=useState([])
 const [error,fail]=useState(''),[ruleError,warn]=useState(''),[busy,wait]=useState(false),[note,tell]=useState('')
 const [edit,show]=useState(null),[remove,ask]=useState(null),[issue,alert]=useState('')
 function loadRules(){
  warn('')
  Promise.all([getAlertRules(),getAlertMetrics(),getNodes()]).then(([r,m,n])=>{list(r);catalog(m);hosts(n)}).catch(()=>warn('Не удалось получить правила.'))
 }
 function load(){
  fail('')
  getMonitorSettings().then(x=>{save(x);set(x)}).catch(()=>fail('Не удалось загрузить пороги нагрузки.'))
  if(tg)getAdminNotifySettings().then(send).catch(()=>send(null))
  if(rulesOn)loadRules()
 }
 useEffect(load,[])
 const dirty=!!draft&&fields.some(([k])=>String(draft[k])!==String(saved[k]))
 useUnsavedGuard(dirty||!!edit)
 if(!draft)return <div className="rnotify"><Feedback error={error} retry={load}/></div>
 const invalid=fields.find(([k,,min,max])=>!valid(draft[k],min,max))
 async function submit(){
  if(invalid||readonly||busy)return
  wait(true)
  try{
   const res=await updateMonitorSettings(Object.fromEntries(fields.map(([k])=>[k,+draft[k]])))
   save(res);set(res);tell('Пороги сохранены в демо.')
  }catch{tell('Не удалось сохранить пороги. Проверьте значения и повторите.')}finally{wait(false)}
 }
 const event=k=>delivery?.events?.find(e=>e.key===k)?.enabled
 const reason=!tg?'Модуль отключён':!delivery?'Статус недоступен':!delivery.bot_token_set?'Не задан токен бота':!delivery.notify_enabled?'Доставка выключена':!delivery.demoRecipients?.length?'Нет получателей':''
 const metric=id=>metrics.find(m=>m.id===id)
 const condition=r=>[(metric(r.metric)?.label||r.metric).replace(/, (с|%|ч|дней)$/,''),symbols[r.operator],r.threshold+(ruleUnit(r)?' '+ruleUnit(r):'')].join(' ')
 const scope=r=>r.node_id?nodes.find(n=>n.id===+r.node_id)?.name||'Узел недоступен':({traffic_collector_lag_seconds:'Сборщик трафика',cert_days:'Панель',backup_age:'Панель',proxy_offline:'Все прокси'}[r.metric]||'Все узлы')
 const badRule=edit&&(!edit.name.trim()||!valid(edit.cooldown_minutes,1,1440)||String(edit.threshold).trim()===''||!(+edit.threshold>=0&&+edit.threshold<=ruleMax(edit))||metric(edit.metric)?.requires_node&&!nodes.some(n=>n.id===+edit.node_id))
 async function change(r,action){
  if(readonly||busy)return
  wait(true);alert('')
  try{
   if(action==='delete'){await deleteAlertRule(r.id);list(rules.filter(x=>x.id!==r.id));ask(null)}
   else{
    const body=action==='toggle'?{enabled:!r.enabled}:{level:r.level||severity(r.metric),name:r.name.trim(),metric:r.metric,operator:r.operator,threshold:+r.threshold,cooldown_minutes:+r.cooldown_minutes,node_id:metric(r.metric)?.requires_node?+r.node_id:null,enabled:r.enabled}
    const result=r.id?await updateAlertRule(r.id,body):await createAlertRule(body)
    list(r.id?rules.map(x=>x.id===r.id?result:x):[result,...rules]);show(null)
   }
  }catch{alert('Не удалось изменить правило. Повторите попытку.')}finally{wait(false)}
 }
 const start=r=>{alert('');show(r||{name:'',metric:metrics[0].id,operator:'gt',threshold:50,node_id:'',cooldown_minutes:30,enabled:true})}
 return <div className="rnotify">
 {readonly&&<p>Резервный узел · только просмотр</p>}
 <div className="rnotify-grid"><section>
 <h2><Activity/>Пороги нагрузки</h2><small>Панель и VPN-узлы · достаточно превышения одного порога.</small>
 <fieldset disabled={busy||readonly} className="rnotify-fields">
 {fields.map(([k,label,min,max,options,Icon])=>{
 const unit=Icon?'%':k==='cooldown_minutes'?'мин':'с'
 const patch=value=>{set({...draft,[k]:value});tell('')}
 return <div className={Icon?'rnotify-meter':'rnotify-time'} key={k}>
 <label htmlFor={'rnotify-'+k}>{Icon&&<Icon size={16}/>}{label}</label>
 <div className="rnotify-number"><input id={'rnotify-'+k} type="number" min={min} max={max} value={draft[k]} onChange={e=>patch(e.target.value)} aria-invalid={!valid(draft[k],min,max)}/>{unit}</div>
 {Icon&&<input type="range" min={min} max={max} value={+draft[k]} aria-label={label+' в процентах'} onChange={e=>patch(+e.target.value)}/>}
 <div className="rnotify-options">{options.map(n=><button key={n} aria-pressed={+draft[k]===n&&draft[k]!==''} onClick={()=>patch(n)}>{unit==='с'?dur(n):n+(unit==='мин'?' мин':unit)}</button>)}</div></div>
 })}</fieldset>
 <div className="rnotify-bottom"><small role="status">{invalid?invalid[1]+' · от '+invalid[2]+' до '+invalid[3]:note||(dirty?'Есть несохранённые изменения':'Пороги сохраняются отдельно от правил.')}</small>
 {dirty&&<Button variant="outline" disabled={busy} onClick={()=>{set(saved);tell('')}}>Отменить</Button>}<Button disabled={!dirty||!!invalid||busy||readonly} onClick={submit}>Сохранить</Button></div>
 </section>
 <div className="rnotify-side"><section><h2><Clock/>Когда сработает правило</h2>
 {invalid?<small>Проверьте значения порогов.</small>:<div className="rnotify-flow">
 <div><b>CPU ≥ {draft.cpu_threshold}% или RAM ≥ {draft.ram_threshold}%</b><small>Интервал проверки · {dur(+draft.interval_seconds)}</small></div>
 <div><b>{+draft.sustained_seconds?'Превышение в течение '+dur(+draft.sustained_seconds):'При первой проверке'}</b><small>Повтор не раньше чем через {draft.cooldown_minutes} мин</small></div>
 <div><b>Доставка по подпискам</b><Link to="/settings/panel_notify">Проверить получателей <ArrowRight size={16}/></Link></div></div>}
 {dirty&&<small>Предпросмотр черновика</small>}</section>
 <section><h2><Send/>Доставка в Telegram</h2>
 {reason?<p className="rnotify-warn">{reason}</p>:[['high_cpu','Процессор'],['high_ram','Память'],...(rulesOn?[['alert_rule','Дополнительные правила']]:[])].map(([k,t])=><div key={k} className="rnotify-status">{t}<span data-on={!!event(k)}>{event(k)?'Включено':'Выключено'}</span></div>)}
 <TelegramLink/></section></div></div>
 {rulesOn?<section className="rnotify-rules"><div className="rnotify-bottom"><h2><SlidersHorizontal/>Дополнительные правила · {rules.length}</h2>
 <select aria-label="Шаблоны правил" className="ah-templates" disabled={!metrics.length||readonly||busy} value="" onChange={e=>{
 const [metric,name,operator,threshold]=templates[+e.target.value]
 start({metric,name,operator,threshold,node_id:'',cooldown_minutes:30,enabled:true})
 }}><option value="" disabled>Из шаблона</option>{templates.map(([key,name,op,value,unit],i)=><option key={key} value={i}>{name} {signs[op]} {value} {unit}</option>)}</select>
 <Button disabled={!metrics.length||readonly||busy} onClick={()=>start(null)}><Plus size={16}/>Добавить правило</Button></div>
 <small>Включено {rules.filter(r=>r.enabled).length} из {rules.length}. Переключатели сохраняются сразу.</small>
 {ruleError?<Button onClick={loadRules} variant="outline">{ruleError} Повторить</Button>:!rules.length&&<p>Правил пока нет. Добавьте условие для узла или всей сети.</p>}
 {issue&&!edit&&!remove&&<p role="alert">{issue}</p>}
 {rules.map(r=><div className="rnotify-rule" key={r.id} data-enabled={r.enabled}><div><b>{r.name}</b><span className="ah-level ah-rule-level" data-level={r.level||severity(r.metric)}><i/>{levels[r.level||severity(r.metric)]}</span><small>{scope(r)} · {condition(r)}</small>{r.last_triggered_at&&<small>Сработало {new Date(r.last_triggered_at).toLocaleString('ru-RU')}{r.active_since?' · Условие активно':r.resolved_at?' · Восстановлено '+new Date(r.resolved_at).toLocaleTimeString('ru-RU'):''}</small>}</div><small>Пауза {r.cooldown_minutes} мин</small>
 <Switch aria-label={r.name} checked={r.enabled} disabled={readonly||busy} onCheckedChange={()=>change(r,'toggle')}/>
 <button aria-label={'Изменить · '+r.name} disabled={readonly||busy} onClick={()=>start(r)}><Pencil size={16}/></button>
 <button aria-label={'Удалить · '+r.name} disabled={readonly||busy} onClick={()=>{alert('');ask(r)}}><Trash2 size={16}/></button></div>)}</section>:<section>Дополнительные правила отключены.<Link to="/settings/modules">Функции панели <ArrowRight size={14}/></Link></section>}
 <Dialog open={!!edit||!!remove} onOpenChange={v=>{if(!v&&!busy){show(null);ask(null);alert('')}}}><DialogContent className={remove?'rnotify-dialog rnotify-confirm':'rnotify-dialog'}>
 <DialogHeader><DialogTitle>{remove?'Удалить правило?':edit?.id?'Изменить правило':'Новое правило'}</DialogTitle><DialogDescription>{remove?'«'+remove.name+'» больше не будет проверяться.':'При выполнении условия панель проверит подписки и доступные каналы.'}</DialogDescription></DialogHeader>
 {edit&&<>{metric(edit.metric)?.demo&&<small>Новый показатель · доступен только в демо.</small>}<label>Название<input maxLength={128} value={edit.name} onChange={e=>show({...edit,name:e.target.value})}/></label>
 <label>Уровень события<select value={edit.level||severity(edit.metric)} onChange={e=>show({...edit,level:e.target.value})}>{Object.entries(levels).filter(([k])=>k!=='recovery').map(([k,t])=><option key={k} value={k}>{t}</option>)}</select></label>
 <label>Показатель<select value={edit.metric} onChange={e=>show({...edit,metric:e.target.value,node_id:''})}>{metrics.map(m=><option key={m.id} value={m.id}>{m.label}</option>)}</select></label>
 {metric(edit.metric)?.requires_node&&<label>Узел<select value={edit.node_id||''} onChange={e=>show({...edit,node_id:e.target.value})}><option value="">Выберите узел</option>{nodes.map(n=><option key={n.id} value={n.id}>{n.name}</option>)}</select></label>}
 <div className="rnotify-pair"><label>Условие<select value={edit.operator} onChange={e=>show({...edit,operator:e.target.value})}>{Object.entries(symbols).map(([v,t])=><option key={v} value={v}>{t}</option>)}</select></label>
 <label>Порог{ruleUnit(edit)&&', '+ruleUnit(edit)}<input type="number" min={0} max={ruleMax(edit)} value={edit.threshold} onChange={e=>show({...edit,threshold:e.target.value})}/></label></div>
 <label>Пауза между повторами, мин<input type="number" min={1} max={1440} value={edit.cooldown_minutes} onChange={e=>show({...edit,cooldown_minutes:e.target.value})}/></label>
 <div className="rnotify-options" role="group" aria-label="Пауза между повторами">{[15,30,60,120].map(minutes=><button type="button" key={minutes} aria-pressed={+edit.cooldown_minutes===minutes} onClick={()=>show({...edit,cooldown_minutes:minutes})}>{minutes} мин</button>)}</div>
 <small>{badRule?(!edit.name.trim()?'Введите название правила.':!valid(edit.cooldown_minutes,1,1440)?'Пауза от 1 до 1440 минут.':metric(edit.metric)?.requires_node&&!edit.node_id?'Выберите узел.':ruleUnit(edit)==='%'?'Порог от 0 до 100 %.':'Порог от 0 до 1 000 000 000.'):scope(edit)+' · '+condition(edit)}</small></>}
 {issue&&<p role="alert">{issue}</p>}
 <DialogFooter><Button variant="outline" disabled={busy} onClick={()=>{ask(null);show(null);alert('')}}>Отменить</Button><Button disabled={busy||!!badRule} variant={remove?'destructive':'default'} onClick={()=>change(remove||edit,remove?'delete':'save')}>{remove?'Удалить':'Сохранить правило'}</Button></DialogFooter>
 </DialogContent></Dialog></div>
}

export function Recipients(){return <AlertHub>{ctx=><Subscriptions ctx={ctx}/>}</AlertHub>}
function Subscriptions({ctx}){
 const [admins,set]=useState(null),[busy,wait]=useState(false),[error,fail]=useState(''),[note,tell]=useState('')
 const readonly=useHaReplicaReadonly(),{refetchAll}=useNotificationCenter()
 function load(){
  wait(true);fail('');tell('')
  fetchBellNotifyAdmins().then(set).catch(()=>fail('Не удалось загрузить подписки.')).finally(()=>wait(false))
 }
 useEffect(load,[])
 if(!admins)return <div className="rnotify"><Feedback error={error} retry={load}/></div>
 async function toggle(a,k,v){
  if(readonly||busy)return
  wait(true);fail('');tell('')
  try{
   const next=await saveBellNotifyAdmin(a.user_id,{...a.categories,[k]:v})
   set(admins.map(x=>x.user_id===next.user_id?next:x))
   tell(a.username+' · '+categories[k]+(v?' · подписка включена':' · подписка отключена'))
   void refetchAll()
  }catch{fail('Изменение не сохранено. Повторите попытку.')}finally{wait(false)}
 }
 const keys=Object.keys(categories)
 const empty=keys.filter(k=>!admins.some(x=>x.categories[k]))
 return <div className="rnotify ah-people"><section>
 <div className="rnotify-bottom"><h2><Bell/>Подписки в панели</h2><Button variant="outline" onClick={load} disabled={busy}><RefreshCw size={15}/>Обновить</Button></div>
 <small>Выберите категории для колокольчика и ленты. У Telegram свои подписки.</small>
 {!!empty.length&&<p role="status" className="ah-gap">Нет подписчиков в панели · {empty.map(k=>categories[k]).join(', ')}</p>}
 {!admins.length?<p>Нет администраторов.</p>:<div className="rnotify-matrix" data-single={admins.length===1}>
 <div className="rnotify-mhead"><span>Администратор</span>{keys.map(k=><span key={k}>{categories[k]}</span>)}</div>
 {admins.map(a=><div key={a.user_id} className="rnotify-mrow"><div className="ah-admin"><b>{a.username}</b><small>{keys.filter(k=>a.categories[k]).length} из {keys.length} категорий</small></div>
 {keys.map(k=><label key={k}><span>{categories[k]}</span><Switch aria-label={a.username+' · '+categories[k]} disabled={busy||readonly} checked={!!a.categories[k]} onCheckedChange={v=>toggle(a,k,v)}/></label>)}</div>)}</div>}
 <div className="rnotify-bottom"><small role="status">{error||note||(readonly?'Резервный узел · только просмотр':'Изменения сохраняются сразу.')}</small><TelegramLink/></div>
 </section><Audience ctx={{...ctx,admins}} locked={readonly}/></div>
}
