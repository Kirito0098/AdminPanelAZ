import {useEffect,useRef,useState} from 'react'
import {createPortal} from 'react-dom'
import {useLocation,useNavigate} from 'react-router-dom'
import {useNode} from '@/context/NodeContext'
import {Activity,ChevronDown,X,ChevronRight,CheckCircle2,AlertTriangle,CircleHelp} from 'lucide-react'

import {IncidentButton,JournalButton,IncidentJournal} from './Incidents'
const care=window.care
function useJump(before=null){
 const {activate,activeNode}=useNode()
 const navigate=useNavigate()
 const loc=useLocation()
 return async(id,tab,params={},close=()=>{})=>{
  const main=document.querySelector('main')
  const state={before,mode:window.watchMode,origin:loc.pathname+loc.search,node:activeNode?.id,top:main?.scrollTop||0,y:window.scrollY}
  if(id!==activeNode?.id)await activate(id)
  close()
  navigate('/monitoring?'+new URLSearchParams({tab,...params}),{state})
  main?.scrollTo(0,0)
  window.scrollTo(0,0)
 }
}
function useReviews(){
 const [,render]=useState(0)
 useEffect(()=>{
  const update=()=>render(v=>v+1)
  window.addEventListener('relay-review',update)
  return ()=>window.removeEventListener('relay-review',update)
 },[])
}
function Review({hit}){
 return <button className="care-review" onClick={()=>care.review(hit.id,!hit.reviewed)}>
  {hit.reviewed?'Вернуть в работу':'Проверено'}
 </button>
}
export function Diagnosis({owner,config,row,fleet,compact=false}){
 const [open,setOpen]=useState(false)
 const label='Диагностика'+(row?' · '+row.clientName:config?' · '+config.client_name:'')
 return <>
  <button type="button" className="care-trigger" title={label} aria-label={label} onClick={e=>{e.stopPropagation();setOpen(true)}}>
   <Activity size={16}/>{!compact&&<span>Диагностика</span>}
  </button>
  {open&&createPortal(<Drawer fleet={fleet} configs={care.configs({owner,config,row})} close={()=>setOpen(false)}/>,document.body)}
 </>
}
function Drawer({configs,close,fleet}){
 useReviews()
 const ref=useRef(null)
 const jump=useJump(fleet?'all':null)
 const [index,select]=useState(0)
 const x=configs[index]
 const d=x&&care.check(x)
 useEffect(()=>{
  const el=ref.current
  el.showModal()
  return ()=>el.close()
 },[])
 const go=(tab,params={})=>jump(x.node_id,tab,params,close)
 return <dialog ref={ref} className="care-panel" aria-label="Диагностика клиента" onCancel={close}
  onClick={e=>{e.stopPropagation();if(e.target===ref.current)close()}}>
  <section>
   <header><Activity size={19}/>Диагностика клиента<button type="button" aria-label="Закрыть диагностику" onClick={close}><X size={19}/></button></header>
   {!x?<p>Нет доступных конфигураций для проверки.</p>:<>
    <h2>{x.client_name}</h2>
    <p>{x.owner_username} · {x.node_name} · {d.service}</p>
    {configs.length>1&&<select aria-label="Конфигурация" value={index} onChange={e=>select(Number(e.target.value))}>
     {configs.map((c,i)=><option key={c.id} value={i}>{c.client_name} · {c.node_name} · {care.service(c)}</option>)}
    </select>}
    <strong data-tone={d.tone}>{d.tone==='good'?<CheckCircle2/>:d.tone==='bad'?<AlertTriangle/>:<CircleHelp/>}{d.reason}</strong>
    {d.signals.map(hit=><section className="care-evidence" key={hit.id}>
     <b>{hit.title}</b><p>{hit.detail}</p>
     {hit.ips&&<code>{hit.ips.join(' · ')}</code>}
     <p>{hit.hint}</p><Review hit={hit}/>
    </section>)}
    <dl>{d.checks.map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
    <h3>История подключений</h3>
    {d.history.map(e=><div className="care-event" key={e.at}><time>{new Date(e.at).toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})}</time>{e.text}</div>)}
    {!d.history.length&&<p>Истории пока нет.</p>}
    <p className="care-errors">Ошибки за 15 минут · {d.errors}</p>
    <footer>
     <button onClick={()=>go('services')}>Службы <ChevronRight/></button>
     <button onClick={()=>go('traffic',{client:x.client_name,protocol:x.vpn_type,...(d.signals.some(h=>h.kind==='volume')?{period:'1d'}:{})})}>Трафик <ChevronRight/></button>
     {x.vpn_type==='openvpn'&&<button onClick={()=>go('logs',{log:'openvpn-events',event:x.client_name})}>События OpenVPN <ChevronRight/></button>}
    </footer>
   </>}
  </section>
 </dialog>
}

