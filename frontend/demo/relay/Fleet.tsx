import {useEffect,useState,useRef} from 'react'
import {LayoutDashboard,Layers,Waypoints,ArrowRight,Server,Network,History,Settings2,Search,ChevronDown,Activity,Wrench,Users} from 'lucide-react'
import {Diagnostics,FleetHelp,FleetHistory,ProxyLinks,recommendation} from './FleetOps'
import {Topology} from './Topology'
import {useLocation,useNavigate} from 'react-router-dom'
const fleet=window.fleet
const haRole=n=>n.ha?.role==='primary'?'Основной':'Резервный'
let lastList=null
export function useFleet(){
 const {key,search:params}=useLocation()
 const navigate=useNavigate()
 const tab=new URLSearchParams(params).get('tab')
 const view=['nodes','proxy','ha','map','settings','history'].includes(tab)?tab:'overview'
 const saved=lastList?.key===key?lastList:null
 function setView(next,id=null){
  search('');order('default');setStatusFilter('all');expand(id)
  if(next!==view)navigate(next==='overview'?'/nodes':'/nodes?tab='+next)
 }
 function open(n){setView(n.stats.proxy?'proxy':'nodes',n.id)}
 const [query,search]=useState(saved?.query||'')
 const [sort,order]=useState(saved?.sort||'default')
 const [expanded,expand]=useState(saved?.expanded??null)
 const [statusFilter,setStatusFilter]=useState(saved?.statusFilter||'all')
 useEffect(()=>{
  if(expanded!=null)document.getElementById('fleet-'+expanded)?.scrollIntoView({block:'nearest'})
 },[expanded,view])
 const remember=()=>{lastList={key,query,sort,expanded,statusFilter}}
 const [,refresh]=useState(0)
 const update=()=>refresh(i=>i+1)
 useEffect(()=>{
  window.addEventListener('relay-watch-mode',update)
  return ()=>window.removeEventListener('relay-watch-mode',update)
 },[])
 function filter(nodes){
  const needle=query.trim().toLowerCase()
  const rows=nodes.filter(n=>[n.name,n.host,n.destination_ip,n.target?.name,n.link?.name,n.node_kind||'vpn',n.transport].join(' ').toLowerCase().includes(needle))
  if(sort!=='default')rows.sort((a,b)=>(b.stats[sort]??-1)-(a.stats[sort]??-1))
  return rows
 }
 return {open,statusFilter,setStatusFilter,remember,view,setView,query,search,sort,order,expanded,expand,update,filter}
}
export function connectFleet(nodes){
 const vpn=nodes.filter(n=>!n.stats.proxy)
 for(const p of nodes.filter(n=>n.stats.proxy)){
  p.target=p.destination_ip?vpn.find(n=>n.host===p.destination_ip):null
  p.link=vpn.find(n=>n.id===p.linked_vpn_node_id)
  if(!p.target)p.routeIssue=p.destination_ip?'Назначение вне списка VPN':'Не задан IP назначения'
  if(p.status==='online'&&p.target?.status==='offline')p.routeIssue='Прокси в сети, но VPN-узел «'+p.target.name+'» недоступен'
 }
 return nodes
}
export function FleetNav({ui,nodes,active,groups,enabled}){
 const vpn=nodes.filter(n=>!n.stats.proxy), proxies=nodes.filter(n=>n.stats.proxy)
 const syncErrors=groups.filter(g=>g.sync_status==='failed'&&g.members?.every(m=>m.online))
 const warnings=nodes.filter(n=>n.routeIssue||n.stats.issue||n.stats.offline||n.stats.unknown||n.stats.servicing)
 const tabs=[['overview','Обзор',LayoutDashboard],['nodes','VPN-узлы',Server],...(enabled?[['proxy','Прокси',Waypoints]]:[]),['ha','HA-группы',Layers],['map','Схема',Network],['history','История',History],['settings','Настройки',Settings2]]
 const online=list=>list.filter(n=>n.status==='online').length+' из '+list.length+' в сети'
 return <>
  <FleetHelp view={ui.view}/>
  <div className="fl-nav">{tabs.map(([key,title,Icon])=>
   <button key={key} aria-pressed={ui.view===key} onClick={()=>ui.setView(key)}><Icon size={16}/>{title}</button>)}</div>
  {ui.view==='overview'&&<>
   <div className="fl-info">
    <span><i data-warn={!!(warnings.length+syncErrors.length)}/>{online(nodes)}</span>
    <span><Users size={15}/>{vpn.some(n=>n.stats.live!==null)?'Подключения по узлам · '+vpn.reduce((s,n)=>s+(n.stats.live||0),0):'Нет данных о подключениях'}</span>
    <span>Активный узел · {active?.name||'не выбран'}</span>
   </div>
   <div className="fi-summary">{tabs.filter(([key])=>['nodes','proxy','ha'].includes(key)).map(([key,title,Icon])=>
    <button key={key} onClick={()=>ui.setView(key)}><Icon size={18}/><b>{title}</b><ArrowRight size={15}/>
     <span>{key==='ha'?'Синхронизировано · '+groups.filter(g=>g.sync_status==='synced').length+' из '+groups.length:online(key==='nodes'?vpn:proxies)}</span>
    </button>)}</div>
    {!!(warnings.length+syncErrors.length)&&<section className="fl-box fi-alert"><h2>Требуют внимания · {warnings.length+syncErrors.length}</h2>
    {syncErrors.map(g=><button key={g.id} onClick={()=>ui.setView('ha')}><b>HA · {g.name}</b><span>{g.last_sync_error}<small>Откройте отчёт проверки группы</small></span><ArrowRight size={15}/></button>)}
    {warnings.map(n=><button key={n.id} onClick={()=>ui.open(n)}><b>{n.name}</b><span>{n.routeIssue||n.stats.issue||(n.stats.servicing?'Обслуживание':n.stats.label)}<small>{recommendation(n)}</small></span><ArrowRight size={15}/></button>)}</section>}
   <section className="fl-box fi-routes"><header><h2>Маршруты подключения</h2><Diagnostics nodes={nodes} ui={ui}/></header>
    {vpn.map(n=><div key={n.id}>
     <div>{proxies.some(p=>p.target===n)?proxies.filter(p=>p.target===n).map(p=><button key={p.id} onClick={()=>ui.open(p)}><Waypoints size={15}/>{p.name}<small data-status={p.status}>{p.stats.label}</small></button>):<small>Без прокси</small>}</div>
     <ArrowRight size={15}/><button onClick={()=>ui.open(n)}><Server size={15}/>{n.name}<small data-status={n.status}>{n.stats.label}</small></button>
     {n.ha&&<button onClick={()=>ui.setView('ha')}>HA · {haRole(n)}</button>}
    </div>)}
    {proxies.filter(p=>!p.target).map(p=><div key={p.id}><button onClick={()=>ui.open(p)}>{p.name}</button><ArrowRight size={15}/><small>{p.destination_ip||'Адрес не задан'}</small></div>)}
    {!nodes.length&&<p>Добавьте первый VPN-узел.</p>}
   </section>
  </>}
  {ui.view==='map'&&<Topology nodes={nodes} active={active} ui={ui}/>}
  {ui.view==='history'&&<FleetHistory/>}
  {ui.view==='proxy'&&enabled&&<ProxyLinks/>}
 </>
}
export function FleetTools({ui}){
 return <div className="fl-tools">
  <label><Search size={16}/><input aria-label="Поиск узлов" type="search" placeholder="Имя, IP или протокол" value={ui.query} onChange={e=>ui.search(e.target.value)}/></label>
  <select aria-label="Сортировка узлов" value={ui.sort} onChange={e=>ui.order(e.target.value)}>
   <option value="default">По умолчанию</option>{ui.view!=="proxy"&&<><option value="live">Больше подключений</option><option value="bytes">Больше трафика</option></>}<option value="cpu">Выше CPU</option><option value="ram">Выше память</option>
  </select>
 </div>
}
function Meter({value}){
 return value==null?'—':<span className="fl-meter"><span><em style={{width:value+'%'}} data-high={value>=90}/></span>{value}%</span>
}
export function impact(group){
 const proxies=group.filter(n=>n.node_kind==='proxy')
 const stats=group.filter(n=>n.node_kind!=='proxy').map(n=>fleet.stats(n))
 if(!stats.length)return 'Прокси · '+proxies.length+'. Число подключений через прокси неизвестно.'
 const live=stats.reduce((v,s)=>v+(s.live??0),0)
 const total=stats.every(s=>s.live===null)?'нет данных':stats.some(s=>s.live===null)?'не менее '+live:live
 return 'Конфигураций — '+stats.reduce((v,s)=>v+s.count,0)+'. Активных подключений — '+total+'.'+(proxies.length?' Подключения через прокси не учтены.':'')
}
export function FleetTable({ui,all,nodes,active,selected,toggle,selectAll,actions,monitor}){
 const [pending,setPending]=useState(null)
 const dialog=useRef(null)
 useEffect(()=>{
  if(pending)dialog.current?.showModal()
 },[pending])
 const proxy=ui.view==="proxy"
 const group=nodes.filter(n=>selected.includes(n.id))
 const row=n=><input type="checkbox" checked={selected.includes(n.id)} onChange={()=>toggle(n.id)} aria-label={'Выбрать '+n.name}/>
 return <>
 {group.length>0&&<div className="fl-selection"><span>{impact(group)}</span><button onClick={()=>setPending(group)}>Обслуживание</button></div>}
 {pending&&<dialog ref={dialog} onCancel={()=>setPending(null)} className="fl-confirm" aria-label="Проверка перед обслуживанием">
  <h3>Обслуживание узлов</h3><b>{pending.map(n=>n.name).join(' · ')}</b><p>{impact(pending)}</p>
  <p>В демо обслуживание отмечается в списке и на схеме. Текущие подключения сохраняются, трафик не перенаправляется.</p>
  <button onClick={()=>setPending(null)}>Отмена</button>
  <button onClick={()=>{fleet.mark(pending,!pending.every(n=>n.stats.servicing));ui.update();setPending(null)}}>{pending.every(n=>n.stats.servicing)?'Завершить обслуживание':'Начать обслуживание'}</button>
 </dialog>}
 <div className="fl-grid fl-heading"><input type="checkbox" aria-label="Выбрать видимые узлы" checked={group.length===nodes.length} onChange={()=>selectAll(group.length===nodes.length)}/><span>{proxy?'Прокси':'Узел'}</span><span>Состояние</span>{proxy?<span style={{gridColumn:"4/6"}}>Назначение VPN</span>:<><span>Подключения</span><span title="Сумма счётчиков конфигураций">Трафик</span></>}<span>CPU</span><span>Память</span><span>Агент</span></div>
 {nodes.map(n=>{
  const s=n.stats,open=ui.expanded===n.id
  const show=()=>ui.expand(open?null:n.id)
  return <article id={"fleet-"+n.id} className="fl-row" key={n.id} data-open={open}>
   <div className="fl-grid">
    {row(n)}
    <button className="fl-name" onClick={show} aria-expanded={open}>
     <b>{n.name}{active===n.id&&<small>Активный</small>}</b>
     <span>{s.proxy?'Прокси':'VPN'} · {n.host}</span>
     {n.ha&&<span className="fl-ha">HA · {haRole(n)}</span>}
    </button>
    <div className="fl-condition"><i data-warn={!!s.issue||s.offline||s.unknown}/>{s.label}{s.servicing&&<small>Обслуживание</small>}</div>
    {proxy?<div className="fi-dest" data-label="Назначение VPN">{n.target?<button onClick={()=>ui.open(n.target)}>{n.target.name}</button>:n.destination_ip||'Не задано'}<small>{n.target?.stats.label}</small></div>:<><div data-label="Подключения">{s.live??'—'}</div>
    <div data-label="Трафик">{fleet.bytes(s.bytes)}</div></>}
    <div data-label="CPU"><Meter value={s.cpu}/></div>
    <div data-label="Память"><Meter value={s.ram}/></div>
    <div className="fl-agent">{n.agent_version||'—'}<small>{n.is_local?'Локальный':n.transport==='mtls'?'mTLS':n.transport?.toUpperCase()}</small></div>
    <button className="fl-toggle" onClick={show} aria-label={'Действия · '+n.name} aria-expanded={open}><ChevronDown size={17}/></button>
   </div>
   {n.routeIssue&&<p className="fl-issue">{n.routeIssue}</p>}
   {s.issue&&<p className="fl-issue">{s.issue}</p>}
   {open&&<div className="fl-detail">
     <p>{n.host}:{n.port} · Агент {n.agent_version||'—'} {s.proxy?'· Назначение '+(n.target?.name||n.destination_ip||'не задано'):'· Конфигураций — '+s.count} · {n.is_local?'Локальный узел':n.transport==='mtls'?'mTLS':n.transport?.toUpperCase()}</p>
     <div className="fl-actions">
      {proxy&&<button disabled={!n.link} onClick={()=>ui.setView(n.link.ha?'ha':'nodes',n.link.id)}>Наблюдение · {n.link?.ha?.group_name||n.link?.name||'нет привязки'}</button>}
      {!proxy&&all.filter(p=>p.stats.proxy&&(p.target===n||p.link===n||n.ha&&p.link?.ha?.sync_group_id===n.ha.sync_group_id)).map(p=>
       <button key={p.id} onClick={()=>ui.open(p)}><Waypoints size={15}/>Прокси · {p.name}{p.target!==n?' · наблюдение':''}</button>)}
      {n.ha&&<button onClick={()=>ui.setView('ha')}><Network size={15}/>HA · {n.ha.shared_domain}</button>}
      {!s.proxy&&<button onClick={()=>monitor(n)}><Activity size={15}/>Наблюдение</button>}
      <button onClick={()=>setPending([n])}><Wrench size={15}/>{s.servicing?'Завершить обслуживание':'Обслуживание'}</button>
     </div>
     {actions(n)}
   </div>}
  </article>
 })}
 </>
}
