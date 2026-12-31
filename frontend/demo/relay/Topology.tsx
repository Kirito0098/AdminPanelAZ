import {useState,useLayoutEffect,useRef} from 'react'
import {Network,Server,Layers3,Waypoints,ArrowRight,ArrowDown,RefreshCw,Settings2,MonitorCog,ChevronRight,Users,Globe2} from 'lucide-react'

function branchesFor(nodes){
 const vpn=nodes.filter(n=>!n.stats.proxy)
 const branches=new Map()
 for(const n of vpn){
  const key=n.ha?'g'+n.ha.sync_group_id:'n'+n.id
  if(!branches.has(key))branches.set(key,{key,ha:n.ha,servers:[],proxies:[]})
  const b=branches.get(key)
  if(n.ha?.role==='primary')b.servers.unshift(n)
  else b.servers.push(n)
 }
 const branchesList=[...branches.values()]
 const detached=[]
 for(const p of nodes.filter(n=>n.stats.proxy)){
  // A management link to a group is not a forwarding address.
  const branch=p.destination_ip&&branchesList.find(b=>b.servers.some(n=>n.host===p.destination_ip))
  if(branch)branch.proxies.push(p)
  else detached.push(p)
 }
 return {branches:branchesList,detached}
}

// Preview only. Active operations and the panel host are independent.
let demoHost='auto'
export function panelPlacement(vpn,choice=demoHost){
 const selected=choice==='separate'||vpn.some(n=>String(n.id)===choice)?choice:'auto'
 const host=selected==='auto'?vpn.find(n=>n.is_local):vpn.find(n=>String(n.id)===selected)
 return {selected,host}
}
function Placement({vpn,host,choice,setChoice}){
 return <div className="nt-management">
  <MonitorCog size={19}/>
  <div><b>Панель управления</b><small>Размещение в демо · вне маршрута клиентов</small></div>
  <select aria-label="Размещение панели в демо" value={choice} onChange={e=>{demoHost=e.target.value;setChoice(demoHost)}}>
   <option value="auto">{vpn.find(n=>n.is_local)?.name?'На узле · '+vpn.find(n=>n.is_local).name:'Отдельный сервер'}</option>
   {vpn.filter(n=>!n.is_local).map(n=><option key={n.id} value={String(n.id)}>На узле · {n.name}</option>)}
   {vpn.some(n=>n.is_local)&&<option value="separate">Отдельный сервер</option>}
  </select>
  {host&&<small>{host.host}</small>}
 </div>
}

function SeparatePanel({layout}){
 const ref=useRef(null)
 const [lines,setLines]=useState([])
 useLayoutEffect(()=>{
  const panel=ref.current
  const stage=panel.parentElement
  const targets=Array.from(stage.querySelectorAll('.nt-unit,.nt-machine[data-proxy=true]'))
  function draw(){
   const base=stage.getBoundingClientRect()
   const server=panel.getBoundingClientRect()
   const y=server.top-base.top+server.height/2
   const sides=[[],[]]
   for(const target of targets){
    const r=target.getBoundingClientRect()
    const right=r.left+r.width/2>base.left+base.width/2+1
    sides[+right].push({x:(right?r.right:r.left)-base.left,y:r.top-base.top+r.height/2})
   }
   setLines(sides.map((points,i)=>{
    if(!points.length)return null
    const rail=i?base.width-10:10
    const start=(i?server.right:server.left)-base.left
    const end=Math.min(...points.map(p=>p.y))
    return {points,path:'M '+start+' '+y+' H '+(rail+(i?-7:7))+' Q '+rail+' '+y+' '+rail+' '+(y-7)+' V '+end+
      points.map(p=>' M '+rail+' '+p.y+' H '+p.x).join('')}
   }))
  }
  const observer=new ResizeObserver(draw)
  ;[stage,panel,...targets].forEach(el=>observer.observe(el))
  draw()
  return ()=>observer.disconnect()
 },[layout])
 return <>
  <svg aria-hidden="true" className="nt-admin-links">
   {lines.map((line,i)=>line&&<g key={i}><path d={line.path}/>{line.points.map((p,j)=><circle key={j} cx={p.x} cy={p.y} r="3"/>)}</g>)}
  </svg>
  <div className="nt-dedicated" ref={ref} role="status">
   <MonitorCog size={23}/><div><b>Панель управления</b><small>Отдельный сервер</small></div>
  </div>
 </>
}

function Machine({node:n,active,open,panel}){
 const s=n.stats
 const state=s.offline?'bad':s.unknown?'unknown':s.issue||s.servicing?'warn':'ok'
 const Icon=s.proxy?Waypoints:Server
 const role=s.proxy?'Прокси':n.ha?n.ha.role==='primary'?'Основной':'Резервный':'VPN-узел'
 return <button className="nt-machine" data-proxy={s.proxy} data-state={state} onClick={()=>open(n)} aria-label={'Открыть узел '+n.name}>
  <span className="nt-type"><Icon size={15}/>{role}{n.id===active?.id&&<em>Активный</em>}</span>
  <strong>{n.name}<ChevronRight size={15}/></strong>
  <span className="nt-host">{n.host}{panel&&<span className="nt-badge"><MonitorCog size={13}/>Панель</span>}</span>
  <span className="nt-data"><span><i/>{s.servicing?'Обслуживание':s.label}</span>
    {s.live!=null&&<span title="Активные подключения"><Users size={13}/>{s.live}</span>}
    {s.proxy&&n.destination_ip&&<span title="Адрес назначения"><ArrowRight size={13}/>{n.destination_ip}</span>}
  </span>
  {s.issue&&<span className="nt-note">{s.issue}</span>}
 </button>
}