export function ServiceLog({service}){
 const jump=useJump()
 const issue=care.issues().find(i=>i.n.name===service.description&&i.key===service.name)
 return issue?<button className="care-log" onClick={()=>jump(issue.n.id,'logs',{log:'actions',signal:issue.n.name+' · '+issue.key})}>Открыть журнал</button>:null
}

export function Problems({mode,scope,setScope,tab}){
 useReviews()
 const [incident,openIncident]=useState(undefined)
 const [showReviewed,setReviewed]=useState(false)
 const all=care.issues()
 const issues=all.filter(h=>!h.reviewed)
 const reviewed=all.length-issues.length
 const jump=useJump(scope)
 const [expanded,toggle]=useState(true)
 const {state}=useLocation()
 const {activate,activeNode}=useNode()
 const navigate=useNavigate()
 useEffect(()=>{
  toggle(!state?.origin||mode!==state.mode)
  if(state?.origin&&tab==='services'&&mode===state.mode)setScope('node')
 },[state,tab])
 async function back(){
  if(state.node&&state.node!==activeNode?.id)await activate(state.node)
  if(state.before)setScope(state.before)
  navigate(-1)
  setTimeout(()=>{document.querySelector('main')?.scrollTo(0,state.top);window.scrollTo(0,state.y)},350)
 }
 const empty=mode==='empty'
 return <section className="care-center" aria-label="Центр проблем">
  <div data-tone={empty?'muted':issues.length?'bad':'good'}>
   {issues.length?<button aria-expanded={expanded} onClick={()=>toggle(!expanded)}><AlertTriangle size={16}/>Центр проблем · {issues.length}<ChevronDown size={15}/></button>:
    reviewed?<span><CheckCircle2 size={16}/>Все сигналы проверены</span>:empty?<span><CircleHelp size={16}/>Нет данных для проверки узлов</span>:<span><CheckCircle2 size={16}/>Все узлы и службы работают</span>}
   {!!reviewed&&<button aria-expanded={showReviewed} onClick={()=>setReviewed(!showReviewed)}>{showReviewed?'Скрыть проверенные':'Проверено · '+reviewed}</button>}
   <JournalButton open={openIncident}/>
   {state?.origin&&<button className="care-back" onClick={back}>← Вернуться</button>}
  </div>
  <IncidentJournal initial={incident} close={()=>openIncident(undefined)}/>
  {all.filter(h=>h.reviewed?showReviewed:expanded).map(hit=>{
   const {n,key,title,detail,tab:target,x}=hit
   return x?<article className="care-signal" key={hit.id} data-reviewed={hit.reviewed}>
    <div><b>{title}</b> <IncidentButton hit={hit} open={openIncident}/><p>{key} · {n.name}</p><p>{detail}</p></div>
    <aside>
     <Diagnosis config={x} fleet={scope==='all'}/>
     {hit.kind==='volume'?<button onClick={()=>jump(n.id,'traffic',{client:x.client_name,protocol:x.vpn_type,period:'1d'})}>Трафик</button>:
      <button onClick={()=>jump(n.id,'logs',{log:'actions',signal:n.name+' · '+key})}>Журнал</button>}
     <Review hit={hit}/>
    </aside>
   </article>:<article key={n.id}>
   <div><b>{n.name} · {title}</b> <IncidentButton hit={hit} open={openIncident}/><p>{detail}</p></div>
   <aside>
    <button onClick={()=>jump(n.id,target,target==='resources'?{scope:'node'}:{})}>{target==='resources'?'Ресурсы':'Службы'}</button>
    {target==='resources'&&<button onClick={()=>jump(n.id,'traffic')}>Трафик</button>}
    <button onClick={()=>jump(n.id,'logs',{log:'actions',signal:n.name+' · '+key})}>Журнал</button>
   </aside>
  </article>})}
 </section>
}
