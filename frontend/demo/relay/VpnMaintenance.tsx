import {useEffect,useRef,useState,useSyncExternalStore} from 'react'
import {Link,useLocation,useNavigate} from 'react-router-dom'
import {ChevronDown,Clock,History,RefreshCw,Files,Power,Server,Activity,AlertTriangle} from 'lucide-react'
import {Button} from '@/components/ui/button'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {Input} from '@/components/ui/input'
import {useNode} from '@/context/NodeContext'
import {useHaReplicaReadonly} from '@/hooks/useHaReplicaReadonly'
import {createDemoBackup,restartService} from '@/api/client'
import {getVpnServiceLabel} from '@/components/settings/settingsLabels'
import {panelPlacement} from './Topology'
import type {Node} from '@/types'

const services=['openvpn-server@antizapret-udp','openvpn-server@antizapret-tcp','openvpn-server@vpn-udp','openvpn-server@vpn-tcp','wg-quick@antizapret','wg-quick@vpn']
const actions={
 full:{name:'Полное обновление',button:'Запустить обновление',icon:RefreshCw,description:'Обновить списки, маршруты и профили клиентов за один запуск.',impact:'Службы AntiZapret перезапустятся. Соединения VPN могут прерваться.'},
 profiles:{name:'Профили клиентов',button:'Пересоздать профили',icon:Files,description:'Заново создать файлы .ovpn и WireGuard по текущим настройкам. Маршруты сохранятся.',impact:'Клиентам может понадобиться переподключение.'},
 service:{name:'Перезапуск службы',button:'Перезапустить службу',icon:Activity,impact:'Клиенты выбранной службы потеряют соединение на несколько секунд.'},
 reboot:{name:'Перезагрузка ОС',button:'Перезагрузить ОС',icon:Power,impact:'Все службы остановятся. Узел и его VPN-клиенты потеряют связь на несколько минут.'}
}
type Kind=keyof typeof actions
const care=window.care
const stamp=(time:number)=>new Date(time).toLocaleString('ru-RU',{year:'numeric',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'})
const stateNames={running:'Выполняется',waiting:'Запланировано',done:'Выполнено',cancelled:'Отменено',error:'Ошибка'}
type Job={backup:boolean,scheduled:boolean,warning:string,id:number,kind:Kind,nodeId:number,name:string,label:string,start:number,due:number,status:keyof typeof stateNames,error?:string,service:string,count:number|null,steps:string[],archive?:string,end?:number}
let jobs:Job[]=[],sequence=0
const latest=new Map<string,Job>()
const listeners=new Set<()=>void>()
function subscribe(fn:()=>void){listeners.add(fn);return ()=>{listeners.delete(fn)}}
const snapshot=()=>jobs
const pending=(j:Job)=>j.status==='waiting'||j.status==='running'
function conflicts(j:Job,id:number,reboot:boolean,now=Date.now()){
 return j.nodeId===id&&(j.status==='running'||(j.status==='waiting'&&(reboot||j.due-now<=15000)))
}
function publish(items:Job[]){
 const completed=items.filter(j=>!pending(j)).slice(0,20)
 jobs=items.filter(j=>pending(j)||completed.includes(j))
 listeners.forEach(fn=>fn())
}
function update(job:Job,status:Job['status'],error?:string){
 const next={...job,status,error,end:Date.now()}
 if(job.kind==='full'||(job.kind==='service'&&status==='done'))latest.set(job.nodeId+':'+(job.kind==='full'?'full':job.service),next)
 publish(jobs.map(j=>j.id===job.id?next:j))
}
function nodeStatus(n:Node){
 const mode=(window as Window & {watchMode?:string}).watchMode
 return mode==='empty'?'unknown':mode==='fault'&&n.id===3?'offline':n.status
}
function impact(nodeId:number,kind:Kind,service:string){
 const info=care.vpn(nodeId)
 return kind==='service'?info?.units[services.indexOf(service)]?.count:kind==='profiles'?info?.profiles:info?.total
}
const sleep=(ms:number)=>new Promise(resolve=>setTimeout(resolve,ms))
async function run(kind:Kind,node:Node,service:string,warning:string,due:number,backup:boolean,scheduled:boolean){
 if(jobs.some(j=>conflicts(j,node.id,kind==='reboot')))return
 let job:Job={backup,scheduled,warning,id:++sequence,kind,nodeId:node.id,name:node.name,label:kind==='service'?getVpnServiceLabel(service):actions[kind].name,start:Date.now(),due,status:kind==='reboot'?'waiting':'running',service,count:impact(node.id,kind,service),steps:[]}
 publish([job,...jobs])
 function step(title:string){
  job={...job,steps:[...job.steps,title],status:'running'}
  publish(jobs.map(j=>j.id===job.id?{...job,status:'running'}:j))
 }
 try{
  if(kind==='service'){
   step('Перезапуск службы')
   await restartService(service)
  }else if(kind==='reboot'){
   while(Date.now()<due){
    await sleep(Math.min(60000,due-Date.now()))
    if(!jobs.some(j=>j.id===job.id&&j.status==='waiting'))return
   }
   if(jobs.some(j=>j.nodeId===node.id&&j.status==='running'))throw Error('На сервере ещё выполняется другая операция. Назначьте новое время.')
   step('Перезагрузка ОС')
   await sleep(1400)
   step('Проверка связи с узлом')
   await sleep(1600)
   if(!care.vpn(node.id)?.known)throw Error('Нет подтверждения от сервера. Проверьте связь с узлом перед повторным запуском.')
   care.rebooted(node.id)
   step('Связь восстановлена')
  }else{
   if(kind==='full'){
    if(backup){
     step('Создание резервной копии')
     const file=await createDemoBackup({include_configs:true,before_update:true,comment:'Перед обновлением VPN · '+node.name})
     job={...job,archive:file.file_name}
    }
    step('Обновление списков')
    await sleep(1100)
    step('Сборка маршрутов')
    await sleep(1100)
   }
   step('Создание профилей')
   await sleep(900)
   step(kind==='full'?'Перезапуск служб':'Проверка файлов')
   await sleep(600)
  }
  update(job,'done')
 }catch(err){
  const message=err instanceof Error?err.message:'Операция не завершена'
  update(job,'error',backup&&!job.archive?'Не удалось создать копию. Обновление не началось. '+message:message)
 }
}
function Countdown({job}:{job:Job}){
 const banner=useRef<HTMLDivElement>(null)
 useEffect(()=>{
  const frame=requestAnimationFrame(()=>banner.current?.scrollIntoView({block:'nearest'}))
  return ()=>cancelAnimationFrame(frame)
 },[])
 const [now,tick]=useState(Date.now)
 useEffect(()=>{const timer=setInterval(()=>tick(Date.now()),250);return ()=>clearInterval(timer)},[])
 return <div ref={banner} className="st-line vm-pending">
  <div><h2><Clock/>{job.name} · {job.due-now>60000?'перезагрузка '+stamp(job.due):'до перезагрузки '+Math.max(0,Math.ceil((job.due-now)/1000))+' с'}</h2>{job.warning&&<small>{job.warning}</small>}<small>Другие операции на этом узле блокируются за 15 секунд до запуска.</small></div>
  <Button variant="outline" disabled={now>=job.due} onClick={()=>{if(Date.now()<job.due)update(job,'cancelled')}}>Отменить перезагрузку</Button>
 </div>
}
function Operations({items,target,retry,focus,clear}){
 const [node,setNode]=useState(''),[kind,setKind]=useState(''),[state,setState]=useState('')
 const [expanded,expand]=useState(false)
 const visible=items.filter((j:Job)=>(!node||String(j.nodeId)===node)&&(!kind||kind===j.kind)&&(!state||state===j.status)&&(!focus||(j.nodeId===target?.id&&j.kind==='service'&&j.service===focus)))
 const names=new Map<number,string>(items.map((j:Job)=>[j.nodeId,j.name]))
 function reset(){setNode('');setKind('');setState('');clear()}
 return <section id="vm-history">
  <div className="st-line"><h2><History/>{focus?'Журнал службы':'История операций'} · {visible.length}</h2><small>{focus?target?.name+' · '+getVpnServiceLabel(focus):'За текущий сеанс'}</small></div>
  {(items.length>0||focus)&&<div className="vm-filters">
   {!focus&&<><select aria-label="Узел" value={node} onChange={e=>setNode(e.target.value)}><option value="">Все узлы</option>{[...names].map(([id,name])=><option key={id} value={id}>{name}</option>)}</select>
   <select aria-label="Операция" value={kind} onChange={e=>setKind(e.target.value)}><option value="">Все операции</option>{Object.entries(actions).map(([k,a])=><option key={k} value={k}>{a.name}</option>)}</select></>}
   <select aria-label="Результат" value={state} onChange={e=>setState(e.target.value)}><option value="">Все результаты</option>{Object.entries(stateNames).filter(([k])=>k!=='waiting').map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
   {(focus||node||kind||state)&&<Button variant="ghost" onClick={reset}>{focus?'Вся история':'Сбросить'}</Button>}
  </div>}
  {!visible.length&&<small>{focus?'Перезапусков службы с таким результатом пока нет.':items.length?'Нет подходящих операций.':'Здесь появятся запуски и результаты операций.'}</small>}
  <div>{visible.slice(0,expanded?visible.length:4).map((j:Job)=>
   <details key={j.id} className="vm-log">
    <summary className="vm-entry"><small>{new Date(j.start).toLocaleTimeString('ru-RU')}</small><b>{j.name}</b>
     <div>{j.kind==='service'?'Перезапуск · ':''}{j.label}{j.error&&<small>{j.error}</small>}</div>
     <span data-state={j.status}>{stateNames[j.status]} <ChevronDown size={14}/></span>
    </summary>
    <div className="vm-details"><small>Подтверждение · {stamp(j.start)}{j.kind==='reboot'?' · Запуск по плану '+stamp(j.due):''}{j.end?' · Завершение '+stamp(j.end):''}</small>
     <small>Подключений на момент подтверждения · {j.count??'нет данных'}</small>
     {j.steps.length>0&&<div>{j.steps.join(' → ')}</div>}
     {j.warning&&<small>{j.warning}</small>}
     {j.archive&&<Link to="/settings/backup" state={{archive:j.archive}}>Копия · {j.archive}</Link>}
     {j.status==='error'&&(j.kind==='reboot'||j.nodeId===target?.id?<Button variant="outline" onClick={()=>retry(j)}>Повторить</Button>:<small>Для повтора выберите узел «{j.name}».</small>)}
    </div>
   </details>)}</div>
  {visible.length>4&&<Button variant="ghost" onClick={()=>expand(!expanded)}>{expanded?'Свернуть':'Все операции · '+visible.length}</Button>}
 </section>
}
function ServiceState({unit,last,busy}){
 const up=unit?.up
 return <><span data-online={up??undefined}>{busy?'Перезапуск…':up==null?'Нет данных':up?'Работает':'Остановлена'}{unit?.count!=null?' · подключений '+unit.count:''}</span>
 <small>{last?'Перезапуск · '+stamp(last.end):'Нет перезапусков за сеанс'}</small></>
}
function ServerLoad({id}){
 const info=care.vpn(id)
 return info?.known?<><small>CPU {info.cpu_percent}% · RAM {info.memory_percent}%</small><small>В работе · {info.uptime} · подключений {info.total}</small></>:<small>Нет данных о нагрузке</small>
}
export default function VpnMaintenance({part}){
 const {activeNode,nodes,syncGroups,syncGroupsLoaded,syncGroupsError,nodesLoading,refreshNodes,refreshSyncGroups}=useNode()
 const readonly=useHaReplicaReadonly()
 const [selected,select]=useState<number>()
 const [service,pick]=useState(services[0])
 const [prompt,open]=useState<{kind:Kind,id:number}>()
 const [phrase,type]=useState('')
 const [focus,setFocus]=useState('')
 const [backup,setBackup]=useState(false)
 const [scheduled,schedule]=useState(false)
 const [when,setWhen]=useState('')
 const [expired,expire]=useState(false)
 const due=Date.parse(when)
 useEffect(()=>{
  if(!scheduled||!Number.isFinite(due))return
  const wait=due-Date.now()-15000
  if(wait<0||wait>2147483646)return
  const timer=setTimeout(()=>expire(true),wait+1)
  return ()=>clearTimeout(timer)
 },[scheduled,due])
 const invalid=scheduled&&(!Number.isFinite(due)||due<Date.now()+15000||expired)
 const navigate=useNavigate(),location=useLocation()
 const log=useSyncExternalStore(subscribe,snapshot)
 const reboot=part==='reboot'
 const servers=nodes.filter(n=>n.node_kind!=='proxy')
 const target=reboot?servers.find(n=>n.id===(selected??activeNode?.id)):activeNode
 const info=target&&care.vpn(target.id)
 const last=target&&latest.get(target.id+':full')
 const ha=info?.ha
 const peer=ha?.members.find(m=>m.node_id!==target?.id&&log.some(j=>pending(j)&&j.nodeId===m.node_id&&j.kind==='reboot'))
 const failedPeer=ha?.members.find(m=>m.node_id!==target?.id&&!m.online)
 const haWarning=peer?'Запланирована перезагрузка другого узла группы · '+peer.node_name:failedPeer&&failedPeer.role==='replica'?'HA · резервный узел «'+failedPeer.node_name+'» недоступен. При остановке основного узла резервирование не сработает.':ha?.last_sync_error||(ha&&!ha.ready?'Синхронизация HA не подтверждена.':'')
 const [,tick]=useState(0)
 useEffect(()=>{
  const timers=log.filter(j=>j.status==='waiting'&&j.due-Date.now()>15000&&j.due-Date.now()<2147483647)
   .map(j=>setTimeout(()=>tick(t=>t+1),j.due-Date.now()-14999))
  return ()=>timers.forEach(clearTimeout)
 },[log])
 const active=log.find(j=>target&&conflicts(j,target.id,reboot))
 const waiting=log.filter(j=>j.status==='waiting')
 const recent=log.filter(j=>j.status!=='waiting')
 function role(n:Node){
  if(!syncGroupsLoaded||syncGroupsError)return 'Роль HA неизвестна'
  const group=syncGroups.find(g=>g.primary_node_id===n.id||g.replica_node_ids.includes(n.id))
  return group?'HA · '+group.name+' · '+(group.primary_node_id===n.id?'основной':'реплика'):'Независимый узел'
 }
 const status=nodeStatus
 const host=panelPlacement(servers).host
 const unavailable=!target||status(target)!=='online'
 const warning=[reboot&&unavailable&&!failedPeer?null:haWarning,...(reboot&&target?[
  unavailable?'Нет связи с узлом. Перезагрузка может не выполниться.':'',
  host?.id===target.id?'На этом сервере размещена панель. При перезагрузке она тоже станет недоступна.':''
 ]:[])].filter(Boolean).join(' ')
 const blocked=!!active||!target||(!reboot&&(unavailable||readonly))
 function ask(kind:Kind){
  if(!blocked&&target){
   type('');setBackup(false);expire(false);open({kind,id:target.id})
  }
 }
 function repeat(j:Job){
  const next=j.kind==='reboot'?'reboot':j.kind==='service'?'services':'maintenance'
  navigate('/settings/maintenance'+(next==='maintenance'?'':'?part='+next),{state:{retryId:j.id}})
 }
 useEffect(()=>{
  if(!location.state?.retryId)return
  const previous=jobs.find(j=>j.id===location.state.retryId&&j.status==='error')
  navigate(location.pathname+location.search,{replace:true,state:null})
  if(!previous)return
  if(previous.kind==='reboot')select(previous.nodeId)
  pick(previous.service);type('');schedule(previous.scheduled);setBackup(previous.backup);expire(false)
  if(previous.scheduled)setWhen('')
  open({id:previous.nodeId,kind:previous.kind})
 },[location.key])
 const action=prompt&&actions[prompt.kind]
 const current=prompt&&target?.id===prompt.id
 const [refreshError,report]=useState(false)
 const retry=async()=>{
  const results=await Promise.allSettled([refreshNodes(),refreshSyncGroups()])
  report(results.some(r=>r.status==='rejected'))
 }
 return <div className="st vm">
 {refreshError&&<div role="alert">Не удалось обновить список серверов. Проверьте соединение и повторите попытку.</div>}
 {waiting.map(j=><Countdown key={j.id} job={j}/>)}
 {active?.status==='running'&&<div className="vm-running" role="status"><RefreshCw className="animate-spin" size={16}/>{active.name} · {active.label} · {active.steps.at(-1)||"Запуск…"}</div>}
 {(!reboot&&readonly)&&<div className="st-alert">Выбрана реплика HA. Для изменений выберите основной узел.</div>}
 {!reboot&&target&&<div className="vm-summary"><b>Подключений · {info?.total??'нет данных'}</b>
  {ha&&<Link to="/nodes?tab=ha" className={haWarning?'vm-risk':''}>{haWarning||'HA · синхронизировано'}</Link>}
  {part==='services'&&info?.known&&<small>Вне списка служб · AWG 2.0 · {info.total-info.profiles}</small>}
  {part==='maintenance'&&<small>Последнее обновление · {last?stamp(last.end!)+' · '+stateNames[last.status]:'нет данных за сеанс'}</small>}
 </div>}
 {part==='maintenance'?<section>
  {(['full','profiles'] as const).map(kind=>{
   const a=actions[kind]
   return <div key={kind} className="vm-action"><div>
    <h2><a.icon/>{a.name}</h2><p>{a.description}</p><small>{a.impact} Подключений · {target?impact(target.id,kind,service)??'нет данных':'—'}</small>
   </div><Button variant={kind==='full'?'default':'outline'} disabled={blocked} onClick={()=>ask(kind)}>{a.button}</Button></div>
  })}
  <small>Планируйте работы на часы низкой нагрузки. После обновления проверьте состояние реплики HA, если она есть.</small>
 </section>:part==='services'?<section>
  <h2><Activity/>Служба для перезапуска</h2>
  <div className="vm-grid" role="group" aria-label="Служба">{services.map(s=>
   <button key={s} disabled={!!active} aria-pressed={service===s} onClick={()=>{pick(s);setFocus('')}}><b>{getVpnServiceLabel(s)}</b><small>{s}</small>
    <ServiceState unit={info?.units[services.indexOf(s)]} last={target&&latest.get(target.id+':'+s)} busy={active?.kind==='service'&&active.service===s}/></button>)}</div>
  <div className="vm-action"><div><b>{target?.name} · {getVpnServiceLabel(service)}</b><small>{actions.service.impact}</small>
    <button className="vm-link" onClick={()=>{setFocus(service);requestAnimationFrame(()=>document.getElementById('vm-history')?.scrollIntoView({block:'nearest'}))}}>Журнал службы →</button></div>
   <Button disabled={blocked} onClick={()=>ask('service')}>Перезапустить службу</Button></div>
 </section>:<section>
  <div className="st-line"><h2><Server/>VPN-узлы · {servers.length}</h2><Button variant="outline" disabled={nodesLoading} onClick={retry}><RefreshCw size={15}/>Обновить</Button></div>
  {!servers.length?<div role="status">{nodesLoading?'Загрузка серверов…':refreshError?'Не удалось загрузить VPN-узлы.':'VPN-узлы не найдены.'}</div>:<>
  <div className="vm-grid" role="group" aria-label="Сервер">{servers.map(n=>
   <button key={n.id} aria-pressed={target?.id===n.id} onClick={()=>select(n.id)}>
    <b>{n.name}{host?.id===n.id?' · Панель':''}</b><small>{n.host}</small><small>{role(n)}</small>
    <span data-online={status(n)==='online'}>{status(n)==='online'?'В сети':status(n)==='offline'?'Недоступен':'Нет данных'}{activeNode?.id===n.id?' · активный':''}</span><ServerLoad id={n.id}/>
   </button>)}</div>
  {active?.status!=='waiting'&&<>
  <div className="vm-plan">
   <div className="st-picks"><button aria-pressed={!scheduled} onClick={()=>schedule(false)}>Через 15 секунд</button><button aria-pressed={scheduled} onClick={()=>{schedule(true);expire(false)}}>По расписанию</button></div>
   {scheduled&&<label>Местное время<Input type="datetime-local" value={when} onChange={e=>{setWhen(e.target.value);expire(false)}}/></label>}
   {scheduled&&invalid&&<small>Выберите время минимум на 15 секунд позже текущего.</small>}
  </div>
  <div className="vm-action"><div><h2><Power/>Перезагрузка ОС{target?' · '+target.name:''}</h2>
   <p>{actions.reboot.impact}</p>{warning&&<small className="vm-warning">{warning}</small>}<small>{scheduled?'Отменить можно до выбранного времени.':'После подтверждения у вас будет 15 секунд на отмену.'}</small></div>
   <Button variant="destructive" disabled={blocked||invalid} onClick={()=>ask('reboot')}>{scheduled?'Запланировать':'Перезагрузить ОС'}</Button></div></>}</>}
 </section>}
 {unavailable&&(!reboot||(!target&&servers.length>0))&&<div className="st-line" role="status">{nodesLoading?'Загрузка узлов…':target?'Нет связи с выбранным узлом.':'Выберите доступный VPN-узел.'}{!reboot&&<Button variant="outline" onClick={retry}>Обновить</Button>}</div>}
 <Operations key={focus+String(target?.id)} items={recent} target={target} focus={focus} clear={()=>setFocus('')} retry={repeat}/>
 <Dialog open={!!prompt} onOpenChange={v=>{if(!v)open(undefined)}}>
 {action&&prompt&&<DialogContent className="st-dialog vm-dialog">
  <DialogHeader><DialogTitle>{scheduled?'Запланировать перезагрузку':action.button}?</DialogTitle><DialogDescription>{current&&target?target.name+' · '+target.host:'Выбранный узел изменился. Закройте окно и повторите выбор.'}</DialogDescription></DialogHeader>
  {current&&target&&<><b>{role(target)}</b>
   {prompt.kind==='service'&&<b>{getVpnServiceLabel(service)}</b>}
   <small>Могут прерваться подключения · {impact(target.id,prompt.kind,service)??'нет данных'}</small>
   <p><AlertTriangle size={18}/>{action.impact}</p>
   {prompt.kind==='full'&&<label className="vm-copy"><input type="checkbox" checked={backup} onChange={e=>setBackup(e.target.checked)}/>Создать копию панели и списков AntiZapret до обновления</label>}
   {warning&&<div className="vm-warning">{warning}</div>}
   {reboot&&scheduled&&<label>Местное время<Input type="datetime-local" value={when} onChange={e=>{setWhen(e.target.value);expire(false);type('')}}/></label>}
   {reboot&&<label>Для подтверждения введите <b>REBOOT</b><Input value={phrase} autoComplete="off" onChange={e=>type(e.target.value)}/><small>{scheduled?(invalid?'Выберите время минимум на 15 секунд позже текущего.':'Запуск · '+stamp(due)+' по местному времени'):'Отменить перезагрузку можно в течение 15 секунд.'}</small></label>}</>}
  <DialogFooter><Button variant="outline" onClick={()=>open(undefined)}>Отмена</Button>
   <Button variant={reboot?'destructive':'default'} disabled={blocked||!current||(reboot&&(phrase!=='REBOOT'||invalid))} onClick={()=>{
    if(scheduled&&due<Date.now()+15000){expire(true);return}
    if(current&&target&&!blocked&&!jobs.some(j=>conflicts(j,target.id,reboot))){
     run(prompt.kind,target,service,warning,scheduled?due:Date.now()+15000,backup,scheduled)
     open(undefined);schedule(false);setFocus('')
    }
   }}>{scheduled?'Запланировать':action.button}</Button></DialogFooter>
 </DialogContent>}
 </Dialog>
 </div>
}