export function Topology({nodes,active,ui}){
 const {branches,detached}=branchesFor(nodes)
 const vpn=nodes.filter(n=>!n.stats.proxy)
 const [choice,setChoice]=useState(demoHost)
 const {selected,host}=panelPlacement(vpn,choice)
 const [filter,setFilter]=useState('all')
 const shown=branches.filter(b=>filter==='all'||(filter==='ha'?b.ha:b.proxies.length))
 const open=ui.open
 const machine=n=><Machine key={n.id} node={n} active={active} panel={host?.id===n.id} open={open}/>
 const count=nodes.filter(n=>n.stats.proxy).length
 const nHa=branches.filter(b=>b.ha).length
 const compact=shown.length>2||shown.some(b=>b.servers.length>2||b.proxies.length>1)
 return <section className="nt" aria-label="Схема инфраструктуры">
  <header><h2>Маршруты подключения</h2>
   <div className="nt-switch">{[['all','Все узлы',nodes.length],['ha','HA',nHa],['proxy','Прокси',count]].map(([k,t,c])=>
    <button key={k} aria-pressed={filter===k} onClick={()=>setFilter(k)}>{t} <span>{c}</span></button>)}</div>
  </header>
  <div className="nt-stage" data-stack={compact} data-dedicated={!host}>
   <div className="nt-branches" style={{gridTemplateColumns:shown.map(b=>b.ha?'1.85fr':'1fr').join(' ')}}>
    {shown.map(b=>{
     const ha=b.ha
     const failed=ha?.sync_status==='failed'
     return <div key={b.key} className="nt-branch">
      <div className="nt-entry">
       {b.proxies.length?b.proxies.map(p=>{
        const target=b.servers.find(n=>n.host===p.destination_ip)
        const link=vpn.find(n=>n.id===p.linked_vpn_node_id)
        return <div className="nt-route" key={p.id}>
         <div className="nt-source"><Users size={15}/>Клиенты</div>
         <div className="nt-wire"><ArrowDown size={16}/></div>
         {machine(p)}
         {filter==='proxy'&&<small>Привязка · {link?.ha?.group_name||link?.name||'нет'}</small>}
         <div className="nt-wire nt-to" data-down={target.status!=='online'}><ArrowDown size={16}/><span>{target.name}</span></div>
        </div>
       }):<div className="nt-route"><div className="nt-source"><Users size={15}/>Клиенты · напрямую</div><div className="nt-wire"><ArrowDown size={16}/></div></div>}
      </div>
      <section className="nt-unit"  data-ha={!!ha} data-failed={failed}>
       {ha?<button className="nt-group" onClick={()=>ui.setView('ha')} title="Настройки синхронизации">
        <Layers3 size={17}/><b>HA · {ha.group_name}</b><Settings2 size={15}/>
       </button>:<div className="nt-group"><Network size={16}/>Независимый узел</div>}
       <div className="nt-caption">{ha?<><Globe2 size={13}/>{ha.shared_domain}</>:'Без резервирования'}</div>
        {filter==='proxy'?<div className="nt-targets">{b.servers.map(n=><button key={n.id} onClick={()=>open(n)}>
        <span><Server size={15}/>{n.name}{host?.id===n.id&&<MonitorCog size={15} aria-label="Панель"/>}</span><small>{n.host}</small>
       </button>)}</div>:<div className="nt-pair">{b.servers.map((n,i)=><div key={n.id}>
        {i>0&&<div className="nt-sync" title="Синхронизация с основного узла"><ArrowRight size={17}/></div>}{machine(n)}
       </div>)}</div>}
       {ha&&<div className="nt-state"><RefreshCw size={13}/>{failed?(ha.unavailable.length?'Связь потеряна':'Ошибка синхронизации'):ha.unavailable.length?'Нет данных':ha.sync_status==='synced'?'Синхронизировано':'Нужна синхронизация'}</div>}
      </section>
     </div>
    })}
   </div>
   {!shown.length&&<p className="nt-empty">{filter==='ha'?'HA-групп пока нет':'Нет связанных узлов'}</p>}
   {filter!=='ha'&&!!detached.length&&<div className="nt-orphans"><h3>Прокси вне известных маршрутов</h3>{detached.map(machine)}</div>}
   {!host&&<SeparatePanel layout={JSON.stringify([filter,shown.map(b=>[b.key,b.proxies.map(p=>p.id)]),detached.map(p=>p.id)])}/>}
  </div>
  <footer><span>Путь клиента</span><span>Синхронизация HA</span>{!host&&<span>Управление</span>}</footer>
  <Placement vpn={vpn} host={host} choice={selected} setChoice={setChoice}/>
 </section>
}
